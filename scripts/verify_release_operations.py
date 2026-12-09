"""Actual local release operations checks on an isolated two-paper workspace.

This runs real Qdrant and Ollama through FastAPI's ASGI TestClient, not a TCP
load test. It does not stop any existing service or write to the main corpus.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.corpus_runtime import CorpusRuntime
from app.index import ROOT
from app.ollama_client import OllamaClient
from app.retrieve import Index
from app.settings import load_settings
from app.webapi import create_app


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def choose_cases(dataset):
    cases=dataset['cases'] if isinstance(dataset,dict) else dataset
    chosen=[];seen=set()
    for case in cases:
        ids=case.get('doc_ids') or []
        if case.get('split')=='dev' and case.get('answerable') and len(ids)==1 and ids[0] not in seen:
            chosen.append(case);seen.add(ids[0])
        if len(chosen)==2:return chosen
    raise ValueError('Operations checks require two distinct answerable development papers')


def prepare_workspace(corpus_dir, dataset, config, workspace):
    """Copy exactly two declared article files; never copy labels into corpus."""
    corpus_dir=Path(corpus_dir).resolve();workspace=Path(workspace).resolve()
    workspace.mkdir(mode=0o777,parents=True,exist_ok=False)
    corpus=workspace/'corpus';corpus.mkdir();(corpus/'papers').mkdir()
    manifest=read_json(corpus_dir/'manifest.json');by_id={d['doc_id']:d for d in manifest['documents']}
    cases=choose_cases(dataset);documents=[]
    for case in cases:
        doc=copy.deepcopy(by_id[case['doc_ids'][0]])
        source=(corpus_dir/doc['path']).resolve()
        if not source.is_relative_to(corpus_dir): raise ValueError('Source escapes configured corpus')
        if doc.get('source_type')=='pdf': raise ValueError('Operations fixture expects prepared Markdown, not PDF copying')
        relative=Path('papers')/(doc['doc_id']+'.md')
        shutil.copyfile(source,corpus/relative);doc['path']=relative.as_posix();documents.append(doc)
    selected={k:v for k,v in manifest.items() if k not in ('documents','import_report_path','import_snapshot')}
    selected['documents']=documents
    (corpus/'manifest.json').write_text(json.dumps(selected,ensure_ascii=False,indent=2),encoding='utf-8')
    settings=copy.deepcopy(config)
    settings['qdrant_path']=str(workspace/'qdrant')
    settings['qdrant_url']=None
    settings['vector_backend']='qdrant'
    cache=Path(settings['embedding_cache_path'])
    settings['embedding_cache_path']=str(cache if cache.is_absolute() else ROOT/cache)
    (workspace/'config.json').write_text(json.dumps(settings,indent=2),encoding='utf-8')
    return corpus,cases,settings


def cold_read(workspace,corpus):
    """A new Python OS process, after the parent released embedded Qdrant."""
    program="""import json,sys
