"""Attribute release reviews without mutating raw results or claiming AI is human."""
from __future__ import annotations

import argparse
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path

from .release_dataset import read_json
from .release_metrics import release_gates,wilson


def apply_release_reviews(report,reviews,gates):
    result=copy.deepcopy(report)
    if result.get('retrieval_only'): raise ValueError('Retrieval-only runs have no generated-answer human review')
    raw={(mode,row['case_id']):row for mode,block in report['modes'].items() for row in block['rows']}
    human={};assisted={};seen=set()
    for review in reviews:
        key=(review.get('mode'),review.get('case_id'))
        if key not in raw or key in seen: raise ValueError(f'Unknown or duplicate review {key}')
        seen.add(key)
        correct=review.get('semantic_correct')
        if correct is None: correct=review.get('sem_correct')
        if review.get('semantic_correct') is not None and review.get('sem_correct') is not None and review['semantic_correct']!=review['sem_correct']:
            raise ValueError(f'Conflicting semantic correctness fields: {key}')
        unsupported=review.get('unsupported_answer')
        if correct is None and unsupported is None: continue
        if not isinstance(correct,bool) or not isinstance(unsupported,bool):
            raise ValueError(f'Both semantic_correct and unsupported_answer must be boolean: {key}')
        kind=review.get('reviewer_kind')
        if kind not in ('human_owner','independent_human','model_assisted'):
            raise ValueError(f'Explicit reviewer_kind required: {key}')
        if not str(review.get('reviewer') or '').strip() or not str(review.get('review_note') or '').strip():
            raise ValueError(f'Attributed reviewer and source-grounded review note required: {key}')
        if unsupported and raw[key]['actual_status']!='answered':
            raise ValueError(f'Unsupported answer flag applies to answered output; use semantic_correct=false for false refusals: {key}')
        filled={**review,'semantic_correct':correct}
        (assisted if kind=='model_assisted' else human)[key]=filled
    for mode,block in result['modes'].items():
        values=[(raw[(mode,row['case_id'])],human[(mode,row['case_id'])]) for row in block['rows'] if (mode,row['case_id']) in human]
        complete=bool(block['rows']) and len(values)==len(block['rows'])
        correct=wilson(sum(r['semantic_correct'] for _,r in values),len(values))
        answered=[r for rawrow,r in values if rawrow['actual_status']=='answered']
        unsupported=wilson(sum(r['unsupported_answer'] for r in answered),len(answered))
        summary=block['summary']
        summary.update(human_review_n=len(values),human_review_completion=len(values)/len(block['rows']) if block['rows'] else 0,
            independent_human_review_n=sum(r['reviewer_kind']=='independent_human' for _,r in values),
            model_assisted_review_n=sum(key[0]==mode for key in assisted),
            human_review_status='self_declared_human_review_complete' if complete else 'human_review_incomplete',
            human_semantic_accuracy=correct['rate'],
            human_semantic_accuracy_lower_bound=correct['low'] if complete else None,
            human_unsupported_answers=sum(r['unsupported_answer'] for r in answered) if complete else None,
            human_unsupported_answer_rate_upper_bound=unsupported['high'] if complete else None,
            human_review_intervals_95={'semantic_correctness':correct,'unsupported_answer_among_answered':unsupported},
            semantic_accuracy_note='Reviewer identity is self-declared. Model-assisted reviews never count toward human gates; owner review is not independent blind review. Partial review intervals describe reviewed rows, not unreviewed output.')
        block['gates']=release_gates(summary,gates)
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--reviews',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--enforce-gates',action='store_true')
    args=parser.parse_args(argv)
    path=args.run/'results.json';output=args.output or args.run/'reviewed-results.json'
    if output.resolve()==path.resolve(): raise ValueError('Raw results cannot be overwritten')
    if output.exists(): raise FileExistsError('Choose a new output; existing review result is immutable')
    report=read_json(path)
    if not report.get('completed_at'): raise ValueError('Review aggregation requires a completed run')
    result=apply_release_reviews(report,read_json(args.reviews),read_json(args.run/'gates.snapshot.json'))
    result['review_provenance']={'reviewed_at':datetime.now().astimezone().isoformat(),
        'raw_results_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'reviews_sha256':hashlib.sha256(args.reviews.read_bytes()).hexdigest(),
        'attribution':'Self-declared kind/identity; model-assisted never counted as human.'}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print(output)
    if args.enforce_gates and any(not b['gates']['passed'] or not b['protocol_valid'] for b in result['modes'].values()): return 3
    return 0


if __name__=='__main__':
    raise SystemExit(main())
