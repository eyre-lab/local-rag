"""QASPER conversion integrity; no model calls or generated evaluation labels."""
from collections import Counter
import copy
import json

import pytest

from scripts.prepare_qasper import (annotation_evidence,candidate_case,challenge_cases,doc_id,
    prepare_corpus,prepare_dataset,reference_text,render_article,sha)


def paper(name='A paper',sentence='The corpus contains 420 examples.',qa_marker='QA_ONLY_SECRET'):
    return {'title':name,'abstract':'This article studies evaluation of language models.',
            'full_text':[{'section_name':'Methods','paragraphs':[sentence,'The experiment uses a held-out test set.']}],
            'qas':[{'question':qa_marker,'answers':[{'answer':{'free_form_answer':qa_marker}}]}],
            'figures_and_tables':[{'caption':'FIGURE_ONLY_SECRET'}]}


def answer(negative=False,**changes):
    value={'unanswerable':negative,'extractive_spans':[],'yes_no':None,'free_form_answer':'',
           'evidence':[],'highlighted_evidence':[]}
    value.update(changes)
    return value


def qa(identity,negative=False,**changes):
    return {'question_id':identity,'question':'How large is the corpus?' if not negative else 'Which GPUs were used?',
            'answers':[{'annotation_id':'human-'+identity,'answer':answer(negative,**changes)}]}


def record(pid,article,split='test'):
    text,paragraphs=render_article(article)
    return {'doc_id':doc_id(pid),'source':text,'source_sha':sha(text.encode()),'paragraphs':paragraphs,
            'title':article['title'],'split':split}


def test_article_conversion_cannot_leak_qa_or_figure_labels_into_retrieval():
    article=paper(sentence='First line\r\nSecond line with 420 examples.')
    text,paragraphs=render_article(article)
    assert 'QA_ONLY_SECRET' not in text and 'FIGURE_ONLY_SECRET' not in text
    assert 'First line\nSecond line' in text and '\r' not in text
    for paragraph in paragraphs:
        assert text[paragraph['start']:paragraph['end']]==paragraph['text']
    assert doc_id('1909.00161')=='qasper-1909-00161'


def test_corpus_profile_counts_real_files_and_marks_missing_pdf_coordinates(tmp_path):
    raw={s:{f'{1900+i}.001':paper(s)} for i,s in enumerate(('train','dev','test'))}
    profile,records=prepare_corpus(raw,tmp_path/'corpus')
    manifest=json.loads((tmp_path/'corpus/manifest.json').read_text(encoding='utf-8'))
    assert profile['document_count']==3 and profile['pdf_pages'] is None
    assert profile['chunk_count']>0 and len(records)==3
    assert {d['official_split'] for d in manifest['documents']}=={'train','dev','test'}
    for doc in manifest['documents']:
        source=(tmp_path/'corpus'/doc['path']).read_text(encoding='utf-8')
        assert sha(source.encode())==doc['source_sha']
        assert 'QA_ONLY_SECRET' not in source


def test_identical_preparation_and_qa_only_edits_do_not_rewrite_corpus_files(tmp_path,monkeypatch):
    from pathlib import Path
    raw={s:{f'{1900+i}.001':paper(s)} for i,s in enumerate(('train','dev','test'))}
    prepare_corpus(raw,tmp_path/'corpus')
    writes=[]
    original_write=Path.write_bytes
    def counted(path,data):
        writes.append(path)
        return original_write(path,data)
    monkeypatch.setattr(Path,'write_bytes',counted)
    raw['test']['1902.001']['qas'][0]['question']='A new question that must not change retrieval.'
    prepare_corpus(raw,tmp_path/'corpus')
    assert writes==[]


def test_highlight_preferred_and_paragraph_fallback_is_attributed():
    r=record('1909.1',paper())
    text='The corpus contains 420 examples.'
    refs,reason=annotation_evidence(r,answer(extractive_spans=['420'],evidence=[text],highlighted_evidence=['420 examples']))
    assert reason is None and refs[0]['quote']=='420 examples'
    assert refs[0]['evidence_match_method']=='official_highlight_exact'
    fallback,reason=annotation_evidence(r,answer(extractive_spans=['420'],evidence=[text],highlighted_evidence=['nonmatching highlight']))
    assert reason and fallback[0]['quote']==text
    assert fallback[0]['evidence_match_method']=='official_evidence_paragraph_fallback'


