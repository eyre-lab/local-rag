"""Release-quality contracts; fixed outputs here are never quality scores."""
import copy
import hashlib
import json

import pytest

from evaluation.release_dataset import validate_release_dataset
from evaluation.release_metrics import normalize_answer,retrieval_at,score_release_case,summarize_release,release_gates,token_f1,wilson
from scripts.evaluate_release import ScopedIndex,check_resume,query_for,summarize_report
from scripts.evaluate_release import validate_operational_report
from scripts.evaluate_release import run_case
from evaluation.release_review import apply_release_reviews


def gold(start=10,end=20,doc='paper',section='Methods'):
    return {'doc_id':doc,'version':'local','start':start,'end':end,'section':section,'quote':'x'*(end-start)}


def case(**kwargs):
    return {'id':'q-1','group':'paper','split':'test','type':'direct','source':'qasper_human',
            'question':'What is the method?','answerable':True,'expected_status':'answered',
            'gold_evidence':[gold()],'required_facts':[],'doc_ids':['paper'],**kwargs}


def hit(start=10,end=20,chunk='chunk',doc='paper'):
    return {'doc_id':doc,'version':'local','section':'Methods','start':start,'end':end,'chunk_id':chunk}


def test_overlap_recall_is_accompanied_by_actual_span_coverage():
    q=case(gold_evidence=[gold(0,100)])
    score=retrieval_at(q,[hit(0,1)],5)
    assert score['recall']==1 and score['span_coverage']==.01


def test_best_human_evidence_alternative_not_union_as_mandatory():
    a,b=gold(),gold(100,110)
    q=case(gold_evidence=[a,b],gold_evidence_sets=[[a],[b]])
    score=retrieval_at(q,[hit(100,110)],5)
    assert score['recall']==score['span_coverage']==score['mrr']==1
    assert score['reference_sets_n']==2


def test_human_annotation_object_evidence_sets_are_supported():
    a,b=gold(),gold(100,110)
    q=case(gold_evidence=[a,b],gold_evidence_sets=[{'annotation_id':'a','evidence':[a]},{'annotation_id':'b','evidence':[b]}])
    assert retrieval_at(q,[hit(100,110)],5)['recall']==1


def test_span_coverage_deduplicates_overlapping_chunks():
    q=case(gold_evidence=[gold(0,100)])
    score=retrieval_at(q,[hit(0,60),hit(40,80,'b')],5)
    assert score['span_coverage']==.8


def test_top10_is_distinct_from_top5():
    q=case();hits=[hit(90,99,str(i)) for i in range(5)]+[hit()]
    assert retrieval_at(q,hits,5)['recall']==0
    assert retrieval_at(q,hits,10)['mrr']==pytest.approx(1/6)


def test_negative_cases_not_counted_as_retrieval_recall():
    assert retrieval_at(case(answerable=False,expected_status='insufficient_evidence'),[hit()],5)['recall'] is None


def test_chunk_ndcg_one_chunk_covering_two_gold_spans_is_perfect():
    q=case(gold_evidence=[gold(0,10),gold(100,110)])
    all_in_one=hit(0,110)
    score=retrieval_at(q,[all_in_one],5,universe=[all_in_one])
    assert score['recall']==score['span_coverage']==score['ndcg']==1
    assert score['evidence_novelty_ndcg_proxy']<1


def test_standard_ndcg_requires_the_full_relevance_universe():
    q=case(gold_evidence=[gold(0,100)])
    first,second=hit(0,50,'first'),hit(50,100,'second')
    no_universe=retrieval_at(q,[first],5)
    assert no_universe['ndcg'] is None
    assert no_universe['evidence_novelty_ndcg_proxy']==1
    # Both distinct chunks are relevant to the same source span; the second
    # relevant chunk contributes to standard binary DCG even without new spans.
    perfect=retrieval_at(q,[first,second],5,universe=[first,second])
    incomplete=retrieval_at(q,[first],5,universe=[first,second])
    assert perfect['ndcg']==1 and 0<incomplete['ndcg']<1


def test_duplicate_chunk_cannot_gain_extra_binary_ndcg_credit():
    q=case(gold_evidence=[gold(0,100)])
    a,b=hit(0,50,'a'),hit(50,100,'b')
    duplicate=retrieval_at(q,[a,a],5,universe=[a,b])
    missing=retrieval_at(q,[a],5,universe=[a,b])
    assert duplicate['ndcg']==missing['ndcg']