from pathlib import Path
from app.ollama_client import OllamaClient
from app.retrieve import Index
config=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
index=Index(OllamaClient(config),Path(sys.argv[2]),Path(sys.argv[3]))
print(json.dumps({'snapshot':index.snapshot,'chunks':len(index.chunks),'backend':index.backend}))
index.close()
"""
    result=subprocess.run([sys.executable,'-c',program,str(workspace/'config.json'),str(workspace/'index'),str(corpus)],
        cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=90)
    if result.returncode:raise RuntimeError('Cold restart failed: '+result.stderr[-1500:])
    return json.loads(result.stdout.strip().splitlines()[-1])


def run(args):
    output=args.output.resolve()
    if output.exists():raise FileExistsError('Choose a new output; existing operations report is immutable')
    started=datetime.now().astimezone().isoformat()
    report={'profile':'Local single-user offline release candidate operations',
        'validity_scope':'local_single_user','started_at':started,'checked_at':started,
        'dataset_rights_review_pass':None,'observed_checks':[],'responses':[],
        'limitations':['ASGI TestClient with real Qdrant/Ollama; not TCP network load or internet deployment.',
          'Two development papers only; full-corpus quality/latency is evaluated separately.',
          'No claim of authentication, multi-tenant isolation, distributed recovery, or high-concurrency capacity.',
          'Source dataset metadata permits research use; commercial rights of every source paper are not certified.',
          'Operational pass does not replace human review of answer relevance, completeness or factual support.'],
        'missing':['independent human answer review','commercial source-paper rights adjudication',
                   'internet-facing security and multi-user capacity testing']}
    def save():
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    def check(name,value,details=None):
        entry={'name':name,'passed':bool(value)}
        if details is not None:entry['details']=details
        report['observed_checks'].append(entry);save()
        print(name,bool(value),flush=True)
    runtime=None
    try:
        workspace=(ROOT/'data/qasper'/('operations-'+uuid.uuid4().hex)).resolve()
        if not workspace.is_relative_to((ROOT/'data/qasper').resolve()):raise ValueError('Operations workspace escaped root')
        config=load_settings(args.config)
        corpus,cases,settings=prepare_workspace(args.corpus_dir,read_json(args.dataset),config,workspace)
        report.update(workspace=str(workspace),papers=[c['doc_ids'][0] for c in cases],
            dataset_sha256=hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
            source_manifest_sha256=hashlib.sha256((args.corpus_dir/'manifest.json').read_bytes()).hexdigest(),
            config=settings)
        model=OllamaClient(settings);report['model_identities']=model.identities()
        runtime=CorpusRuntime(model,corpus,workspace/'index')
        index,built=runtime.prepare();snapshot=index.snapshot
        check('real embedded Qdrant persisted',index.backend=='qdrant' and len(index.chunks)>0,
              {'snapshot':snapshot,'chunks':len(index.chunks),'rebuilt':built})
        runtime.close()
        cold=cold_read(workspace,corpus)
        check('separate OS process restarted persistent index',cold['snapshot']==snapshot and cold['backend']=='qdrant',cold)
        metadata=workspace/'index/meta.json';original=metadata.read_bytes()
        damaged=json.loads(original);damaged['snapshot']='0'*64
        metadata.write_text(json.dumps(damaged),encoding='utf-8')
        rejected=False
        try:
            bad=Index(model,workspace/'index',corpus)
            bad.close()
        except ValueError as exc:
            rejected=True;report['tamper_rejection']=str(exc)
        finally:metadata.write_bytes(original)
        check('damaged audit snapshot rejected on cold load',rejected)

        with TestClient(create_app(runtime,session_dir=workspace/'sessions')) as client:
            def call(method,path,body=None):
                began=time.monotonic();response=client.request(method,path,json=body)
                data=response.json()
                report['responses'].append({'method':method,'path':path,'status_code':response.status_code,
                    'seconds':round(time.monotonic()-began,6),'request_id':response.headers.get('x-request-id'),'data':data})
                save();return response,data
            response,_=call('GET','/health/readiness')
            check('readiness distinguishes unprepared index',response.status_code==503)
            response,session=call('POST','/sessions',{})
            check('real session created',response.status_code==201)
            sid=session['session_id'];first=cases[0]['doc_ids'][0]
            response,ready=call('GET','/health/readiness')
            check('models and persistent library ready',response.status_code==200 and ready['status']=='ready')
            for mode in ('dense','hybrid'):
                response,found=call('POST','/search',{'query':cases[0]['question'],'doc_ids':[first],'mode':mode,'k':5})
                check(mode+' doc filter enforced',response.status_code==200 and bool(found.get('hits')) and
                      all(h['doc_id']==first for h in found['hits']))
            response,_=call('POST',f'/sessions/{sid}/messages',{'question':'test','doc_ids':['unknown-operations-doc']})
            check('unknown document rejected with 422',response.status_code==422)
            response,_=call('GET','/sessions/unknown-operations-session')
            check('unknown session returns 404',response.status_code==404)

            health=[];metrics=[]
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(client.post,f'/sessions/{sid}/messages',
                    json={'question':cases[0]['question'],'doc_ids':[first]})
                deadline=time.monotonic()+180
                while not future.done() and time.monotonic()<deadline:
                    for path,samples in (('/health/liveness',health),('/metrics',metrics)):
                        began=time.monotonic();probe=client.get(path)
                        samples.append({'seconds':time.monotonic()-began,'status_code':probe.status_code,
                                        'model_request_in_flight':not future.done()})
                    time.sleep(.05)
                response=future.result(timeout=180);data=response.json()
            report['concurrent_request']={'question':cases[0]['question'],'status_code':response.status_code,'data':data}
            report['concurrent_probes']={'liveness':health,'metrics':metrics}
            check('real model question returns business response',response.status_code==200 and data.get('status') in
                  ('answered','insufficient_evidence','need_clarification'),{'status':data.get('status')})
            for name,samples in (('liveness',health),('metrics',metrics)):
                live=[s for s in samples if s['model_request_in_flight']]
                check(name+' responds during model work',bool(live) and all(s['status_code']==200 and s['seconds']<1 for s in live),
                      {'in_flight_samples':len(live),'max_seconds':max((s['seconds'] for s in live),default=None)})
            check('model result stays in selected document',data.get('doc_ids')==[first] and
                  all(c['doc_id']==first for c in data.get('citations',[])))
            response,_=call('POST',f'/sessions/{sid}/clear',{})
            _,history=call('GET',f'/sessions/{sid}')
            check('session clear removes active history',response.status_code==200 and history['history']==[])

            # Only alter our copied article. The real source folder stays intact.
            doc=next(d for d in read_json(corpus/'manifest.json')['documents'] if d['doc_id']==first)
            source=corpus/doc['path']
            source.write_text(source.read_text(encoding='utf-8')+'\n\n## Operations refresh marker\n\nA local operations-only revision.\n',encoding='utf-8')
            response,follow=call('POST',f'/sessions/{sid}/messages',{'question':'来源呢？'})
            check('source change refreshes snapshot',response.status_code==200 and follow.get('corpus_refreshed') is True and runtime.index.snapshot!=snapshot,
                  {'before':snapshot,'after':runtime.index.snapshot})
            check('source update cannot reuse old citations',follow.get('status')=='need_clarification' and not follow.get('citations'))

            previous_name=model.chat_model;previous_config_name=model.config['chat_model']
            missing='local-rag-operations-definitely-missing-'+uuid.uuid4().hex
            try:
                model.chat_model=missing;model.config['chat_model']=missing
                response,failure=call('POST',f'/sessions/{sid}/messages',{'question':cases[0]['question'],'doc_ids':[first]})
                check('missing real model is 503 unavailable, not no evidence',response.status_code==503 and failure.get('status')=='unavailable')
                response,bad_ready=call('GET','/health/readiness')
                check('readiness detects missing model',response.status_code==503 and bad_ready.get('models_available') is False)
                response,_=call('GET','/health/liveness')
                check('liveness remains 200 during model fault',response.status_code==200)
            finally:
                model.chat_model=previous_name;model.config['chat_model']=previous_config_name
            response,_=call('GET','/health/readiness')
            check('model configuration restored',response.status_code==200)
            check('requests carry correlation IDs',all(x['request_id'] for x in report['responses']))
    except Exception as exc:
        check('operations execution completed',False,{'exception':type(exc).__name__,'error':str(exc)})
    finally:
        if runtime is not None:runtime.close()
        report['completed_at']=datetime.now().astimezone().isoformat()
        report['passed']=bool(report['observed_checks']) and all(c['passed'] for c in report['observed_checks'])
        save()
    return report


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus-dir',type=Path,default=ROOT/'datasets/qasper/corpus')
    parser.add_argument('--config',type=Path,default=ROOT/'config.qasper.json')
    parser.add_argument('--dataset',type=Path,default=ROOT/'eval/release/dataset.json')
    parser.add_argument('--output',type=Path,default=ROOT/'eval/release/operations.json')
    report=run(parser.parse_args(argv))
    print(json.dumps({'passed':report['passed'],'checks':len(report['observed_checks'])},ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
