"""Typed HTTP contract tests use a fixed runtime/agent, never model-quality scores."""
from contextlib import contextmanager
import json
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient
import pytest

import app.webapi as webapi
from app.ollama_client import ToolFailure


class FixedClient:
    config={'chat_model':'fixed-chat','embedding_model':'fixed-embed','vector_backend':'qdrant'}

    def __init__(self):
        self.identity_requests=0
        self.offline=False

    def request(self,endpoint,timeout=None):
        assert endpoint=='/api/tags' and timeout==3
        self.identity_requests+=1
        if self.offline:
            raise ToolFailure('fixed local-model service unavailable')
        return {'models':[{'name':'fixed-chat'},{'name':'fixed-embed'}]}


class FixedStore:
    def list_snapshots(self):
        return [{'collection':'rag_fixed','snapshot':'fixed-snapshot','points':1}]


class FixedIndex:
    snapshot='fixed-snapshot'
    store=FixedStore()

    def __init__(self):
        self.searches=[]

    def search(self,query,versions,k,mode,doc_ids):
        self.searches.append({'query':query,'versions':versions,'k':k,'mode':mode,'doc_ids':doc_ids})
        return [{'chunk_id':'fixed-chunk','doc_id':'fixed-doc','version':'local','section':'测试章节',
                 'page_number':2,'score':0.7,'text':'This is a fixed retrieval result, not real vector search.'}]


class FixedRuntime:
    def __init__(self,directory):
        self.library_dir=Path(directory)
        self.library_dir.mkdir()
        self.client=FixedClient()
        self.index=FixedIndex()
        self.report={'imported_count':1,'files':[],'mode':'fixed_contract_fixture'}
        self.calls=[]
        self.questions=[]
        self.changed=True
        self.fail=False
        self.closed=False
        self.block=False
        self.entered=threading.Event()
        self.release=threading.Event()
        (self.library_dir/'manifest.json').write_text(json.dumps({'default_version':'local',
            'documents':[{'doc_id':'fixed-doc','version':'local','source_type':'pdf'}],
            'import_report_path':'import_report.json'}),encoding='utf-8')
        (self.library_dir/'import_report.json').write_text(json.dumps(self.report),encoding='utf-8')

    def prepare(self,force_import=False):
        self.calls.append(force_import)
        if self.fail:
            raise ToolFailure('fixed preparation failure')
        changed=self.changed or force_import
        self.changed=False
        return self.index,changed

    def close(self):
        self.closed=True


class FixedAgent:
    def __init__(self,runtime):
        self.runtime=runtime
        self.manifest={'default_version':'local','documents':[{'version':'local'}]}

    def ask(self,question,version=None,log_dir=None):
        self.runtime.questions.append((question,version))
        if self.runtime.block:
            self.runtime.entered.set()
            assert self.runtime.release.wait(10)
        return {'status':'answered','answer':'固定协议测试文本','versions':['local'],'trace_id':'fixed-trace',
            'mode':'fixed_contract_fixture_not_real_model','rewrites':0,'llm_calls':3,'trace':[],
            'citations':[{'chunk_id':'fixed-chunk','doc_id':'fixed-doc','version':'local','section':'测试章节',
                'source_type':'pdf','original_path':'fixed.pdf','source_path':'fixed.md','start':0,'end':10,
                'quote':'固定原文，仅用于协议测试','page_number':2,'line':1}], 'custom_provenance':{'preserved':True}}


@contextmanager
def application(monkeypatch,tmp_path):
    runtime=FixedRuntime(tmp_path/'library')
    monkeypatch.setattr(webapi,'Agent',lambda index,client:FixedAgent(runtime))
    monkeypatch.setattr('app.conversation.validate_existing_citation',lambda c:c)
    app=webapi.create_app(runtime,session_dir=None)
    try:
        with TestClient(app) as client:
            yield runtime,client,app
    finally:
        runtime.release.set()


def new_session(client):
    response=client.post('/sessions',json={})
    assert response.status_code==201
    return response.json()['session_id']


