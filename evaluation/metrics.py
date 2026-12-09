"""Deterministic metrics. Fact coverage is a rubric proxy, not semantic accuracy."""
from collections import Counter
import math
import numpy as np

from .dataset import normalized
from app.sources import validate_existing_citation


def reference_matches(reference, chunk):
    if reference['doc_id']!=chunk.get('doc_id') or reference['version']!=chunk.get('version'):
        return False
    if reference.get('page_number') and reference['page_number']!=chunk.get('page_number'):
        return False
    return (chunk.get('start',-1)<reference['end'] and chunk.get('end',-1)>reference['start']
            and reference['section'] in chunk.get('section',''))


def retrieval_metrics(case, hits, k=5):
    """Each gold span is an evidence unit, not every chunk in its whole section."""
    gold=case.get('gold_evidence',[])
    if not gold:
        return {'recall_at_k':None,'mrr':None,'ndcg_at_k':None,'gold_units':0,'hit_units':0,'k':k}
    by_version={}
    for version in sorted({g['version'] for g in gold}):
        version_gold=[g for g in gold if g['version']==version]
        version_hits=[h for h in hits if h.get('version')==version]
        matched=set(); gains=[]; first=None
        for rank,hit in enumerate(version_hits[:k],1):
            found={i for i,g in enumerate(version_gold) if reference_matches(g,hit)}-matched
            gains.append(1 if found else 0)
            if found and first is None: first=rank
            matched |= found
        dcg=sum(g/math.log2(rank+2) for rank,g in enumerate(gains))
        ideal=sum(1/math.log2(rank+2) for rank in range(min(len(version_gold),k)))
        by_version[version]={'recall_at_k':len(matched)/len(version_gold),'mrr':1/first if first else 0,
                            'ndcg_at_k':dcg/ideal if ideal else 0,'gold_units':len(version_gold),'hit_units':len(matched)}
    return {**{metric:float(np.mean([s[metric] for s in by_version.values()])) for metric in ('recall_at_k','mrr','ndcg_at_k')},
            'gold_units':len(gold),'hit_units':sum(s['hit_units'] for s in by_version.values()),
            'k':k,'aggregation':'macro over gold versions, then macro over eligible cases','per_version':by_version}


def score_answer(case, result):
    answered=result.get('status')=='answered'
    text=normalized(result.get('answer',''))
    facts=case.get('required_facts',[])
    checks=[{'name':f['name'],'matched':answered and any(normalized(a) in text for a in f['alternatives'])}
            for f in facts]
    citations=result.get('citations') or []
    valid=[]; errors=[]
    expected_versions={r['version'] for r in case.get('gold_evidence',[])}
    page_version=[]; gold_alignment=[]
    for citation in citations:
        try:
            validate_existing_citation(citation); valid.append(True)
        except Exception as exc:
            valid.append(False);errors.append(type(exc).__name__+': '+str(exc))
        page_version.append(not expected_versions or citation.get('version') in expected_versions)
        gold_alignment.append(any(reference_matches(g,citation) for g in case.get('gold_evidence',[])))
    conversation=case.get('conversation_assertions',{})
    conversation_ok=all(result.get(k)==v for k,v in conversation.items()) if conversation else None
    return {'status_match':result.get('status')==case['expected_status'],
            'rubric_fact_coverage':sum(c['matched'] for c in checks)/len(checks) if checks else None,
            'rubric_all_facts_present':all(c['matched'] for c in checks) if checks else None,
            'rubric_fact_checks':checks,'citation_count':len(citations),'valid_citations':sum(valid),
            'citation_validity':sum(valid)/len(valid) if valid else None,
            'citation_page_version_validity':sum(page_version)/len(page_version) if page_version else None,
            'citation_gold_alignment':sum(gold_alignment)/len(gold_alignment) if gold_alignment else None,
            'citation_errors':errors,'conversation_assertions_pass':conversation_ok,
            'correct_refusal':case['expected_status']=='insufficient_evidence' and result.get('status')=='insufficient_evidence',
            'false_refusal':case['answerable'] and result.get('status')=='insufficient_evidence',
            'answerability_false_positive':not case['answerable'] and answered,
            'unsupported_answer':None,
            'answer_without_citations':answered and not citations,
            'note':'Rubric literal coverage and gold alignment are automatic proxies; they do not certify semantic correctness.'}