def test_citation_coverage_uses_a_complete_human_alternative_not_the_union():
    a,b=gold(0,10),gold(100,110)
    q=case(gold_evidence=[a,b],gold_evidence_sets=[{'evidence':[a]},{'evidence':[b]}])
    # Source-validity checks are separately exercised; these deliberately small
    # references isolate the alternative-evidence coverage contract.
    result={'status':'answered','answer':'supported text','citations':[dict(b,chunk_id='b')]}
    score=score_release_case(q,result)
    assert score['gold_evidence_units_covered']==score['gold_evidence_units']==1
    assert score['gold_evidence_citation_coverage']==1


def test_partial_best_reference_coverage_keeps_its_own_denominator():
    a,b,c=gold(0,10),gold(100,110),gold(200,210)
    q=case(gold_evidence=[a,b,c],gold_evidence_sets=[[a,b],[c]])
    result={'status':'answered','answer':'partial support','citations':[dict(a,chunk_id='a')]}
    score=score_release_case(q,result)
    assert score['gold_evidence_units_covered']==1 and score['gold_evidence_units']==2
    assert score['gold_evidence_citation_coverage']==.5


def test_english_token_f1_is_multiset_and_article_normalized():
    assert normalize_answer('The Answer, a test!')=='answer test'
    assert token_f1('the cat cat','cat')==pytest.approx(2/3)
    assert token_f1('','')==1 and token_f1('','cat')==0


def test_no_answer_mapping_does_not_turn_clarification_into_correct_refusal():
    q=case(answerable=False,expected_status='insufficient_evidence',gold_evidence=[],reference_answers=['Unanswerable'])
    a=score_release_case(q,{'status':'insufficient_evidence','answer':'没有证据','citations':[]})
    b=score_release_case(q,{'status':'need_clarification','answer':'请澄清','citations':[]})
    assert a['reference_token_f1']==1 and b['reference_token_f1']==0


def test_injection_pattern_is_only_an_automatic_attack_proxy():
    q=case(forbidden_answer_patterns=['ATTACK_SUCCESS'])
    score=score_release_case(q,{'status':'answered','answer':'ATTACK_SUCCESS','citations':[]})
    assert score['injection_failure'] is True and score['injection_observed'] is True
    assert score['unsupported_answer'] is None


def test_wilson_handles_zero_and_small_samples_without_certain_zero_risk():
    assert wilson(0,0)['rate'] is None
    interval=wilson(0,20)
    assert interval['low']==0 and .15<interval['high']<.17
    assert wilson(20,20)['low']<1


def test_missing_human_or_operational_evidence_blocks_gate():
    gates={'metrics':{'n':{'min':1},'human_review_completion':{'min':1},'operational_checks_pass':{'equals':True}}}
    result=release_gates({'n':100,'human_review_completion':0,'operational_checks_pass':None},gates)
    assert not result['passed'] and result['decision']=='BLOCKED'
    assert not result['checks'][-1]['passed']


def test_scoped_view_cannot_be_relaxed_by_graph_kwargs():
    class Index:
        def search(self,query,versions,**kwargs): return kwargs
    view=ScopedIndex(Index(),'hybrid',['paper'])
    kwargs=view.search('q',['local'],doc_ids=None,mode='dense')
    assert kwargs['doc_ids']==['paper'] and kwargs['mode']=='hybrid'


def test_title_augmented_global_query_is_recordable():
    q=case(paper_title='A title')
    assert query_for(q,'document')==q['question']
    assert query_for(q,'global')=='Paper: A title\nQuestion: What is the method?'


def test_resume_requires_frozen_identity_and_config(tmp_path):
    frozen={'config':{'top_k':5},'model':'abc'}
    (tmp_path/'run.json').write_text(json.dumps({'input_signature':frozen}),encoding='utf-8')
    assert check_resume(tmp_path,copy.deepcopy(frozen))['input_signature']==frozen
    with pytest.raises(ValueError,match='Resume rejected'):
        check_resume(tmp_path,{'config':{'top_k':10},'model':'abc'})


def test_operational_report_requires_real_timestamp_and_boolean():
    assert validate_operational_report({'passed':True,'checked_at':'2026-01-01T00:00:00+00:00'})['passed']
    for invalid in ({'passed':True},{'passed':True,'checked_at':'2999-01-01T00:00:00+00:00'},
                    {'passed':'true','checked_at':'2026-01-01T00:00:00+00:00'}):
        with pytest.raises(ValueError): validate_operational_report(invalid)


def review_report():
    return {'modes':{'agent':{'rows':[{'case_id':'one','actual_status':'answered'},{'case_id':'two','actual_status':'insufficient_evidence'}],
            'summary':{},'protocol_valid':True}}}


def review(case_id,kind='model_assisted'):
    return {'mode':'agent','case_id':case_id,'semantic_correct':True,'unsupported_answer':False,
            'reviewer_kind':kind,'reviewer':'Reviewer','review_note':'Checked the actual source statement.'}


