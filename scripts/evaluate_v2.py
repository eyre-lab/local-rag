"""Reproducible real retrieval/workflow comparison; writes only new v2 runs."""
from __future__ import annotations
import argparse
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.conversation import ChatSession
from app.graph import Agent, resolve_scope
from app.index import ROOT, build_index
from app.ollama_client import OllamaClient
from app.retrieve import Index
from evaluation.dataset import load_dataset, select_cases, validate_dataset
from evaluation.metrics import evaluate_gates, failure_category, retrieval_metrics, score_answer, summarize

MODES={
    'dense':{'retrieval_mode':'dense','max_rewrites':0,
             'label':'B0: dense + grade/select/verify, one pass'},
    'hybrid':{'retrieval_mode':'hybrid','max_rewrites':0,
              'label':'B1: hybrid + grade/select/verify, one pass'},
    'agent':{'retrieval_mode':'hybrid','max_rewrites':1,
             'label':'B2: hybrid + grade/select/verify, at most one rewrite'},
}


def sha(data): return hashlib.sha256(data).hexdigest()


def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')


class MemoEmbeddingClient(OllamaClient):
    """Run-local cache of actual query embeddings, shared fairly across modes."""
    def __init__(self,config):
        super().__init__(config)
        self.cache={};self.embedding_requests=0;self.embedding_cache_hits=0

    def embed(self,texts):
        key=(self.embedding_model,tuple(texts))
        if key in self.cache:
            self.embedding_cache_hits+=1
            return self.cache[key]
        vectors=super().embed(texts)
        self.embedding_requests+=1
        self.cache[key]=vectors
        return vectors


class RetrievalView:
    """Pins one backend mode; model prompts do not depend on the mode label."""
    def __init__(self,index,mode): self.index,self.mode=index,mode
    def __getattr__(self,name): return getattr(self.index,name)
    def search(self,query,versions,k=5,**kwargs):
        kwargs.pop('mode',None)
        return self.index.search(query,versions,k=k,mode=self.mode,**kwargs)


def freeze_inputs(output,args,config,identities,index,cases):
    source={}
    for folder in ('app','evaluation','scripts'):
        for p in (ROOT/folder).rglob('*.py'):
            if '__pycache__' not in p.parts:
                relative=p.relative_to(ROOT)
                data=p.read_bytes();source[relative.as_posix()]=sha(data)
                target=output/'source'/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    for name in ('config.json','requirements.txt','requirements.lock.txt'):
        if (ROOT/name).exists():
            data=(ROOT/name).read_bytes();source[name]=sha(data)
            (output/'source'/name).write_bytes(data)
    try:
        git=subprocess.run(['git','rev-parse','HEAD'],cwd=ROOT,capture_output=True,text=True,timeout=5)
        git_head=git.stdout.strip() if git.returncode==0 else None
    except (OSError,subprocess.TimeoutExpired): git_head=None
    corpus_manifest=json.loads((args.corpus_dir/'manifest.json').read_text(encoding='utf-8'))
    for document in corpus_manifest['documents']:
        source_path=(args.corpus_dir/document['path']).resolve()
        if not source_path.is_relative_to(args.corpus_dir.resolve()): raise ValueError('Corpus file escapes configured corpus')
        target=output/'corpus'/document['path']
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(source_path.read_bytes())
    (output/'corpus/manifest.json').write_bytes((args.corpus_dir/'manifest.json').read_bytes())
    (output/'dataset.snapshot.json').write_bytes(args.dataset.read_bytes())
    (output/'gates.snapshot.json').write_bytes(args.gate.read_bytes())
    metadata={'run_id':output.name,'started_at':datetime.now().astimezone().isoformat(),
        'dataset_sha256':sha(args.dataset.read_bytes()),'gates_sha256':sha(args.gate.read_bytes()),
        'split':args.split,'limit':args.limit,'selected_case_ids':[c['id'] for c in cases],
        'selection':'deterministic topic-group round robin when --limit is set',
        'retrieval_only':args.retrieval_only,'modes':{name:MODES[name] for name in args.modes},
        'config':config,'model_identities':identities,'index_snapshot':index.snapshot,
        'index_meta':index.meta,'git_head':git_head,'source_hashes':source,
        'python':sys.version,'platform':platform.platform(),
        'claim_boundary':'Public self-authored source-grounded cases. Test topic split is frozen but not an independent blind benchmark. Automatic rubric coverage is not semantic accuracy.',
        'comparison_protocol':'All modes retain grading, evidence budget, extractive selection and citation/support checks. Dense/hybrid disable rewrite; agent permits one. These are controlled workflow ablations, not an uncontrolled plain-RAG comparison.',
        'embedding_cache':'Actual Ollama embeddings cached in-memory per run and shared across modes; generation outputs are never fixed or cached.'}
    write(output/'run.json',metadata)
    return metadata


