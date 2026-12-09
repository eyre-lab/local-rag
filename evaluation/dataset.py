"""Source verification and topic-disjoint data selection."""
from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path
import re

from app.index import ROOT, read_source


def normalized(text):
    return re.sub(r'\s+|`', '', str(text)).lower()


def load_dataset(path=ROOT/'eval/v2/dataset.json', split=None):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    cases=data['cases'] if isinstance(data,dict) else data
    return [c for c in cases if split in (None,'all') or c['split']==split]


def validate_dataset(data, corpus_dir=ROOT/'corpus'):
    """Return annotation errors, including stale source spans and group leaks."""
    if isinstance(data,(str,Path)):
        data=json.loads(Path(data).read_text(encoding='utf-8'))
    cases=data['cases'] if isinstance(data,dict) else data
    manifest=json.loads((Path(corpus_dir)/'manifest.json').read_text(encoding='utf-8'))
    documents={d['doc_id']:d for d in manifest['documents']}
    sources={key:read_source(Path(corpus_dir)/doc['path']) for key,doc in documents.items()}
    errors=[]; groups={}; seen=set()
    for case in cases:
        key=case.get('id','missing-id')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',key):
            errors.append(f'{key}: unsafe case id')
        if key in seen: errors.append(f'{key}: duplicate id')
        seen.add(key)
        for field in ('group','split','type','question','version','answerable','expected_status','required_facts','gold_evidence','source_kind'):
            if field not in case: errors.append(f'{key}: missing {field}')
        group,split=case.get('group'),case.get('split')
        if split not in ('dev','test'): errors.append(f'{key}: invalid split')
        if group in groups and groups[group]!=split: errors.append(f'{key}: topic group leaks across splits')
        groups[group]=split
        if case.get('expected_status') not in ('answered','insufficient_evidence','need_clarification'):
            errors.append(f'{key}: invalid expected status')
        if case.get('answerable') != (case.get('expected_status')=='answered'):
            errors.append(f'{key}: inconsistent answerability')
        if case.get('answerable') and not case.get('gold_evidence'):
            errors.append(f'{key}: answerable case lacks evidence')
        for reference in case.get('gold_evidence',[]):
            source=sources.get(reference.get('doc_id'))
            if source is None:
                errors.append(f'{key}: unknown gold document');continue
            if source[reference['start']:reference['end']]!=reference['quote']:
                errors.append(f'{key}: stale gold source span')
            if hashlib.sha256(source.encode()).hexdigest()!=reference['source_sha']:
                errors.append(f'{key}: stale gold source digest')
            if documents[reference['doc_id']]['version']!=reference['version']:
                errors.append(f'{key}: wrong gold version')
            if f"## {reference['section']}\n" not in source:
                errors.append(f'{key}: unknown gold section')
        combined=normalized('\n'.join(r['quote'] for r in case.get('gold_evidence',[])))
        for fact in case.get('required_facts',[]):
            alternatives=fact.get('alternatives',[])
            if not alternatives or not any(normalized(v) in combined for v in alternatives):
                errors.append(f'{key}: required fact {fact.get("name")} is not supported by its gold spans')
    if isinstance(data,dict):
        for name,digest in data.get('source_hashes',{}).items():
            actual=hashlib.sha256(read_source(Path(corpus_dir)/name).encode()).hexdigest()
            if actual!=digest: errors.append(f'{name}: dataset source fingerprint changed')
    return errors


def select_cases(cases, limit=None):
    """Round-robin topic groups rather than taking only the first large topic."""
    if limit is None: return list(cases)
    grouped=defaultdict(list)
    for case in cases: grouped[case['group']].append(case)
    queues={group:deque(sorted(rows,key=lambda c:(c['type']!='conversation',c['type'],c['id'])))
            for group,rows in sorted(grouped.items())}
    result=[]
    while len(result)<limit and any(queues.values()):
        for queue in queues.values():
            if queue and len(result)<limit: result.append(queue.popleft())
    return result


def main(argv=None):
    import argparse
    import sys
    parser=argparse.ArgumentParser(description='Validate evaluation labels against original source spans and topic splits.')
    parser.add_argument('--validate',type=Path,required=True,metavar='DATASET')
    parser.add_argument('--corpus-dir',type=Path,default=ROOT/'corpus')
    args=parser.parse_args(argv)
    try:
        errors=validate_dataset(args.validate,args.corpus_dir)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        errors=[f'{type(exc).__name__}: {exc}']
    for error in errors: print(error,file=sys.stderr)
    if errors: return 1
    cases=load_dataset(args.validate)
    print(json.dumps({'valid':True,'cases':len(cases),'dev':sum(c['split']=='dev' for c in cases),
                      'test':sum(c['split']=='test' for c in cases)},ensure_ascii=False))
    return 0


if __name__=='__main__': raise SystemExit(main())
