"""Scope isolation contracts with fixed model returns; no model quality claims."""
import copy
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.conversation import ChatSession
from app.fixtures import FixedBranchClient
from app.graph import Agent
from app.index import ROOT, load_chunks
from app.schemas import Grade
import app.webapi as webapi


class ScopedIndex:
    corpus_dir = ROOT/'corpus'
    snapshot = 'fixed-document-scope'

    def __init__(self):
        self.filters = []
        self.chunks = [c for c in load_chunks() if c['section'].endswith(' > 重试配置')]

    def search(self, query, versions, k=5, mode=None, doc_ids=None):
        self.filters.append(copy.deepcopy(doc_ids))
        return [dict(c,score=1.) for c in self.chunks
                if c['version'] in versions and (doc_ids is None or c['doc_id'] in doc_ids)]


class RewriteOnceClient(FixedBranchClient):
    def __init__(self):
        super().__init__('recovery')
        self.grades = 0

    def structured(self, schema, system, user, timeout):
        if schema is Grade:
            self.grades += 1
            if self.grades == 1:
                candidates=json.loads(user)['candidates']
                return Grade(relevant_ids=[candidates[0]['chunk_id']],sufficient=False,
                             missing='Fixed first-pass incomplete decision',reason='Fixed branch test'),{}
        return super().structured(schema,system,user,timeout)


def test_filter_is_preserved_across_rewrite_and_retrieval_metadata():
    index=ScopedIndex()
    result=Agent(index,RewriteOnceClient()).ask('重试配置是什么？','v2',log_dir=None,
                                              doc_ids=['asterqueue-v2'])
    assert result['status']=='answered' and result['rewrites']==1
    assert index.filters==[['asterqueue-v2'],['asterqueue-v2']]
    assert result['doc_ids']==['asterqueue-v2']
    assert all(c['doc_id']=='asterqueue-v2' for c in result['citations'])
    retrieval=[e for e in result['trace'] if e['node']=='retrieval']
    assert len(retrieval)==2 and all(e['doc_ids']==['asterqueue-v2'] for e in retrieval)
    assert all(h['doc_id']=='asterqueue-v2' for e in retrieval for h in e['hits'])


@pytest.mark.parametrize('ids',[[],['unknown'],['asterqueue-v1','unknown'],'asterqueue-v1',[None]])
def test_invalid_filter_is_clarified_before_any_tool(ids):
    index=ScopedIndex()
    result=Agent(index,FixedBranchClient('recovery')).ask('重试配置？',log_dir=None,doc_ids=ids)
    assert result['status']=='need_clarification'
    assert result['reason']=='document_scope' and result['llm_calls']==0
    assert index.filters==[] and result['citations']==[]


def test_document_selection_adjusts_default_version_and_rejects_incompatible_version():
    index=ScopedIndex()
    agent=Agent(index,FixedBranchClient('recovery'))
    result=agent.ask('重试配置？',log_dir=None,doc_ids=['asterqueue-v1'])
    assert result['status']=='answered' and result['versions']==['v1']
    assert all(c['doc_id']=='asterqueue-v1' for c in result['citations'])
    before=len(index.filters)
    wrong=agent.ask('重试配置？','v2',log_dir=None,doc_ids=['asterqueue-v1'])
    assert wrong['status']=='need_clarification' and len(index.filters)==before


def test_filter_support_detects_kwargs_wrappers():
    class Wrapped(ScopedIndex):
        def search(self,query,versions,k=5,**kwargs):
            return super().search(query,versions,k,**kwargs)
    index=Wrapped()
    result=Agent(index,FixedBranchClient('recovery')).ask('重试配置？',log_dir=None,
                    doc_ids=['asterqueue-v2'])
    assert result['status']=='answered' and index.filters==[['asterqueue-v2']]


def test_legacy_or_leaky_retriever_cannot_silently_search_other_documents():
    class Legacy(ScopedIndex):
        def search(self,query,versions,k=5):
            raise AssertionError('Unsupported scoped search must not execute')
    class Leaky(ScopedIndex):
        def search(self,query,versions,k=5,mode=None,doc_ids=None):
            return [c for c in self.chunks if c['doc_id']=='asterqueue-v1']
    for index in (Legacy(),Leaky()):
        result=Agent(index,FixedBranchClient('recovery')).ask('重试配置？','v2',log_dir=None,
                                                            doc_ids=['asterqueue-v2'])
        assert result['status']=='unavailable' and result['llm_calls']==0
        assert result['citations']==[]


class ConversationAgent:
    manifest={'default_version':'local','documents':[
        {'doc_id':'A','version':'local'}, {'doc_id':'B','version':'local'}]}

    def __init__(self):
        self.calls=[]

    def ask(self,question,version=None,log_dir=None,doc_ids=None):
        self.calls.append({'question':question,'doc_ids':copy.deepcopy(doc_ids)})
        selected='A' if doc_ids is None else doc_ids[0]
        return {'status':'answered','answer':'Fixed scoped answer','versions':['local'],
                'trace_id':'fixed-'+selected,'mode':'fixed_scope_contract','trace':[],
                'llm_calls':3,'rewrites':0,'citations':[{'doc_id':selected,'chunk_id':'chunk-'+selected,
                    'source_path':selected+'.md','section':'Fixed Section','start':0,'end':5,'quote':'Fixed'}]}


