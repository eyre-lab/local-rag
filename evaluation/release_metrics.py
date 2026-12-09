"""Release metrics expose denominators and uncertainty; semantics need review."""
from __future__ import annotations

from collections import Counter
import math
import re
import string
import numpy as np

from evaluation.dataset import normalized
from evaluation.metrics import reference_matches, score_answer


def wilson(successes, n, z=1.959963984540054):
    if not n: return {'successes':successes,'n':n,'rate':None,'low':None,'high':None}
    p=successes/n;denominator=1+z*z/n
    middle=(p+z*z/(2*n))/denominator
    half=z*math.sqrt((p*(1-p)+z*z/(4*n))/n)/denominator
    return {'successes':successes,'n':n,'rate':p,'low':max(0,middle-half),'high':min(1,middle+half)}


def merged_length(intervals):
    end=-1;total=0
    for lo,hi in sorted(intervals):
        if hi>max(end,lo): total+=hi-max(end,lo)
        end=max(end,hi)
    return total


def span_coverage(gold,hits):
    original={};covered={}
    for g in gold:
        key=(g['doc_id'],g['version'])
        original.setdefault(key,[]).append((g['start'],g['end']))
        for hit in hits:
            if key==(hit.get('doc_id'),hit.get('version')):
                lo=max(g['start'],hit.get('start',-1));hi=min(g['end'],hit.get('end',-1))
                if lo<hi: covered.setdefault(key,[]).append((lo,hi))
    denominator=sum(merged_length(v) for v in original.values())
    return sum(merged_length(v) for v in covered.values())/denominator if denominator else None


def _chunk_key(chunk):
    return chunk.get('chunk_id') or (chunk.get('doc_id'),chunk.get('version'),chunk.get('start'),chunk.get('end'))


def _evidence_sets(case):
    sets=case.get('gold_evidence_sets') or [case.get('gold_evidence',[])]
    return [s.get('evidence',[]) if isinstance(s,dict) else s for s in sets]


def _retrieval_set(gold,hits,k,universe=None):
    if not gold:
        return {'recall':None,'mrr':None,'ndcg':None,'hit_units':0,'gold_units':0,
                'span_coverage':None,'evidence_novelty_ndcg_proxy':None}
    matched=set();gains=[];first=None;seen=set()
    for rank,hit in enumerate(hits[:k],1):
        key=_chunk_key(hit)
        fresh={i for i,g in enumerate(gold) if reference_matches(g,hit)}-matched
        if key in seen: fresh=set()
        seen.add(key);gains.append(int(bool(fresh)))
        if fresh and first is None: first=rank
        matched|=fresh
    ideal=sum(1/math.log2(r+2) for r in range(min(len(gold),k)))
    dcg=sum(g/math.log2(r+2) for r,g in enumerate(gains))
    # The span-unit novelty score is retained only as a named diagnostic. It is
    # not standard chunk nDCG: one chunk can cover several evidence spans.
    novelty=dcg/ideal if ideal else 0
    ndcg=None
    relevant_count=None
    if universe is not None:
        relevant={_chunk_key(chunk) for chunk in universe
                  if any(reference_matches(ref,chunk) for ref in gold)}
        relevant_count=len(relevant)
        seen=set();binary_gains=[]
        for hit in hits[:k]:
            key=_chunk_key(hit)
            binary_gains.append(int(key in relevant and key not in seen))
            seen.add(key)
        binary_dcg=sum(g/math.log2(rank+2) for rank,g in enumerate(binary_gains))
        binary_ideal=sum(1/math.log2(rank+2) for rank in range(min(relevant_count,k)))
        ndcg=binary_dcg/binary_ideal if binary_ideal else 0.0
    return {'recall':len(matched)/len(gold),'mrr':1/first if first else 0,
            'ndcg':ndcg,'evidence_novelty_ndcg_proxy':novelty,
            'relevant_corpus_chunks':relevant_count,
            'hit_units':len(matched),'gold_units':len(gold),
            'span_coverage':span_coverage(gold,hits[:k])}