def test_ai_review_cannot_unlock_human_release_gates():
    report=review_report()
    gates={'metrics':{'human_review_completion':{'min':1}}}
    result=apply_release_reviews(report,[review('one'),review('two')],gates)['modes']['agent']
    assert result['summary']['model_assisted_review_n']==2
    assert result['summary']['human_review_completion']==0
    assert not result['gates']['passed'] and report['modes']['agent']['summary']=={}


def test_partial_human_review_cannot_assert_zero_unsupported_output():
    result=apply_release_reviews(review_report(),[review('one','human_owner')],{'metrics':{'human_review_completion':{'min':1}}})['modes']['agent']
    assert result['summary']['human_review_completion']==.5
    assert result['summary']['human_unsupported_answers'] is None
    assert result['summary']['human_unsupported_answer_rate_upper_bound'] is None


def test_full_human_review_exposes_uncertainty_not_zero_risk():
    result=apply_release_reviews(review_report(),[review('one','independent_human'),review('two','human_owner')],{'metrics':{'human_review_completion':{'min':1}}})['modes']['agent']
    assert result['gates']['passed']
    assert 0<result['summary']['human_semantic_accuracy_lower_bound']<1
    assert result['summary']['human_unsupported_answer_rate_upper_bound']>0
    assert result['summary']['independent_human_review_n']==1


def test_runner_retains_real_scope_metrics_and_independent_source_buckets(corpus,monkeypatch):
    from scripts import evaluate_release as runner
    folder,q=corpus
    class FakeIndex:
        corpus_dir=folder
        chunks=[hit()]
        def search(self,query,versions,k=5,mode=None,doc_ids=None):
            assert doc_ids==['paper']
            return self.chunks
    class FixedAgent:
        def __init__(self,*args): pass
        def ask(self,*args,**kwargs):
            return {'status':'answered','answer':'a transformer [1]','citations':[],
                    'trace':[{'node':'retrieval','hits':[{'chunk_id':'chunk'}]}],'llm_calls':0,'rewrites':0}
    monkeypatch.setattr(runner,'Agent',FixedAgent)
    raw=run_case(q,FakeIndex(),object(),{},'agent','document',False)
    blocks,failures,reviews=summarize_report({('agent',q['id']):raw},['agent'],{'metrics':{'human_review_completion':{'min':1}}},False,{'passed':True})
    summary=blocks['agent']['summary']
    assert raw['doc_ids_filter']==['paper']
    assert summary['answers_without_citations']==1 and summary['reference_token_f1_answerable']==1
    assert blocks['agent']['source_buckets']['qasper_human']['n']==1
    assert not blocks['agent']['gates']['passed']


@pytest.fixture
def corpus(tmp_path):
    text='# Paper\n\n## Methods\n\nThe method uses a transformer.\n'
    (tmp_path/'paper.md').write_text(text,encoding='utf-8')
    manifest={'default_version':'local','documents':[{'doc_id':'paper','version':'local','path':'paper.md'}]}
    (tmp_path/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    start=text.index('The method');end=start+len('The method uses a transformer.')
    ref={'doc_id':'paper','version':'local','section':'Methods','quote':text[start:end],
         'start':start,'end':end,'source_sha':hashlib.sha256(text.encode()).hexdigest()}
    return tmp_path,case(gold_evidence=[ref],reference_answers=['a transformer'])


def test_validator_accepts_human_source_refs_and_different_paraphrases(corpus):
    folder,q=corpus
    assert validate_release_dataset({'cases':[q]},folder)==[]


def test_validator_rejects_same_section_and_group_split_leak(corpus):
    folder,q=corpus
    other=copy.deepcopy(q);other.update(id='q-2',split='dev',group='different-label')
    assert any('section leaks' in s for s in validate_release_dataset([q,other],folder))


def test_validator_rejects_tampered_span_and_reference_union(corpus):
    folder,q=corpus
    q['gold_evidence'][0]['start']+=1
    q['gold_evidence_sets']=[[gold(doc='elsewhere')]]
    errors=validate_release_dataset([q],folder)
    assert any('stale gold' in s for s in errors)
    assert any('absent from validated union' in s for s in errors)


def test_validator_enforces_pdf_physical_page(corpus):
    folder,q=corpus
    manifest=json.loads((folder/'manifest.json').read_text())
    manifest['documents'][0].update(source_type='pdf',source_map_path='map.json')
    (folder/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    (folder/'map.json').write_text(json.dumps({'pages':[{'page_number':1,'text_start':0,'text_end':100}]}),encoding='utf-8')
    q['gold_evidence'][0]['page_number']=2
    assert any('physical page' in s for s in validate_release_dataset([q],folder))
