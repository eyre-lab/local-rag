"""Exercise the current public English PDF examples against HTTP/Qdrant/Ollama.

Start `python -m app.cli serve --port 8001 --input examples/pdf
--library-dir library/examples --index-dir data/examples` before this script.
No fixed generation responses are used. Semantic checks below are small demo
assertions, not a substitute for independent answer-quality evaluation.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time

import httpx


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='http://127.0.0.1:8001')
    parser.add_argument('--output', type=Path, default=Path('runs/v2-http-verification.json'))
    args = parser.parse_args()
    report = {'mode':'real_http_qdrant_ollama', 'started_at':datetime.now().astimezone().isoformat(),
              'fixture_revision':'public-english-base14-v1', 'base':args.base, 'checks':[], 'responses':[]}
    def save():
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    def check(name, value):
        report['checks'].append({'name':name,'passed':bool(value)})
        print(name, bool(value), flush=True)
        save()
    with httpx.Client(base_url=args.base, timeout=310, trust_env=False) as client:
        def call(method, path, body=None, expected=200):
            started=time.monotonic()
            response=client.request(method,path,json=body)
            try: data=response.json()
            except ValueError: data={'body':response.text[:200]}
            report['responses'].append({'method':method,'path':path,'status_code':response.status_code,
                       'seconds':round(time.monotonic()-started,3),'data':data})
            check(method+' '+path+' status',response.status_code==expected)
            check(method+' '+path+' request-id',bool(response.headers.get('x-request-id')))
            return data
        call('GET','/health/liveness')
        schema=call('GET','/openapi.json')
        check('typed search and session schema', '/search' in schema['paths'] and '/sessions/{session_id}/messages' in schema['paths'])
        # Readiness is checked after ingest; its pre-ingest value depends on
        # whether this service has already been used.
        ingested=call('POST','/ingest',{})
        check('two public PDFs',len(ingested.get('documents',[]))==2)
        check('no OCR/failed fixture imports',ingested.get('import_report',{}).get('failed_count')==0)
        ready=call('GET','/health/readiness')
        check('models and database ready',ready.get('status')=='ready')
        docs=call('GET','/documents')
        v2=next(d['doc_id'] for d in docs['documents'] if 'v2' in Path(d.get('original_path','')).name)
        for mode in ('dense','hybrid'):
            search=call('POST','/search',{'query':'worker.timeout_seconds Timeout settings','k':5,'mode':mode,'doc_ids':[v2]})
            check(mode+' document filter',bool(search['hits']) and all(h['doc_id']==v2 for h in search['hits']))
            check(mode+' PDF position payload',all(h.get('page_number') and h.get('section') for h in search['hits']))
        session=call('POST','/sessions',{},expected=201)['session_id']
        def ask(question):
            return call('POST',f'/sessions/{session}/messages',{'question':question})
        answer=ask('What is the default worker.timeout_seconds in AsterQueue v2?')
        check('real factual answer 20',answer.get('status')=='answered' and '20' in answer.get('answer',''))
        citations=answer.get('citations',[])
        check('correct v2 PDF page 4',bool(citations) and all(c.get('doc_id')==v2 and c.get('page_number')==4 for c in citations))
        for question in ('在哪一页？','对应哪个章节？'):
            follow=ask(question)
            check(question+' source followup',follow.get('response_mode')=='citation_followup' and follow.get('llm_calls')==0)
            check(question+' preserves verified positions',follow.get('citations')==citations)
        topic=ask('Does AsterQueue v2 document idempotency and redelivery?')
        check('topic lookup',topic.get('status')=='answered' and any('idempotency' in c.get('section','').lower() for c in topic.get('citations',[])))
        negative=ask('AsterQueue v2 支持哪些云厂商的托管服务？')
        check('missing evidence stops',negative.get('status')=='insufficient_evidence' and negative.get('rewrites',0)<=1 and not negative.get('citations'))
        call('GET',f'/sessions/{session}')
        call('POST',f'/sessions/{session}/clear',{})
        check('clear history',call('GET',f'/sessions/{session}')['history']==[])
        call('POST','/search',{'query':'test','k':0},expected=422)
        call('GET','/sessions/does-not-exist',expected=404)
        collections=call('GET','/collections')
        check('Qdrant collections loaded',collections.get('backend')=='qdrant' and bool(collections.get('collections')))
        metrics=call('GET','/metrics')
        check('metrics tracked real requests',metrics.get('completed_requests',0)>10 and metrics.get('llm_calls_observed',0)>0)
    report['completed_at']=datetime.now().astimezone().isoformat()
    report['passed']=all(c['passed'] for c in report['checks'])
    save()
    print(json.dumps({'passed':report['passed'],'checks':len(report['checks']),'record':str(args.output)},ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