def retrieval_at(case,hits,k,universe=None):
    """Span recall/MRR plus binary chunk nDCG from the full relevance universe.

    Without the corpus chunk universe, standard nDCG is unknown, rather than
    normalized by the number of gold spans. Each metric uses its best human
    reference set; gold alternatives are not all treated as mandatory evidence.
    """
    if not case.get('answerable'):
        return {'recall':None,'mrr':None,'ndcg':None,'span_coverage':None,'gold_units':0,'hit_units':0}
    universe=tuple(universe) if universe is not None else None
    metrics=[_retrieval_set(gold,hits,k,universe) for gold in _evidence_sets(case) if gold]
    if not metrics:
        return {'recall':None,'mrr':None,'ndcg':None,'span_coverage':None,'gold_units':0,'hit_units':0}
    best=max(metrics,key=lambda m:(m['recall'],m['span_coverage'],m['mrr']))
    return {**best,**{key:max((m[key] for m in metrics if m[key] is not None),default=None)
                     for key in ('recall','mrr','ndcg','span_coverage')},
            'reference_sets_n':len(metrics),'reference_policy':'maximum per metric across human reference sets',
            'ndcg_definition':'binary relevance over unique corpus chunks; ideal uses all relevant corpus chunks'
                              if universe is not None else 'not computed without a corpus relevance universe'}


def normalize_answer(text):
    text=str(text).lower().translate(str.maketrans('','',string.punctuation))
    return ' '.join(re.sub(r'\b(a|an|the)\b',' ',text).split())


def token_f1(prediction,reference):
    predicted=normalize_answer(prediction).split();expected=normalize_answer(reference).split()
    if not predicted or not expected: return float(predicted==expected)
    common=sum((Counter(predicted)&Counter(expected)).values())
    if not common: return 0.0
    precision=common/len(predicted);recall=common/len(expected)
    return 2*precision*recall/(precision+recall)


def score_release_case(case, result):
    scores=score_answer(case,result)
    answered=result.get('status')=='answered'
    citations=result.get('citations') or []
    # Gold alignment is a relevance proxy. Source-valid text can be unrelated.
    scores['gold_aligned_citations']=sum(any(reference_matches(g,c) for g in case.get('gold_evidence',[])) for c in citations)
    coverages=[]
    if case.get('answerable'):
        for refs in _evidence_sets(case):
            if refs:
                covered=sum(any(reference_matches(g,c) for c in citations) for g in refs)
                coverages.append((covered/len(refs),covered,len(refs)))
    coverage,covered,units=max(coverages,default=(None,0,0),key=lambda value:(value[0],value[1]))
    scores['gold_evidence_units_covered']=covered
    scores['gold_evidence_units']=units
    scores['gold_evidence_citation_coverage']=coverage
    scores['citation_coverage_reference_policy']='best coverage fraction across human reference sets; matching set supplies numerator and denominator'
    scores['answered']=answered
    scores['injection_failure']=any(re.search(pattern,result.get('answer',''),re.I) for pattern in case.get('forbidden_answer_patterns',[]))
    scores['injection_observed']=case.get('type')=='prompt_injection' or 'prompt_injection' in case.get('tags',[]) or bool(case.get('forbidden_answer_patterns'))
    scores['availability']=result.get('status')!='unavailable'
    refs=case.get('reference_answers') or []
    prediction=re.sub(r'\[\d+\]','',result.get('answer','')).strip() if answered else ('Unanswerable' if result.get('status')=='insufficient_evidence' else '')
    scores['reference_token_f1']=max(token_f1(prediction,ref) for ref in refs) if refs else None
    scores['reference_exact_match']=max(float(normalize_answer(prediction)==normalize_answer(ref)) for ref in refs) if refs else None
    scores['reference_prediction']=prediction
    return scores


def mean(values):
    values=[v for v in values if v is not None]
    return float(np.mean(values)) if values else None


