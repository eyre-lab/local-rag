"""Run frozen, resumable real-model release-candidate evaluation.

The document-scoped QASPER task and title-augmented global search are different
protocols and must be reported separately. No generation output is fixed/cached.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.conversation import ChatSession
from app.graph import Agent,resolve_scope
from app.index import ROOT,build_index
from app.ollama_client import OllamaClient
from app.retrieve import Index
from app.settings import load_settings
from evaluation.metrics import failure_category
from evaluation.release_dataset import load_cases,read_json,select_cases,validate_release_dataset
from evaluation.release_metrics import bucket_summaries,retrieval_at,release_gates,score_release_case,summarize_release

MODES={
    'dense':{'retrieval_mode':'dense','max_rewrites':0},
    'hybrid':{'retrieval_mode':'hybrid','max_rewrites':0},
    'agent':{'retrieval_mode':'hybrid','max_rewrites':1},
}


def digest(data): return hashlib.sha256(data).hexdigest()


def write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    os.replace(temporary,path)


class ScopedIndex:
    def __init__(self,index,mode,doc_ids=None):
        self.index,self.mode,self.doc_ids=index,mode,doc_ids
    def __getattr__(self,name): return getattr(self.index,name)
    def search(self,query,versions,k=5,mode=None,doc_ids=None):
        return self.index.search(query,versions,k=k,mode=self.mode,doc_ids=self.doc_ids)


def query_for(case,scope):
    if scope=='global':
        title=case.get('paper_title') or case.get('title')
        if title: return f'Paper: {title}\nQuestion: {case["question"]}'
    return case['question']


def source_files():
    return sorted(p for folder in ('app','evaluation','scripts') for p in (ROOT/folder).rglob('*.py')
                  if '__pycache__' not in p.parts)


def input_signature(args,config,identities,index,cases):
    return {'dataset_sha256':digest(args.dataset.read_bytes()),'gates_sha256':digest(args.gate.read_bytes()),
            'config':config,'model_identities':identities,'index_snapshot':index.snapshot,
            'modes':args.modes,'scope':args.scope,'split':args.split,'limit':args.limit,
            'selected_case_ids':[c['id'] for c in cases],'retrieval_only':args.retrieval_only,
            'source_hashes':{p.relative_to(ROOT).as_posix():digest(p.read_bytes()) for p in source_files()},
            'operational_report_sha256':digest(args.operational_report.read_bytes()) if args.operational_report else None}


def freeze(output,args,signature,index):
    for p in source_files():
        relative=p.relative_to(ROOT);target=output/'source'/relative
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(p.read_bytes())
    for name in ('pyproject.toml','requirements.lock.txt','LICENSE','THIRD_PARTY_NOTICES.md'):
        p=ROOT/name
        if p.exists(): shutil.copyfile(p,output/'source'/name)
    write(output/'config.snapshot.json',signature['config'])
    shutil.copyfile(args.dataset,output/'dataset.snapshot.json')
    shutil.copyfile(args.gate,output/'gates.snapshot.json')
    if args.operational_report: shutil.copyfile(args.operational_report,output/'operational.snapshot.json')
    manifest=read_json(args.corpus_dir/'manifest.json')
    # Extracted text and maps are copied, not merely hashed. Public source PDF
    # bytes may be large: their source URL/digest remain in the corpus manifest.
    for document in manifest['documents']:
        for key in ('path','source_map_path'):
            if not document.get(key): continue
            source=(args.corpus_dir/document[key]).resolve()
            if not source.is_relative_to(args.corpus_dir): raise ValueError('Source escapes corpus')
            target=output/'corpus'/document[key]
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
    for name in ('manifest.json',):
        shutil.copyfile(args.corpus_dir/name,output/'corpus'/name)
    if manifest.get('import_report_path'):
        source=(args.corpus_dir/manifest['import_report_path']).resolve()
        target=output/'corpus'/manifest['import_report_path'];target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
    meta={'run_id':output.name,'started_at':datetime.now().astimezone().isoformat(),
          'input_signature':signature,'index_meta':index.meta,'python':sys.version,'platform':platform.platform(),
          'comparison_protocol':'B0 dense, B1 dense+BM25/RRF, B2 same hybrid with <=1 rewrite. Every mode retains grade/select/verify.',
          'scope_protocol':'document filters the declared paper IDs; global adds the paper title and searches the full indexed corpus without document filters.',
          'latency_protocol':'Measured warm end-to-end Agent/session wall time, including actual query embeddings. No query-embedding or generation cache. Separate top-10 diagnostic retrieval runs after each measured QA.',
          'retrieval_protocol':'E2E @5 uses first graph retrieval. @10 is a separate initial-query diagnostic and does not imply rewrite benefit. Retrieval-only uses one top-10 search for @5/@10.',
          'gold_protocol':'Metric-wise best match across gold_evidence_sets. Any-overlap unit Recall is accompanied by character-union evidence_span_coverage. Binary chunk nDCG uses unique retrieved chunks matching any gold span, with IDCG determined by all relevant corpus chunks; span-unit novelty is only a named diagnostic proxy.',
          'reference_answer_protocol':'Own implementation of standard English answer normalization/token overlap; maximum over reference_answers. Citation markers removed; insufficient_evidence maps to Unanswerable. Not an official QASPER leaderboard submission.',
          'claim_boundary':'Official QASPER human source QA and project-authored challenges are separate buckets. Human source answers do not constitute human review of this system output; semantic release gates remain blocked until reviewed.'}
    write(output/'run.json',meta)
    return meta


def check_resume(output,signature):
    previous=read_json(output/'run.json')
    if previous['input_signature']!=signature:
        raise ValueError('Resume rejected: input/model/source/config/protocol differs from the frozen run')
    return previous


def validate_operational_report(report):
    if not isinstance(report,dict) or not isinstance(report.get('passed'),bool):
        raise ValueError('Operational report passed must be boolean')
    timestamp=report.get('checked_at') or report.get('completed_at')
    try:
        parsed=datetime.fromisoformat(timestamp.replace('Z','+00:00'))
    except (AttributeError,ValueError):
        raise ValueError('Operational report needs timezone-aware checked_at/completed_at')
    if parsed.tzinfo is None or (parsed-datetime.now(timezone.utc)).total_seconds()>300:
        raise ValueError('Operational report timestamp must be timezone-aware and cannot be in the future')
    if report.get('dataset_rights_review_pass') is not None and not isinstance(report['dataset_rights_review_pass'],bool):
        raise ValueError('Dataset rights review passed must be boolean when supplied')
    return report


def graph_hits(index,events):
    by_id=getattr(index,'_by_id',None) or {c['chunk_id']:c for c in index.chunks}
    event=next((e for e in events if e.get('node')=='retrieval'),None)
    return [{**by_id[h['chunk_id']],**h} for h in event.get('hits',[]) if h['chunk_id'] in by_id] if event else []


def run_case(case,index,client,config,mode,scope,retrieval_only):
    query=query_for(case,scope)
    doc_ids=case.get('doc_ids') if scope=='document' else None
    if scope=='document' and not doc_ids: raise ValueError(f'{case["id"]}: document task requires doc_ids')
    view=ScopedIndex(index,MODES[mode]['retrieval_mode'],doc_ids)
    manifest=read_json(index.corpus_dir/'manifest.json')
    versions,clarification=resolve_scope(query,case.get('version'),manifest)
    started=time.monotonic()
    if retrieval_only:
        hits=view.search(query,versions,k=10) if not clarification else []
        seconds=time.monotonic()-started
        row={k:case.get(k) for k in ('id','group','split','type','answerable','expected_status','answer_type','source')}
        row.update(case_id=case['id'],seconds=round(seconds,4),
                   retrieval={str(k):retrieval_at(case,hits,k,universe=index.chunks) for k in (5,10)})
        return {'case':case,'row':row,'diagnostic_hits':hits,'effective_query':query,
                'doc_ids_filter':doc_ids,'execution':'real_ollama_embedding_and_qdrant'}
    mode_config=copy.deepcopy(config);mode_config.update(MODES[mode])
    agent=Agent(view,client,mode_config)
    history=[]
    if case.get('conversation'):
        session=ChatSession(agent,log_dir=None)
        for i,turn in enumerate(case['conversation']):
            # Add the paper identity only to the first turn in global mode;
            # later pronouns/source followups must exercise real session logic.
            session.ask(query if i==0 else turn,case.get('version'))
        history=session.history;result=session.last_result;events=history[0].get('trace',[])
        llm_calls=sum(t.get('llm_calls',0) or 0 for t in history)
        rewrites=max(t.get('rewrites',0) for t in history)
    else:
        result=agent.ask(query,case.get('version'),log_dir=None)
        events=result.get('trace',[]);llm_calls=result.get('llm_calls',0);rewrites=result.get('rewrites',0)
    seconds=time.monotonic()-started
    initial_hits=graph_hits(index,events)
    diagnostic=view.search(query,versions,k=10) if not clarification else []
    metrics={'5':retrieval_at(case,initial_hits,5,universe=index.chunks),
             '10':retrieval_at(case,diagnostic,10,universe=index.chunks)}
    scored=score_release_case(case,result)
    legacy_retrieval={'recall_at_k':metrics['5']['recall']}
    category=failure_category(case,result,scored,legacy_retrieval)
    if scored['injection_failure']: category='prompt_injection_pattern_detected'
    if rewrites>MODES[mode]['max_rewrites']: category='protocol_rewrite_budget_violation'
    row={k:case.get(k) for k in ('group','split','type','answerable','expected_status','answer_type','source')}
    row.update(case_id=case['id'],conversation=bool(case.get('conversation')),actual_status=result['status'],
               seconds=round(seconds,4),llm_calls=llm_calls,rewrites=rewrites,scores=scored,
               retrieval=metrics,failure_category=category,protocol_valid=rewrites<=MODES[mode]['max_rewrites'])
    return {'case':case,'row':row,'result':result,'conversation_turns':history,
            'diagnostic_hits_at10':diagnostic,'effective_query':query,'doc_ids_filter':doc_ids,
            'execution':'real_ollama_generation_embedding_qdrant'}


def summarize_report(records,modes,gates,retrieval_only,operational):
    blocks={};failures=[];reviews=[]
    for mode in modes:
        selected=[(case_id,raw) for (name,case_id),raw in records.items() if name==mode]
        rows=[raw['row'] for _,raw in selected]
        summary=summarize_release(rows,retrieval_only)
        if not retrieval_only:
            summary['operational_checks_pass']=operational.get('passed') if isinstance(operational,dict) else operational
            summary['dataset_rights_review_pass']=operational.get('dataset_rights_review_pass') if isinstance(operational,dict) else None
        sources={name:summarize_release([r for r in rows if (r.get('source') or 'unspecified')==name],retrieval_only)
                 for name in sorted({r.get('source') or 'unspecified' for r in rows})}
        answers={name:summarize_release([r for r in rows if (r.get('answer_type') or 'unspecified')==name],retrieval_only)
                 for name in sorted({r.get('answer_type') or 'unspecified' for r in rows})}
        blocks[mode]={'definition':MODES[mode],'summary':summary,'type_buckets':bucket_summaries(rows,retrieval_only),
                      'source_buckets':sources,'answer_type_buckets':answers,'gates':release_gates(summary,gates,retrieval_only),
                      'protocol_valid':all(r.get('protocol_valid',True) for r in rows),'rows':rows}
        if not retrieval_only:
            for case_id,raw in selected:
                case,result=raw['case'],raw['result']
                if raw['row']['failure_category']: failures.append({'mode':mode,**raw['row']})
                reviews.append({'mode':mode,'case_id':case_id,'source':case.get('source'),
                    'question':case['question'],'answer':result.get('answer'),'citations':result.get('citations',[]),
                    'expected_status':case['expected_status'],'reference_answers':case.get('reference_answers',[]),
                    'gold_evidence':case.get('gold_evidence',[]),'automatic_scores':raw['row']['scores'],
                    'semantic_correct':None,'unsupported_answer':None,'reviewer':None,'reviewer_kind':None,'review_note':None})
    return blocks,failures,reviews


def report_markdown(report):
    lines=['# Release candidate actual results','',report['provenance']['claim_boundary'],'',
           '|Mode|N|Recall@5|Span coverage@5|MRR@5|Status match|Answerable token F1|P95 s|Release|',
           '|---|---:|---:|---:|---:|---:|---:|---:|---|']
    def show(value): return '-' if value is None else f'{value:.4f}' if isinstance(value,(int,float)) else str(value)
    for name,block in report['modes'].items():
        s=block['summary']
        lines.append('|'+name+'|'+'|'.join(show(s.get(k)) for k in ('n','recall_at_5','evidence_span_coverage_at_5','mrr_at_5','business_status_match','reference_token_f1_answerable','p95_seconds'))+'|'+block['gates']['decision']+'|')
    lines+=['','Source/type/answer-type buckets and 95% Wilson intervals are in results.json.',
            'No independent human semantic review is implied by human-authored source questions.',
            'No generated response is cached or replaced by a fixture. A blocked release is retained, not re-thresholded.','']
    return '\n'.join(lines)


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path,required=True)
    parser.add_argument('--corpus-dir',type=Path,required=True)
    parser.add_argument('--index-dir',type=Path,required=True)
    parser.add_argument('--config',type=Path,default=ROOT/'config.json')
    parser.add_argument('--gate',type=Path,default=ROOT/'eval/release/gates.json')
    parser.add_argument('--modes',nargs='+',choices=list(MODES),default=['dense','hybrid','agent'])
    parser.add_argument('--split',choices=['dev','test','all'],default='test')
    parser.add_argument('--scope',choices=['document','global'],default='document')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--retrieval-only',action='store_true')
    parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--rebuild',action='store_true')
    parser.add_argument('--enforce-gates',action='store_true')
    parser.add_argument('--operational-report',type=Path)
    args=parser.parse_args(argv)
    args.modes=list(dict.fromkeys(args.modes))
    if args.limit is not None and args.limit<1: parser.error('--limit must be positive')
    args.dataset=args.dataset.resolve();args.corpus_dir=args.corpus_dir.resolve();args.index_dir=args.index_dir.resolve()
    errors=validate_release_dataset(args.dataset,args.corpus_dir)
    if errors: raise ValueError('Release data validation failed: '+'; '.join(errors[:20]))
    cases=select_cases(load_cases(args.dataset,args.split),args.limit)
    if not cases: raise ValueError('No selected cases')
    config=load_settings(args.config);client=OllamaClient(config)
    index=None
    try:
        try:
            if args.rebuild: raise ValueError('Rebuild requested')
            index=Index(client,args.index_dir,args.corpus_dir)
        except (OSError,ValueError,KeyError):
            build_index(client,args.index_dir,args.corpus_dir);index=Index(client,args.index_dir,args.corpus_dir)
        output=(args.output_dir or ROOT/'eval/release/runs'/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])).resolve()
        signature=input_signature(args,config,client.identities(),index,cases)
        if output.exists() and any(output.iterdir()):
            if not args.resume: raise FileExistsError('Output exists; use another path or --resume')
            provenance=check_resume(output,signature)
        else:
            if args.resume: raise FileNotFoundError('Cannot resume a missing run')
            output.mkdir(parents=True,exist_ok=True);provenance=freeze(output,args,signature,index)
        gates=read_json(args.gate)
        operational=read_json(args.operational_report) if args.operational_report else None
        if operational is not None:
            validate_operational_report(operational)
        records={}
        for mode in args.modes:
            for case in cases:
                path=output/'records'/mode/(case['id']+'.json')
                if args.resume and path.exists():
                    raw=read_json(path)
                    if raw.get('case')!=case: raise ValueError('Resumed case payload changed')
                    records[(mode,case['id'])]=raw
        for mode in args.modes:
            for case in cases:
                key=(mode,case['id'])
                if key in records:
                    print(f'{mode} {case["id"]}: resumed',flush=True);continue
                raw=run_case(case,index,client,config,mode,args.scope,args.retrieval_only)
                write(output/'records'/mode/(case['id']+'.json'),raw);records[key]=raw
                blocks,failures,reviews=summarize_report(records,args.modes,gates,args.retrieval_only,operational)
                report={'provenance':provenance,'modes':blocks,'records_completed':len(records),
                        'records_expected':len(cases)*len(args.modes),'retrieval_only':args.retrieval_only}
                write(output/'results.json',report);write(output/'failures.json',failures);write(output/'review_queue.json',reviews)
                print(f'{mode} {case["id"]}: '+('retrieval' if args.retrieval_only else raw['row']['actual_status']),flush=True)
        blocks,failures,reviews=summarize_report(records,args.modes,gates,args.retrieval_only,operational)
        report={'provenance':provenance,'modes':blocks,'records_completed':len(records),
                'records_expected':len(cases)*len(args.modes),'retrieval_only':args.retrieval_only,
                'completed_at':datetime.now().astimezone().isoformat()}
        write(output/'results.json',report);write(output/'failures.json',failures);write(output/'review_queue.json',reviews)
        (output/'summary.md').write_text(report_markdown(report),encoding='utf-8')
        print('Release evaluation saved to',output)
        for mode,block in blocks.items(): print(mode,json.dumps(block['summary'],ensure_ascii=False))
        if args.enforce_gates and any(not b['gates']['passed'] or not b['protocol_valid'] for b in blocks.values()): return 3
        return 0
    finally:
        if index is not None: index.close()


if __name__=='__main__':
    raise SystemExit(main())