def failure_category(case,result,scores,retrieval):
    if result.get('status')=='unavailable': return 'unavailable'
    if scores.get('citation_errors') or any(e.get('node')=='validation_error' for e in result.get('trace',[])):
        return 'citation_or_schema_validation'
    if case['answerable'] and result.get('status')!='answered':
        if retrieval.get('recall_at_k') is not None and retrieval['recall_at_k']<1: return 'retrieval_miss'
        support=[e.get('parsed',{}) for e in result.get('trace',[]) if e.get('schema')=='Support']
        return 'semantic_checker_reject' if any(s.get('supported') is False for s in support) else 'grader_false_reject'
    if scores.get('answerability_false_positive'): return 'answerability_false_positive'
    if scores.get('rubric_all_facts_present') is False: return 'incomplete_rubric'
    if scores.get('conversation_assertions_pass') is False: return 'conversation_contract'
    if not scores.get('status_match'): return 'wrong_status'
    return None


def mean_present(rows,key):
    values=[r[key] for r in rows if r.get(key) is not None]
    return float(np.mean(values)) if values else None


def summarize(rows,retrieval_only=False):
    retrieval=[r['retrieval'] for r in rows]
    output={'n':len(rows),'retrieval_eligible_n':sum(r['recall_at_k'] is not None for r in retrieval),
            'recall_at_k':mean_present(retrieval,'recall_at_k'),'mrr':mean_present(retrieval,'mrr'),
            'ndcg_at_k':mean_present(retrieval,'ndcg_at_k')}
    if retrieval_only: return output
    scored=[r['scores'] for r in rows]
    answerable=[r for r in rows if r['answerable']]
    no_answer=[r for r in rows if r['expected_status']=='insufficient_evidence']
    total_citations=sum(s['citation_count'] for s in scored)
    times=[r['seconds'] for r in rows]
    output.update(status_accuracy=float(np.mean([s['status_match'] for s in scored])) if scored else None,
        rubric_fact_coverage=mean_present(scored,'rubric_fact_coverage'),
        answerable_n=len(answerable),unanswerable_n=len(no_answer),
        correct_refusal_rate=sum(r['scores']['correct_refusal'] for r in no_answer)/len(no_answer) if no_answer else None,
        false_refusal_rate=sum(r['scores']['false_refusal'] for r in answerable)/len(answerable) if answerable else None,
        answerability_false_positive_answers=sum(s['answerability_false_positive'] for s in scored),
        unsupported_answers=None,
        semantic_review_n=0,
        semantic_review_completion=0.0,
        semantic_review_status='unreviewed',
        answers_without_citations=sum(s['answer_without_citations'] for s in scored),
        citations_n=total_citations,
        citation_validity=sum(s['valid_citations'] for s in scored)/total_citations if total_citations else None,
        citation_gold_alignment=mean_present(scored,'citation_gold_alignment'),
        p50_seconds=float(np.percentile(times,50)) if times else None,
        p95_seconds=float(np.percentile(times,95)) if times else None,
        llm_calls=sum(r.get('llm_calls',0) or 0 for r in rows),
        failure_categories=dict(Counter(r['failure_category'] for r in rows if r.get('failure_category'))),
        status_counts=dict(Counter(r['actual_status'] for r in rows)),
        semantic_accuracy=None,
        semantic_accuracy_note='Not measured: automatic rubric matching cannot detect all unsupported claims. Complete review_queue.json to populate reviewed metrics.')
    return output


def evaluate_gates(summary, gates, retrieval_only=False):
    checks=[]
    for name,rule in gates.items():
        if name.startswith('_'): continue
        if retrieval_only and name not in ('n','recall_at_k','mrr','ndcg_at_k'): continue
        value=summary.get(name)
        required=rule.get('required',True)
        passed=(not required) if value is None else True
        if value is not None:
            if 'min' in rule: passed &= value>=rule['min']
            if 'max' in rule: passed &= value<=rule['max']
        checks.append({'metric':name,'value':value,'rule':rule,'passed':bool(passed)})
    return {'passed':all(c['passed'] for c in checks),'checks':checks,
            'note':'Engineering release checks only. Passing does not substitute for semantic review.'}