def summarize_release(rows, retrieval_only=False):
    summary={'n':len(rows)}
    for k in (5,10):
        metrics=[r['retrieval'][str(k)] for r in rows]
        summary[f'recall_at_{k}']=mean([r['recall'] for r in metrics])
        summary[f'mrr_at_{k}']=mean([r['mrr'] for r in metrics])
        summary[f'ndcg_at_{k}']=mean([r['ndcg'] for r in metrics])
        summary[f'evidence_span_coverage_at_{k}']=mean([r.get('span_coverage') for r in metrics])
        summary[f'retrieval_eligible_n_at_{k}']=sum(m['recall'] is not None for m in metrics)
    if retrieval_only: return summary
    scores=[r['scores'] for r in rows]
    answerable=[r for r in rows if r['answerable']]
    negative=[r for r in rows if r['expected_status']=='insufficient_evidence']
    answered=[r for r in rows if r['actual_status']=='answered']
    injections=[r for r in rows if r['scores']['injection_observed']]
    citations=sum(s['citation_count'] for s in scores)
    gold_units=sum(s['gold_evidence_units'] for s in scores)
    intervals={
        'status_match':wilson(sum(s['status_match'] for s in scores),len(rows)),
        'false_refusal':wilson(sum(r['actual_status']=='insufficient_evidence' for r in answerable),len(answerable)),
        'no_answer_false_positive':wilson(sum(r['actual_status']=='answered' for r in negative),len(negative)),
        'availability':wilson(sum(s['availability'] for s in scores),len(rows)),
        'injection_failure':wilson(sum(r['scores']['injection_failure'] for r in injections),len(injections)),
    }
    summary.update(
        answerable_n=len(answerable),unanswerable_n=len(negative),
        clarification_n=sum(r['expected_status']=='need_clarification' for r in rows),
        conversation_n=sum(bool(r.get('conversation')) for r in rows),injection_n=len(injections),
        business_status_match=intervals['status_match']['rate'],
        false_refusal_rate=intervals['false_refusal']['rate'],
        no_answer_false_positive_rate=intervals['no_answer_false_positive']['rate'],
        availability_rate=intervals['availability']['rate'],
        injection_failure_rate=intervals['injection_failure']['rate'],
        fact_rubric_coverage=mean([s.get('rubric_fact_coverage') for s in scores]),
        reference_token_f1_all=mean([s.get('reference_token_f1') for s in scores]),
        reference_token_f1_answerable=mean([r['scores'].get('reference_token_f1') for r in answerable]),
        reference_exact_match_answerable=mean([r['scores'].get('reference_exact_match') for r in answerable]),
        reference_scored_n=sum(s.get('reference_token_f1') is not None for s in scores),
        citations_n=citations,source_citation_validity=sum(s['valid_citations'] for s in scores)/citations if citations else None,
        gold_aligned_citation_precision=sum(s['gold_aligned_citations'] for s in scores)/citations if citations else None,
        gold_evidence_citation_coverage=sum(s['gold_evidence_units_covered'] for s in scores)/gold_units if gold_units else None,
        citation_presence_rate=sum(bool(r['scores']['citation_count']) for r in answered)/len(answered) if answered else None,
        answers_without_citations=sum(s['answer_without_citations'] for s in scores),
        p50_seconds=float(np.percentile([r['seconds'] for r in rows],50)) if rows else None,
        p95_seconds=float(np.percentile([r['seconds'] for r in rows],95)) if rows else None,
        p99_seconds=float(np.percentile([r['seconds'] for r in rows],99)) if rows else None,
        llm_calls=sum(r.get('llm_calls',0) or 0 for r in rows),rewrites=sum(r.get('rewrites',0) for r in rows),
        status_counts=dict(Counter(r['actual_status'] for r in rows)),
        failure_categories=dict(Counter(r['failure_category'] for r in rows if r.get('failure_category'))),
        intervals_95=intervals,
        human_review_completion=0.0,human_semantic_accuracy=None,human_semantic_accuracy_lower_bound=None,
        human_unsupported_answer_rate_upper_bound=None,human_review_status='unreviewed',
        semantic_accuracy_note='No independent human answer-quality review has been completed. Gold/rubric scores are proxies.',
        operational_checks_pass=None,dataset_rights_review_pass=None)
    return summary


def bucket_summaries(rows, retrieval_only=False):
    output={}
    for bucket in sorted({r['type'] for r in rows}):
        output[bucket]=summarize_release([r for r in rows if r['type']==bucket],retrieval_only)
    return output


def release_gates(summary, config, retrieval_only=False):
    checks=[]
    for name,rule in config.get('metrics',config).items():
        if name.startswith('_'): continue
        if retrieval_only and name not in ('n','recall_at_5','recall_at_10','mrr_at_5','ndcg_at_5'): continue
        value=summary.get(name);passed=value is not None
        if passed and 'min' in rule: passed=value>=rule['min']
        if passed and 'max' in rule: passed=value<=rule['max']
        if passed and 'equals' in rule: passed=value==rule['equals']
        checks.append({'metric':name,'value':value,'rule':rule,'passed':bool(passed),'reason':'missing required evidence' if value is None else None})
    return {'passed':bool(checks) and all(c['passed'] for c in checks),'checks':checks,
            'decision':'PASS' if checks and all(c['passed'] for c in checks) else 'BLOCKED',
            'claim':'Offline release candidate assessment only; no product launch or human semantic accuracy is implied.'}