def test_openapi_health_and_documents_without_embedding_or_prepare(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        assert client.get('/health/liveness').status_code==200
        assert client.get('/health').json()['runtime_ready'] is False
        assert client.get('/documents').json()['documents'][0]['doc_id']=='fixed-doc'
        ready=client.get('/health/readiness')
        assert ready.status_code==503 and ready.json()['models_available'] is True
        assert not ready.json()['index_loaded']
        assert runtime.calls==[] and runtime.questions==[]
        schema=client.get('/openapi.json').json()
        for route in ('/search','/ingest','/sessions/{session_id}/messages','/metrics','/collections'):
            assert route in schema['paths']
        assert client.get('/docs').status_code==200
        assert client.get('/').status_code==200


def test_chinese_home_and_ui_mode_do_not_prepare_index(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        home=client.get('/')
        assert home.status_code==200 and 'text/html' in home.headers['content-type']
        assert '<html lang="zh-CN">' in home.text
        config=client.get('/ui/config').json()
        assert config['library_kind']=='pdf'
        assert 'PDF' in config['source_hint']
        assert runtime.calls==[] and runtime.questions==[]
        monkeypatch.setattr(webapi,'CorpusRuntime',FixedRuntime)
        corpus=client.get('/ui/config').json()
        assert corpus['library_kind']=='corpus' and corpus['input_directory'] is None
        assert '不包含原始PDF物理页码' in corpus['source_hint']
        assert runtime.calls==[] and runtime.questions==[]


def test_readiness_reports_malformed_model_list_as_dependency_failure(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        monkeypatch.setattr(runtime.client,'request',lambda *args,**kwargs:{'models':None})
        response=client.get('/health/readiness')
        assert response.status_code==503
        assert response.json()['status']=='not_ready'
        assert response.json()['reason']=='Ollama /api/tags: invalid model list'
        assert runtime.calls==[] and runtime.questions==[]
        assert client.get('/health/liveness').status_code==200


def test_session_roundtrip_request_ids_and_source_followup_do_not_regenerate(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        sid=new_session(client)
        path=f'/sessions/{sid}'
        r=client.post(path+'/messages',json={'question':'重试次数是多少？'},headers={'X-Request-ID':'contract-test-1'})
        assert r.status_code==200 and r.headers['x-request-id']=='contract-test-1'
        assert r.json()['request_id']=='contract-test-1'
        assert r.json()['custom_provenance']['preserved'] is True
        assert r.json()['mode']=='fixed_contract_fixture_not_real_model'
        source=client.post(path+'/messages',json={'question':'在哪一页？'})
        assert source.status_code==200 and source.json()['llm_calls']==0
        assert source.json()['embedding_calls']==0
        assert source.json()['response_mode']=='citation_followup'
        assert len(runtime.questions)==1
        assert len(client.get(path).json()['history'])==2
        assert client.get('/health/readiness').status_code==200
        assert client.post(path+'/clear',json={}).json()['status']=='cleared'
        assert client.get(path).json()['history']==[]


def test_search_contract_version_document_filters_and_collection_inventory(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        r=client.post('/search',json={'query':'v2 timeout','mode':'dense','k':4,'doc_ids':['fixed-doc']})
        assert r.status_code==200
        assert r.json()['snapshot']=='fixed-snapshot'
        assert r.json()['hits'][0]['page_number']==2
        assert runtime.index.searches==[{'query':'v2 timeout','versions':['local'],'k':4,'mode':'dense','doc_ids':['fixed-doc']}]
        assert runtime.questions==[]
        collections=client.get('/collections').json()
        assert collections['backend']=='qdrant'
        assert collections['collections'][0]['collection']=='rag_fixed'
        assert client.post('/search',json={'query':'x','version':'v999'}).status_code==422


def test_ingest_and_external_snapshot_refresh_invalidate_all_session_context(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,app):
        one,two=new_session(client),new_session(client)
        for sid in (one,two):
            client.post(f'/sessions/{sid}/messages',json={'question':'原来的主题？'})
        runtime.changed=True
        r=client.post(f'/sessions/{one}/messages',json={'question':'来源呢？'})
        assert r.json()['corpus_refreshed'] is True
        assert r.json()['status']=='need_clarification'
        assert client.get(f'/sessions/{two}').json()['history']==[]
        assert client.post('/ingest',json={}).status_code==200
        assert runtime.calls[-1] is True
        assert all(not session.history for session in app.state.rag.sessions.values())
        assert client.post('/import',json={}).status_code==200


@pytest.mark.parametrize('route,body',[
    ('/ingest',{'path':'C:/another.pdf'}),('/sessions',{'input_dir':'C:/another'}),
    ('/search',{'query':''}),('/search',{'query':'x','mode':'unknown'}),
    ('/search',{'query':'x','k':0}),('/search',{'query':'x','k':21}),
    ('/search',{'query':'x','k':'3'}),('/search',{'query':'x','doc_ids':'fixed-doc'}),
])
def test_schema_rejects_unknown_paths_and_invalid_retrieval_parameters(monkeypatch,tmp_path,route,body):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        r=client.post(route,json=body)
        assert r.status_code==422 and r.json()['status']=='error'
        assert runtime.calls==[]


def test_validation_missing_sessions_body_limit_and_safe_correlation_ids(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (_,client,_):
        sid=new_session(client)
        path=f'/sessions/{sid}/messages'
        assert client.post(path,json={}).status_code==422
        assert client.post(path,json={'question':'  '}).status_code==422
        assert client.post(path,json={'question':1}).status_code==422
        assert client.post(path,json={'question':'x','version':[]}).status_code==422
        assert client.post('/sessions',content='{bad',headers={'Content-Type':'application/json'}).status_code==422
        assert client.get('/sessions/nonexistent').status_code==404
        assert client.post('/sessions/nonexistent/messages',json={'question':'x'}).status_code==404
        assert client.get('/nonexistent').status_code==404
        huge=client.post('/sessions',content=b'x'*(webapi.MAX_BODY_BYTES+1))
        assert huge.status_code==413
        r=client.get('/health/liveness',headers={'X-Request-ID':'untrusted with spaces'})
        assert r.headers['x-request-id']!='untrusted with spaces'


def test_runtime_failure_clears_context_and_liveness_remains_available(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        sid=new_session(client)
        client.post(f'/sessions/{sid}/messages',json={'question':'正常问题？'})
        runtime.fail=True
        failed=client.post(f'/sessions/{sid}/messages',json={'question':'再次提问？'})
        assert failed.status_code==503 and failed.json()['status']=='unavailable'
        assert client.get(f'/sessions/{sid}').json()['history']==[]
        assert client.post('/sessions',json={}).status_code==503
        assert client.post('/ingest',json={}).status_code==503
        assert client.get('/health/liveness').status_code==200


def test_health_and_metrics_do_not_wait_for_model_generation(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        sid=new_session(client)
        runtime.block=True
        results=[]
        thread=threading.Thread(target=lambda:results.append(client.post(f'/sessions/{sid}/messages',json={'question':'阻塞测试？'})))
        thread.start()
        try:
            assert runtime.entered.wait(3)
            started=time.monotonic()
            assert client.get('/health/liveness').status_code==200
            metrics=client.get('/metrics').json()
            assert metrics['in_flight']>=1
            assert time.monotonic()-started<2
        finally:
            runtime.release.set()
            thread.join(5)
        assert results[0].status_code==200
        data=client.get('/metrics').json()
        assert data['llm_calls_observed']==3
        assert data['completed_requests']>=3
        assert '/sessions/{session_id}/messages' in data['duration_seconds']


def test_shutdown_closes_owned_runtime(monkeypatch,tmp_path):
    with application(monkeypatch,tmp_path) as (runtime,client,_):
        client.get('/health/liveness')
        assert runtime.closed is False
    assert runtime.closed is True
