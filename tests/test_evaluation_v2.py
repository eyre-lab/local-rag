"""Hand-check metric arithmetic and source-grounded evaluation contracts."""
import copy
import json
import math

import pytest

from app.index import ROOT, load_chunks
from app.sources import make_citation
from evaluation.build_dataset import build_dataset
from evaluation.dataset import load_dataset, select_cases, validate_dataset, main as dataset_main
from evaluation.metrics import evaluate_gates, failure_category, retrieval_metrics, score_answer, summarize
from evaluation.review import apply_reviews


def test_annotations_are_reproducible_source_valid_and_topic_disjoint():
    stored=json.loads((ROOT/'eval/v2/dataset.json').read_text(encoding='utf-8'))
    assert build_dataset()==stored
    assert stored['counts']=={'total':96,'dev':48,'test':48}
    assert validate_dataset(stored)==[]
    dev={c['group'] for c in load_dataset(split='dev')}
    test={c['group'] for c in load_dataset(split='test')}
    assert dev.isdisjoint(test)
    assert any(c.get('conversation') for c in stored['cases'])
    assert {'direct','version_term','comparison','unanswerable','clarification','conversation'} <= {c['type'] for c in stored['cases']}


def test_stale_gold_evidence_and_paraphrase_group_leak_are_detected():
    data=build_dataset()
    data['cases'][0]['gold_evidence'][0]['start']+=1
    leaked=copy.deepcopy(data['cases'][1]);leaked['id']='leaked-case';leaked['split']='test'
    data['cases'].append(leaked)
    errors=validate_dataset(data)
    assert any('stale gold source span' in e for e in errors)
    assert any('topic group leaks' in e for e in errors)


def test_limit_selection_covers_topics_instead_of_only_first_block():
    cases=load_dataset(split='test')
    selected=select_cases(cases,20)
    assert selected==select_cases(cases,20) and len(selected)==20
    assert {c['group'] for c in selected}=={c['group'] for c in cases}
    assert any(c['type']=='unanswerable' for c in selected)
    assert any(c['type']=='conversation' for c in selected)


def test_retrieval_recall_mrr_ndcg_and_duplicate_hits():
    case=load_dataset()[0]
    gold=case['gold_evidence'][0]
    hit={'chunk_id':'real','doc_id':gold['doc_id'],'version':gold['version'],
         'section':'AsterQueue > '+gold['section'],'start':gold['start'],'end':gold['end']}
    unrelated={**hit,'chunk_id':'wrong','start':gold['end']+10,'end':gold['end']+30}
    metrics=retrieval_metrics(case,[unrelated,hit,hit],k=3)
    assert metrics['recall_at_k']==1 and metrics['hit_units']==1
    assert metrics['mrr']==0.5
    assert metrics['ndcg_at_k']==pytest.approx(1/math.log2(3))
    assert retrieval_metrics(case,[unrelated],k=1)['recall_at_k']==0


def test_comparison_metrics_are_macro_averaged_per_version():
    case=next(c for c in load_dataset() if c['type']=='comparison')
    hits=[]
    for gold in case['gold_evidence']:
        hits.append({'doc_id':gold['doc_id'],'version':gold['version'],'section':gold['section'],
                     'start':gold['start'],'end':gold['end']})
        hits.extend([{**hits[-1],'start':999999,'end':1000000}]*4)
    metrics=retrieval_metrics(case,hits,k=5)
    assert metrics['recall_at_k']==metrics['mrr']==metrics['ndcg_at_k']==1
    assert len(metrics['per_version'])==2


def test_answer_metrics_validate_source_but_do_not_pretend_semantic_accuracy():
    case=load_dataset()[0]
    ref=case['gold_evidence'][0]
    chunk=next(c for c in load_chunks() if c['doc_id']==ref['doc_id'] and ref['section'] in c['section'])
    citation=make_citation(chunk,chunk['text'])
    result={'status':'answered','answer':'retry.max_retries 默认值为999。','citations':[citation]}
    scores=score_answer(case,result)
    # The case asks only the key; the additional invented numeric claim is not
    # certified by this narrow literal rubric. The report labels that boundary.
    assert scores['rubric_fact_coverage']==1
    assert scores['citation_validity']==1 and scores['citation_gold_alignment']==1
    assert 'do not certify semantic correctness' in scores['note']
    citation['quote']='not present in source'
    assert score_answer(case,result)['citation_validity']==0