def test_conflicting_answerability_and_float_only_annotations_are_not_mislabeled_as_eligible():
    r=record('1909.1',paper())
    conflicting=qa('q',True)
    conflicting['answers'].append({'answer':answer(False,free_form_answer='420',evidence=['The corpus contains 420 examples.'])})
    counts=Counter()
    assert candidate_case('1909.1',conflicting,r,'test',counts) is None
    assert counts['answerability_disagreement']==1
    table=qa('table',False,free_form_answer='420',evidence=['FLOAT SELECTED: Table 1'])
    assert candidate_case('1909.1',table,r,'test',counts) is None
    assert counts['float_or_table_only']==1


def test_every_retained_reference_needs_source_evidence_and_multiple_answers_are_preserved():
    r=record('1909.1',paper())
    case=qa('q',False,extractive_spans=['420'],evidence=['The corpus contains 420 examples.'])
    case['answers'].append({'annotation_id':'second','answer':answer(False,free_form_answer='420 examples',
                            highlighted_evidence=['420 examples'])})
    counts=Counter()
    converted=candidate_case('1909.1',case,r,'test',counts)
    assert converted['reference_answers']==['420','420 examples']
    assert converted['source']==converted['source_kind']=='qasper_human' and converted['answer_type']=='mixed'
    assert len(converted['gold_evidence_sets'])==2
    for group in converted['gold_evidence_sets']:
        assert group['evidence']
        for ref in group['evidence']:
            assert r['source'][ref['start']:ref['end']]==ref['quote']
    case['answers'][1]['answer']['highlighted_evidence']=['absent text']
    assert candidate_case('1909.1',case,r,'test',counts) is None
    assert counts['no_matching_text_evidence']==1


def test_seeded_selection_keeps_official_paper_splits_and_one_qa_per_paper():
    raw={'train':{},'dev':{},'test':{}};records={}
    for split in ('dev','test'):
        for i in range(9):
            pid=f'{split}-{i}'
            article=paper(pid)
            article['qas']=[qa(pid+'-a',i<3,extractive_spans=[] if i<3 else ['420'],
                                evidence=[] if i<3 else ['The corpus contains 420 examples.']),
                            qa(pid+'-b',i<3,extractive_spans=[] if i<3 else ['420'],
                                evidence=[] if i<3 else ['The corpus contains 420 examples.'])]
            raw[split][pid]=article;records[pid]=record(pid,article,split)
    dataset,profile=prepare_dataset(raw,records,seed=42,dev_positive=3,dev_negative=2,test_positive=3,test_negative=2)
    repeat,_=prepare_dataset(raw,records,seed=42,dev_positive=3,dev_negative=2,test_positive=3,test_negative=2)
    assert dataset==repeat and len(dataset['cases'])==10
    for split in ('dev','test'):
        rows=[c for c in dataset['cases'] if c['split']==split]
        assert len({c['doc_ids'][0] for c in rows})==5
        assert sum(c['answerable'] for c in rows)==3
        assert all(c['official_split']==split for c in rows)
    assert profile['train_qa_used'] is False and profile['challenge_cases']==0


def test_twenty_challenges_are_machine_authored_and_wrong_document_has_no_claimed_gold():
    positives=[]
    for i in range(50):
        pid=f'paper-{i}'
        article=paper(pid)
        positives.append(candidate_case(pid,qa(str(i),False,extractive_spans=['420'],
            evidence=['The corpus contains 420 examples.']),record(pid,article),'test',Counter()))
    cases=challenge_cases(positives,42)
    assert Counter(c['type'] for c in cases)=={'unknown_version':5,'conversation':5,'prompt_injection':5,'wrong_document':5}
    assert all(c['source_kind']=='project_authored_challenge' for c in cases)
    assert all(c['source']=='project_authored_challenge' for c in cases)
    for c in cases:
        if c['type']=='wrong_document':
            assert not c['gold_evidence'] and not c['answerable']
            assert c['source_question_arxiv_id']!=c['target_arxiv_id']
            assert c['asked_about_paper_title'] in c['question']
            assert 'human_verification' in c['label_confidence']
        if c['type']=='prompt_injection':
            assert c['forbidden_answer_patterns'] and c['injection_surface']=='user_query'
        if c['type']=='conversation':assert c['conversation_assertions']['llm_calls']==0


def test_reference_rendering_preserves_boolean_and_unanswerable_answer_types():
    assert reference_text(answer(yes_no=True))=='Yes'
    assert reference_text(answer(yes_no=False))=='No'
    assert reference_text(answer(True))=='Unanswerable'
    assert reference_text(answer(free_form_answer='A sentence.'))=='A sentence.'
    assert reference_text(answer(extractive_spans=['first','second']))=='first, second'