def test_session_retains_scope_but_switching_documents_clears_source_and_topic(monkeypatch):
    monkeypatch.setattr('app.conversation.validate_existing_citation',lambda c:c)
    agent=ConversationAgent()
    session=ChatSession(agent,log_dir=None)
    first=session.ask('What is the configuration?',doc_ids=['A'])
    follow=session.ask('来源呢？')
    assert follow['status']=='answered' and follow['doc_ids']==['A']
    assert follow['llm_calls']==0 and len(agent.calls)==1
    assert follow['citations']==first['citations']
    changed=session.ask('来源呢？',doc_ids=['B'])
    assert changed['status']=='need_clarification' and changed['citations']==[]
    assert changed['context']['document_scope_changed'] and len(agent.calls)==1
    assert session.ask('那默认值呢？')['reason']=='missing_followup_topic'
    next_answer=session.ask('What is the timeout?')
    assert next_answer['doc_ids']==['B'] and agent.calls[-1]['doc_ids']==['B']
    assert all(c['doc_id']=='B' for c in next_answer['citations'])
    assert len(session.history)==5  # Audit history survives document changes.
    session.clear()
    assert session.previous_doc_ids is None and session.history==[]
    assert session.ask('New whole-corpus question')['doc_ids'] is None


def test_reordered_ids_do_not_reset_context_and_invalid_selection_cannot_reuse_sources(monkeypatch):
    monkeypatch.setattr('app.conversation.validate_existing_citation',lambda c:c)
    agent=ConversationAgent()
    session=ChatSession(agent,log_dir=None)
    session.ask('Configuration?',doc_ids=['B','A'])
    same=session.ask('来源呢？',doc_ids=['A','B','A'])
    assert same['status']=='answered' and not same['context']['document_scope_changed']
    assert same['doc_ids']==['A','B'] and len(agent.calls)==1
    invalid=session.ask('来源呢？',doc_ids=['unknown'])
    assert invalid['status']=='need_clarification' and invalid['citations']==[]
    assert session.ask('来源呢？')['status']=='need_clarification'


def test_session_refuses_tampered_cross_document_citation(monkeypatch):
    checked=[]
    monkeypatch.setattr('app.conversation.validate_existing_citation',lambda c:checked.append(c) or c)
    session=ChatSession(ConversationAgent(),log_dir=None)
    session.ask('Configuration?',doc_ids=['A'])
    session.last_result['citations'][0]['doc_id']='B'
    answer=session.ask('来源呢？')
    assert answer['status']=='unavailable' and answer['citations']==[] and checked==[]


def test_http_validates_scope_and_supports_sticky_followups(monkeypatch,tmp_path):
    agent=ConversationAgent()
    library=tmp_path/'library'
    library.mkdir()
    (library/'manifest.json').write_text(json.dumps(agent.manifest),encoding='utf-8')
    searches=[]
    def search(query,versions,k,mode,doc_ids):
        searches.append(doc_ids)
        return [{'chunk_id':'fixed-B','doc_id':'B','version':'local','text':'fixed','section':'Fixed','score':1.}]
    index=SimpleNamespace(snapshot='fixed-snapshot',search=search)
    runtime=SimpleNamespace(library_dir=library,client=SimpleNamespace(config={}),index=index,
                            prepare=lambda force_import=False:(index,False),close=lambda:None)
    monkeypatch.setattr(webapi,'Agent',lambda *args:agent)
    monkeypatch.setattr('app.conversation.validate_existing_citation',lambda c:c)
    with TestClient(webapi.create_app(runtime,session_dir=None)) as client:
        sid=client.post('/sessions',json={}).json()['session_id']
        route=f'/sessions/{sid}/messages'
        for ids in ([],['unknown']):
            response=client.post(route,json={'question':'Configuration?','doc_ids':ids})
            assert response.status_code==422 and agent.calls==[]
        initial=client.post(route,json={'question':'Configuration?','doc_ids':['A']})
        assert initial.status_code==200 and initial.json()['doc_ids']==['A']
        follow=client.post(route,json={'question':'来源呢？'})
        assert follow.json()['response_mode']=='citation_followup' and follow.json()['llm_calls']==0
        assert follow.json()['doc_ids']==['A'] and len(agent.calls)==1
        changed=client.post(route,json={'question':'来源呢？','doc_ids':['B']})
        assert changed.json()['status']=='need_clarification' and changed.json()['citations']==[]
        assert client.post('/search',json={'query':'configuration','doc_ids':['unknown']}).status_code==422
        result=client.post('/search',json={'query':'configuration','doc_ids':['B']})
        assert result.status_code==200 and searches==[['B']]
