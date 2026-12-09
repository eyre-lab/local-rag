"""Aggregate explicitly attributed reviews without changing raw execution records."""
from __future__ import annotations
import argparse
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path

from .metrics import evaluate_gates

KINDS={'human_owner','independent_human','model_assisted'}


def apply_reviews(report,reviews,gates):
    """Human attribution is self-declared; model review cannot open human gates."""
    result=copy.deepcopy(report)
    allowed={(mode,row['case_id']) for mode,block in result['modes'].items() for row in block['rows']}
    seen=set();verified={};assisted={}
    for item in reviews:
        key=(item.get('mode'),item.get('case_id'))
        if key not in allowed or key in seen: raise ValueError(f'Unknown/duplicate review: {key}')
        seen.add(key)
        values=(item.get('semantic_correct'),item.get('unsupported_answer'))
        if all(v is None for v in values): continue
        if not all(isinstance(v,bool) for v in values): raise ValueError(f'Review booleans must both be filled: {key}')
        kind=item.get('reviewer_kind')
        if kind not in KINDS: raise ValueError(f'Explicit reviewer_kind required: {key}')
        if not str(item.get('reviewer') or '').strip() or not str(item.get('review_note') or '').strip():
            raise ValueError(f'Attributed reviewer and source-based review note required: {key}')
        (assisted if kind=='model_assisted' else verified)[key]=item
    for mode,block in result['modes'].items():
        rows=[verified[(mode,r['case_id'])] for r in block['rows'] if (mode,r['case_id']) in verified]
        n=len(block['rows']);complete=len(rows)==n and n>0
        summary=block['summary']
        summary.update(semantic_review_n=len(rows),semantic_review_completion=len(rows)/n if n else 0.0,
            semantic_review_status='self_declared_human_review_complete' if complete else 'human_review_incomplete',
            semantic_accuracy=sum(r['semantic_correct'] for r in rows)/len(rows) if rows else None,
            unsupported_answers=sum(r['unsupported_answer'] for r in rows) if complete else None,
            model_assisted_review_n=sum(key[0]==mode for key in assisted),
            independent_human_review_n=sum(r['reviewer_kind']=='independent_human' for r in rows),
            semantic_accuracy_note='Review attribution is self-declared and not identity-verified. Owner review is not an independent blind benchmark; model-assisted review never counts toward human gates.')
        block['gates']=evaluate_gates(summary,gates,result['provenance'].get('retrieval_only',False))
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True,help='Directory containing immutable results.json and gates.snapshot.json')
    parser.add_argument('--reviews',type=Path,required=True,help='Filled copy of review_queue.json')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--enforce-gates',action='store_true')
    args=parser.parse_args(argv)
    output=args.output or args.run/'reviewed-results.json'
    if output.exists(): raise FileExistsError('Review output exists; choose another --output')
    raw_path=args.run/'results.json'
    report=json.loads(raw_path.read_text(encoding='utf-8'))
    reviews=json.loads(args.reviews.read_text(encoding='utf-8'))
    gates=json.loads((args.run/'gates.snapshot.json').read_text(encoding='utf-8'))
    result=apply_reviews(report,reviews,gates)
    result['review_provenance']={'reviewed_at':datetime.now().astimezone().isoformat(),
        'raw_results_sha256':hashlib.sha256(raw_path.read_bytes()).hexdigest(),
        'reviews_sha256':hashlib.sha256(args.reviews.read_bytes()).hexdigest(),
        'attribution':'Self-declared reviewer_kind; model_assisted never counted as human.'}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(output)
    if args.enforce_gates and any(not b['gates']['passed'] or not b['protocol_valid'] for b in result['modes'].values()):
        return 3
    return 0


if __name__=='__main__': raise SystemExit(main())