def restore_hits(index,events,k):
    by_id={c['chunk_id']:c for c in index.chunks}
    first=next((e['hits'] for e in events if e.get('node')=='retrieval'),[])
    # Each version receives k results; metrics aggregate its separate gold units.
    return [{**by_id[h['chunk_id']],**h} for h in first if h['chunk_id'] in by_id]


def markdown_report(report):
    lines=['# Actual v2 evaluation','',report['provenance']['claim_boundary'],'',
      'All metrics below come from recorded execution. No independent human semantic accuracy is reported.','',
      '| Mode | N | Recall@k | MRR | nDCG@k | Status | Fact rubric | Citation validity | P95 s | Gates |',
      '|---|---:|---:|---:|---:|---:|---:|---:|---:|---|']
    def display(value): return '-' if value is None else f'{value:.3f}' if isinstance(value,(int,float)) else str(value)
    for mode,block in report['modes'].items():
        s=block['summary'];g=block['gates']
        lines.append('| '+mode+' | '+' | '.join(display(s.get(key)) for key in
           ('n','recall_at_k','mrr','ndcg_at_k','status_accuracy','rubric_fact_coverage','citation_validity','p95_seconds'))+
           ' | '+('PASS' if g['passed'] and block['protocol_valid'] else 'FAIL')+' |')
    lines.extend(['','Controlled protocol: dense/hybrid keep grade/select/verify and disable rewrite. Agent uses the same evidence/citation contract with at most one rewrite.',
        '', 'For retrieval-only runs agent is initial hybrid retrieval; no benefit of rewrite can be inferred.',
        '', 'Review failures.json and review_queue.json before making claims about factual correctness.'])
    return '\n'.join(lines)+'\n'


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path,default=ROOT/'eval/v2/dataset.json')
    parser.add_argument('--split',choices=['dev','test','all'],default='test')
    parser.add_argument('--modes',nargs='+',choices=list(MODES),default=['dense','hybrid','agent'])
    parser.add_argument('--limit',type=int)
    parser.add_argument('--retrieval-only',action='store_true')
    parser.add_argument('--corpus-dir',type=Path,default=ROOT/'corpus')
    parser.add_argument('--index-dir',type=Path,default=ROOT/'data/evaluation-v2')
    parser.add_argument('--output-dir',type=Path,default=None)
    parser.add_argument('--gate',type=Path,default=ROOT/'eval/v2/gates.json')
    parser.add_argument('--enforce-gates',action='store_true')
    parser.add_argument('--rebuild',action='store_true')
    args=parser.parse_args()
    args.modes=list(dict.fromkeys(args.modes))
    if args.limit is not None and args.limit<1: parser.error('--limit must be positive')
    args.corpus_dir=args.corpus_dir.resolve()
    errors=validate_dataset(args.dataset,args.corpus_dir)
    if errors: raise ValueError('Invalid evaluation data: '+'; '.join(errors))
    selected=select_cases(load_dataset(args.dataset,args.split),args.limit)
    if not selected: raise ValueError('No cases selected')
    output=args.output_dir or ROOT/'eval/v2/runs'/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    output=output.resolve()
    if output.exists() and any(output.iterdir()): raise FileExistsError('Output directory is not empty; use a new run directory')
    output.mkdir(parents=True,exist_ok=True)
    config=json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
    client=MemoEmbeddingClient(config)
    try:
        if args.rebuild: raise ValueError('Rebuild requested')
        index=Index(client,args.index_dir,args.corpus_dir)
    except (FileNotFoundError,ValueError,KeyError):
        build_index(client,args.index_dir,args.corpus_dir)
        index=Index(client,args.index_dir,args.corpus_dir)
    identities=client.identities()
    provenance=freeze_inputs(output,args,config,identities,index,selected)
    gates=json.loads(args.gate.read_text(encoding='utf-8'))
    report={'provenance':provenance,'modes':{}}
    failures=[];review_queue=[]
    manifest=json.loads((args.corpus_dir/'manifest.json').read_text(encoding='utf-8'))
    for mode_name in args.modes:
        definition=MODES[mode_name]
        mode_config=copy.deepcopy(config)
        mode_config.update({k:v for k,v in definition.items() if k!='label'})
        view=RetrievalView(index,definition['retrieval_mode'])
        agent=None if args.retrieval_only else Agent(view,client,mode_config)
        rows=[];protocol_valid=True
        for case in selected:
            started=time.monotonic()
            if args.retrieval_only:
                versions,message=resolve_scope(case['question'],case.get('version'),manifest)
                hits=view.search(case['question'],versions,k=config.get('top_k',5)) if not message else []
                metrics=retrieval_metrics(case,hits,k=config.get('top_k',5))
                row={'case_id':case['id'],'group':case['group'],'split':case['split'],'type':case['type'],
                     'retrieval':metrics,'seconds':round(time.monotonic()-started,3),'hits':hits}
                raw={'mode':'real_ollama_embedding_retrieval','case':case,'result':row}
            else:
                history=[]
                if case.get('conversation'):
                    session=ChatSession(agent,log_dir=None)
                    for turn in case['conversation']: session.ask(turn,case.get('version'))
                    result=session.last_result
                    history=session.history
                    events=history[0].get('trace',[])
                    llm_calls=sum(t.get('llm_calls',0) or 0 for t in history)
                    rewrites=max((t.get('rewrites',0) for t in history),default=0)
                else:
                    result=agent.ask(case['question'],case.get('version'),log_dir=None)
                    events=result.get('trace',[]);llm_calls=result.get('llm_calls',0);rewrites=result.get('rewrites',0)
                hits=restore_hits(index,events,config.get('top_k',5))
                versions=result.get('versions') or []
                metrics=retrieval_metrics(case,hits,k=config.get('top_k',5))
                scored=score_answer(case,result)
                category=failure_category(case,result,scored,metrics)
                if rewrites>definition['max_rewrites']:
                    protocol_valid=False;category='protocol_rewrite_budget_violation'
                row={'case_id':case['id'],'group':case['group'],'split':case['split'],'type':case['type'],
                     'expected_status':case['expected_status'],'answerable':case['answerable'],
                     'actual_status':result['status'],'retrieval':metrics,'scores':scored,
                     'seconds':round(time.monotonic()-started,3),'llm_calls':llm_calls,'rewrites':rewrites,
                     'failure_category':category,'record':f'records/{mode_name}/{case["id"]}.json'}
                raw={'case':case,'mode':mode_name,'result':result,'conversation_turns':history}
                if category: failures.append({'mode':mode_name,**row})
                review_queue.append({'mode':mode_name,'case_id':case['id'],'question':case['question'],
                    'expected_status':case['expected_status'],'gold_evidence':case['gold_evidence'],
                    'answer':result['answer'],'citations':result.get('citations',[]),
                    'automatic_scores':scored,'semantic_correct':None,'unsupported_answer':None,
                    'reviewer':None,'reviewer_kind':None,'review_note':None})
            write(output/'records'/mode_name/(case['id']+'.json'),raw)
            rows.append(row)
            summary=summarize(rows,args.retrieval_only)
            report['modes'][mode_name]={'definition':definition,'summary':summary,'rows':rows,
                'gates':evaluate_gates(summary,gates,args.retrieval_only),'protocol_valid':protocol_valid}
            report['embedding_requests']=client.embedding_requests
            report['embedding_cache_hits']=client.embedding_cache_hits
            write(output/'results.json',report)
            print(f'{mode_name} {case["id"]}: '+('retrieval' if args.retrieval_only else row['actual_status']),flush=True)
    report['completed_at']=datetime.now().astimezone().isoformat()
    write(output/'results.json',report);write(output/'failures.json',failures);write(output/'review_queue.json',review_queue)
    (output/'summary.md').write_text(markdown_report(report),encoding='utf-8')
    print('Evaluation saved to',output)
    for name,block in report['modes'].items(): print(name,json.dumps(block['summary'],ensure_ascii=False))
    if args.enforce_gates and any(not block['gates']['passed'] or not block['protocol_valid'] for block in report['modes'].values()):
        raise SystemExit(3)


if __name__=='__main__': main()
