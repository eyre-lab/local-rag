"""Real persistent Qdrant local integration; only embedding values are fixed."""
import json
from pathlib import Path

import numpy as np
import pytest

from app.index import build_index
from app.retrieve import Index, lexical_tokens
from app.vector_store import QdrantStore, collection_name, point_id


class FixedEmbed:
    embedding_model='fixed-db-integration-embedding'

    def __init__(self,path):
        self.config={'vector_backend':'qdrant','qdrant_path':str(path),'qdrant_url':None,
                     'retrieval_mode':'hybrid','candidate_k':12,'rrf_k':60}

    def embed(self,texts):
        return [[0.1+float('retry' in t.lower()),0.1+float('timeout' in t.lower()),0.1] for t in texts]


def setup_index(tmp_path):
    corpus=tmp_path/'corpus'; corpus.mkdir()
    documents=[]
    for version in ('v1','v2'):
        (corpus/f'{version}.md').write_text(f'# Manual {version}\n\n## Retry\n\nretry.max_attempts defaults to five.\n\n## Timeout\n\ntimeout defaults to twenty seconds.\n',encoding='utf-8')
        documents.append({'doc_id':f'manual-{version}','product':'test','version':version,'path':f'{version}.md'})
    (corpus/'manifest.json').write_text(json.dumps({'product':'test','default_version':'v2','documents':documents}),encoding='utf-8')
    client=FixedEmbed(tmp_path/'qdrant')
    data=tmp_path/'index'
    meta=build_index(client,data,corpus)
    return client,data,corpus,meta


def test_real_database_persists_payloads_and_applies_version_and_document_filters(tmp_path):
    client,data,corpus,meta=setup_index(tmp_path)
    index=Index(client,data,corpus)
    try:
        assert index.backend=='qdrant'
        assert meta['vector_store']['execution_mode']=='embedded_local_exact'
        results=index.search('retry.max_attempts',['v2'],mode='dense')
        assert results and all(r['version']=='v2' for r in results)
        assert results[0]['section'].endswith('Retry')
        assert index.search('retry',['v1','v2'],mode='hybrid',doc_ids=['manual-v1'])
        assert all(r['doc_id']=='manual-v1' for r in index.search('retry',['v1','v2'],doc_ids=['manual-v1']))
        assert index.search('retry',['v2'],doc_ids=[])==[]
        stored=index.store.search(index.snapshot,[1,0.1,0.1],['v2'],limit=1)[0]
        assert stored['payload']['source_sha'] and stored['payload']['start']>=0
        assert stored['payload']['_snapshot']==meta['snapshot']
        assert str(point_id(stored['chunk_id']))
    finally:
        index.close()
    reopened=Index(client,data,corpus)
    try:
        assert reopened.search('timeout',['v2'],mode='dense')[0]['section'].endswith('Timeout')
    finally:
        reopened.close()


def test_qdrant_is_the_dense_backend_not_the_numpy_audit_matrix(tmp_path):
    client,data,corpus,_=setup_index(tmp_path)
    index=Index(client,data,corpus)
    class AuditMustNotSearch:
        def __getitem__(self,key):
            raise AssertionError('Production dense retrieval used the NumPy audit matrix')
    index.vectors=AuditMustNotSearch()
    try:
        assert index.search('retry',['v2'],mode='dense')
    finally:
        index.close()


def test_multiple_indices_share_a_client_and_close_independently(tmp_path):
    client,data,corpus,_=setup_index(tmp_path)
    first,second=Index(client,data,corpus),Index(client,data,corpus)
    assert first.store._entry is second.store._entry
    first.close()
    assert second.search('retry',['v1'],mode='dense')
    second.close()
    with QdrantStore(client.config) as store:
        assert store.list_snapshots()[0]['points']>0


def test_snapshot_republication_is_idempotent_and_new_snapshot_excludes_removed_document(tmp_path):
    client,data,corpus,first=setup_index(tmp_path)
    second=build_index(client,data,corpus)
    assert first['snapshot']==second['snapshot']
    with QdrantStore(client.config) as store:
        assert len(store.list_snapshots())==1
        original_count=store.list_snapshots()[0]['points']
    manifest=json.loads((corpus/'manifest.json').read_text(encoding='utf-8'))
    manifest['documents']=manifest['documents'][1:]
    (corpus/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    newer=build_index(client,data,corpus)
    assert newer['snapshot']!=first['snapshot']
    index=Index(client,data,corpus)
    try:
        assert index.search('retry',['v1','v2'])
        assert all(r['doc_id']=='manual-v2' for r in index.search('retry',['v1','v2']))
        snapshots=index.store.list_snapshots()
        assert len(snapshots)==2 and sum(s['points'] for s in snapshots)>original_count
        with pytest.raises(ValueError,match='confirm'):
            index.store.delete_snapshot(first['snapshot'])
        assert index.store.delete_snapshot(first['snapshot'],confirm=True)
        assert index.store.list_snapshots()[0]['snapshot']==newer['snapshot']
    finally:
        index.close()


def test_rrf_ranks_are_auditable_and_technical_tokens_are_preserved(tmp_path):
    client,data,corpus,_=setup_index(tmp_path)
    index=Index(client,data,corpus)
    try:
        hits=index.search('retry.max_attempts',['v2'],mode='hybrid')
        assert hits[0]['section'].endswith('Retry')
        for hit in hits:
            expected=sum(1/(60+rank) for rank in (hit['dense_rank'],hit['sparse_rank']) if rank is not None)
            assert hit['score']==pytest.approx(expected,abs=1e-9)
            assert hit['retrieval_method']=='qdrant_dense_bm25_rrf'
        assert index.search('retry',['v2'],mode='agent')==index.search('retry',['v2'],mode='hybrid')
        tokens=lexical_tokens('retry.max_attempts Recall@5 默认值 default retry')
        assert 'retry.max_attempts' in tokens and 'recall@5' in tokens and 'default' in tokens and 'retry' in tokens
        assert '默认' in tokens
    finally:
        index.close()


def test_corrupted_qdrant_payload_is_rejected_not_silently_replaced(tmp_path):
    client,data,corpus,meta=setup_index(tmp_path)
    chunks=json.loads((data/'chunks.json').read_text(encoding='utf-8'))
    with QdrantStore(client.config) as store:
        store._entry.client.set_payload(collection_name(meta['snapshot']),payload={'section':'tampered'},
                                        points=[point_id(chunks[0]['chunk_id'])],wait=True)
    with pytest.raises(ValueError,match='payload checksum'):
        Index(client,data,corpus)
    with pytest.raises(ValueError,match='refuse to overwrite'):
        build_index(client,data,corpus)


def test_old_schema_requires_explicit_rebuild(tmp_path):
    client,data,corpus,meta=setup_index(tmp_path)
    meta['schema']=1
    (data/'meta.json').write_text(json.dumps(meta),encoding='utf-8')
    with pytest.raises(ValueError,match='schema changed'):
        Index(client,data,corpus)