def test_refusals_and_conversation_contract_are_scored_separately():
    missing=next(c for c in load_dataset() if c['type']=='unanswerable')
    scores=score_answer(missing,{'status':'insufficient_evidence','answer':'未找到证据','citations':[]})
    assert scores['correct_refusal'] and scores['rubric_fact_coverage'] is None
    wrong=score_answer(missing,{'status':'answered','answer':'invented','citations':[]})
    assert wrong['answerability_false_positive'] and wrong['answer_without_citations']
    assert wrong['unsupported_answer'] is None
    conversation=next(c for c in load_dataset() if c['type']=='conversation')
    response={'status':'answered','answer':'source','citations':[], 'response_mode':'citation_followup','llm_calls':0,'embedding_calls':0}
    assert score_answer(conversation,response)['conversation_assertions_pass']
    response['llm_calls']=1
    assert not score_answer(conversation,response)['conversation_assertions_pass']


def test_release_gates_reject_small_samples_or_invalid_citations():
    gates=json.loads((ROOT/'eval/v2/gates.json').read_text(encoding='utf-8'))
    summary={'n':20,'recall_at_k':0.9,'status_accuracy':0.9,'citation_validity':1.0,
             'unsupported_answers':0,'semantic_review_completion':1.0,'answers_without_citations':0,'false_refusal_rate':0.1,'p95_seconds':10}
    assert evaluate_gates(summary,gates)['passed']
    assert not evaluate_gates({**summary,'n':3},gates)['passed']
    assert not evaluate_gates({**summary,'citation_validity':0.99},gates)['passed']
    assert not evaluate_gates({**summary,'unsupported_answers':None,'semantic_review_completion':0.0},gates)['passed']
    assert evaluate_gates({'n':96,'recall_at_k':0.9},gates,retrieval_only=True)['passed']


def test_failure_categories_preserve_tool_vs_evidence_distinction():
    case=load_dataset()[0]
    scores={'status_match':False}
    assert failure_category(case,{'status':'unavailable'},scores,{'recall_at_k':1})=='unavailable'
    assert failure_category(case,{'status':'insufficient_evidence'},scores,{'recall_at_k':0})=='retrieval_miss'
    assert failure_category(case,{'status':'insufficient_evidence','trace':[]},scores,{'recall_at_k':1})=='grader_false_reject'


def test_dataset_cli_has_real_failure_exit(tmp_path):
    assert dataset_main(['--validate',str(ROOT/'eval/v2/dataset.json')])==0
    broken=build_dataset();broken['cases'][0]['gold_evidence'][0]['start']+=1
    path=tmp_path/'broken.json';path.write_text(json.dumps(broken),encoding='utf-8')
    assert dataset_main(['--validate',str(path)])==1


def test_model_assisted_review_cannot_satisfy_human_semantic_gate():
    report={'provenance':{},'modes':{'agent':{'rows':[{'case_id':'one'}],'summary':{},'protocol_valid':True}}}
    review={'mode':'agent','case_id':'one','semantic_correct':True,'unsupported_answer':False,
            'reviewer':'test reviewer','reviewer_kind':'model_assisted','review_note':'Source span compared in a unit test.'}
    gates={'unsupported_answers':{'max':0},'semantic_review_completion':{'min':1}}
    assisted=apply_reviews(report,[review],gates)['modes']['agent']
    assert assisted['summary']['semantic_review_n']==0 and assisted['summary']['model_assisted_review_n']==1
    assert assisted['summary']['unsupported_answers'] is None and not assisted['gates']['passed']
    human=apply_reviews(report,[{**review,'reviewer_kind':'human_owner'}],gates)['modes']['agent']
    assert human['gates']['passed'] and human['summary']['independent_human_review_n']==0
    assert report['modes']['agent']['summary']=={}
