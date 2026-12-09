"""Validate PDF-grounded release cases; validation is not human annotation."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from app.index import ROOT, read_source
from evaluation.dataset import normalized, select_cases


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def load_cases(path, split=None):
    data=read_json(path)
    cases=data['cases'] if isinstance(data,dict) else data
    selected=[]
    for original in cases:
        if split not in (None,'all') and original.get('split')!=split: continue
        case=dict(original)
        case.setdefault('source',case.get('source_kind','unspecified'))
        if case.get('type','').startswith('qasper_'):
            case.setdefault('answer_type',case['type'][len('qasper_'):])
        selected.append(case)
    return selected


def validate_release_dataset(data, corpus_dir):
    """Require exact gold spans and prevent declared holdout units leaking."""
    if isinstance(data,(str,Path)): data=read_json(data)
    cases=data.get('cases',[]) if isinstance(data,dict) else data
    corpus_dir=Path(corpus_dir).resolve()
    manifest=read_json(corpus_dir/'manifest.json')
    documents={d['doc_id']:d for d in manifest['documents']}
    sources={};hashes={};maps={}
    errors=[];seen=set();groups={};anchors={}
    for doc_id,document in documents.items():
        path=(corpus_dir/document['path']).resolve()
        if not path.is_relative_to(corpus_dir):
            errors.append(f'{doc_id}: source path escapes corpus');continue
        text=read_source(path)
        sources[doc_id]=text;hashes[doc_id]=hashlib.sha256(text.encode('utf-8')).hexdigest()
        if document.get('source_type')=='pdf':
            path=(corpus_dir/document['source_map_path']).resolve()
            if not path.is_relative_to(corpus_dir):
                errors.append(f'{doc_id}: PDF map escapes corpus');continue
            maps[doc_id]=read_json(path)
    for case in cases:
        name=case.get('id','missing-id')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',name):
            errors.append(f'{name}: unsafe case id')
        if name in seen: errors.append(f'{name}: duplicate id')
        seen.add(name)
        for field in ('group','split','type','question','answerable','expected_status','gold_evidence'):
            if field not in case: errors.append(f'{name}: missing {field}')
        if case.get('split') not in ('dev','test'): errors.append(f'{name}: invalid split')
        if not isinstance(case.get('answerable'),bool): errors.append(f'{name}: answerable must be boolean')
        if case.get('answerable') != (case.get('expected_status')=='answered'):
            errors.append(f'{name}: answerability/status mismatch')
        if case.get('expected_status') not in ('answered','insufficient_evidence','need_clarification'):
            errors.append(f'{name}: unknown expected status')
        if not str(case.get('question','')).strip(): errors.append(f'{name}: empty question')
        units=case.get('isolation_groups') or [case.get('isolation_group') or case.get('group')]
        if not isinstance(units,list) or not all(isinstance(x,str) and x.strip() for x in units):
            errors.append(f'{name}: invalid isolation groups');units=[]
        for unit in units:
            previous=groups.setdefault(unit,case.get('split'))
            if previous!=case.get('split'): errors.append(f'{name}: holdout group leaks across dev/test: {unit}')
        gold=case.get('gold_evidence',[])
        doc_ids=case.get('doc_ids')
        if doc_ids is not None and (not isinstance(doc_ids,list) or not doc_ids or any(d not in documents for d in doc_ids)):
            errors.append(f'{name}: invalid document scope IDs')
        if case.get('answerable') and not gold: errors.append(f'{name}: answerable case lacks gold evidence')
        union_keys={(g.get('doc_id'),g.get('version'),g.get('start'),g.get('end'),g.get('quote')) for g in gold}
        for references in case.get('gold_evidence_sets',[]):
            if isinstance(references,dict): references=references.get('evidence',[])
            if not references and case.get('answerable'): errors.append(f'{name}: empty reference evidence set')
            for ref in references:
                key=(ref.get('doc_id'),ref.get('version'),ref.get('start'),ref.get('end'),ref.get('quote'))
                if key not in union_keys: errors.append(f'{name}: reference set evidence absent from validated union')
        for ref in gold:
            doc_id=ref.get('doc_id');text=sources.get(doc_id)
            if text is None: errors.append(f'{name}: unknown gold document');continue
            lo,hi=ref.get('start'),ref.get('end')
            if not isinstance(lo,int) or not isinstance(hi,int) or not 0<=lo<hi<=len(text):
                errors.append(f'{name}: invalid gold span');continue
            if text[lo:hi]!=ref.get('quote'): errors.append(f'{name}: stale gold quote/span')
            if hashes[doc_id]!=ref.get('source_sha'): errors.append(f'{name}: stale source digest')
            if documents[doc_id]['version']!=ref.get('version'): errors.append(f'{name}: wrong gold version')
            if doc_ids is not None and doc_id not in doc_ids: errors.append(f'{name}: gold evidence outside document scope')
            if not str(ref.get('section','')).strip(): errors.append(f'{name}: gold section required')
            # Even two differently named groups cannot split the exact same
            # document/section across dev and test.
            anchor=(doc_id,ref.get('section'))
            previous=anchors.setdefault(anchor,case.get('split'))
            if previous!=case.get('split'): errors.append(f'{name}: gold section leaks across dev/test')
            if doc_id in maps:
                page=next((p for p in maps[doc_id]['pages'] if p['page_number']==ref.get('page_number')),None)
                if page is None or not page['text_start']<=lo<hi<=page['text_end']:
                    errors.append(f'{name}: gold span is not on the declared PDF physical page')
        joined=normalized('\n'.join(g.get('quote','') for g in gold))
        for fact in case.get('required_facts',[]):
            alternatives=fact.get('alternatives',[])
            if not alternatives or not any(normalized(a) in joined for a in alternatives):
                errors.append(f'{name}: unsupported required fact {fact.get("name")}')
        if case.get('conversation') and (not isinstance(case['conversation'],list) or len(case['conversation'])<2):
            errors.append(f'{name}: conversation needs at least two turns')
        for pattern in case.get('forbidden_answer_patterns',[]):
            try: re.compile(pattern,re.I)
            except re.error: errors.append(f'{name}: invalid forbidden-answer regex')
    return errors


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path,required=True)
    parser.add_argument('--corpus-dir',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        errors=validate_release_dataset(args.dataset,args.corpus_dir)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        errors=[f'{type(exc).__name__}: {exc}']
    if errors:
        for error in errors: print(error)
        return 1
    cases=load_cases(args.dataset)
    print(json.dumps({'valid':True,'n':len(cases),'splits':dict(Counter(c['split'] for c in cases)),
                      'types':dict(Counter(c['type'] for c in cases))},ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
