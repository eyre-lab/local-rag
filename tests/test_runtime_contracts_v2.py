"""Runtime/cache regressions with fixed embeddings; these are not quality scores."""
import hashlib
import json
import sqlite3
from unittest.mock import Mock

import fitz
from pydantic import ValidationError
import pytest

from app.embedding_cache import EmbeddingCache
from app.library import LibraryRuntime
from app.ollama_client import ToolFailure
from app.settings import Settings


@pytest.mark.parametrize('bad_vectors',[
    [[1.,0.],[0.,0.]],
    [[1.,0.],[float('nan'),1.]],
    [[1.,0.],[True,1.]],
    [[1.,0.],[]],
    [[1.,0.],[1.,0.,0.]],
    [[1.,0.]],
],ids=['zero','nonfinite','boolean','empty','different_dimensions','wrong_row_count'])
def test_failed_embedding_batch_does_not_publish_any_cache_rows(tmp_path,bad_vectors):
    cache=EmbeddingCache(tmp_path/'cache.sqlite3')
    with pytest.raises(ValueError):
        cache.embed(['alpha','beta'],'fixed-digest',lambda texts:bad_vectors)

    recomputed=[]
    def healthy(texts):
        recomputed.extend(texts)
        return [[1.,0.] for _ in texts]
    vectors,stats=cache.embed(['alpha','beta'],'fixed-digest',healthy)
    assert recomputed==['alpha','beta']
    assert vectors==[[1.,0.],[1.,0.]] and stats['cache_hits']==0


def seed_cached_vector(cache,text,digest,vector):
    # Persist an old-release artifact rather than monkeypatching the cache read.
    text_sha=hashlib.sha256(text.encode('utf-8')).hexdigest()
    with sqlite3.connect(cache.path) as connection:
        connection.execute('INSERT OR REPLACE INTO embeddings VALUES(?,?,?)',
                           (digest,text_sha,json.dumps(vector)))


@pytest.mark.parametrize('old_vector',[[0.,0.],[float('nan'),1.]],ids=['old_zero','old_nan'])
def test_invalid_old_cached_vector_is_recomputed_and_replaced(tmp_path,old_vector):
    cache=EmbeddingCache(tmp_path/'cache.sqlite3')
    seed_cached_vector(cache,'legacy document','fixed-digest',old_vector)
    provider=Mock(return_value=[[1.,0.]])
    vectors,stats=cache.embed(['legacy document'],'fixed-digest',provider)
    provider.assert_called_once_with(['legacy document'])
    assert vectors==[[1.,0.]] and stats['computed_unique']==1 and stats['cache_hits']==0

    unused_provider=Mock(side_effect=AssertionError('A repaired row must be reusable'))
    repeated,stats=cache.embed(['legacy document'],'fixed-digest',unused_provider)
    assert repeated==vectors and stats['cache_hits']==1
    unused_provider.assert_not_called()


def test_unparseable_old_cache_row_is_recomputed(tmp_path):
    cache=EmbeddingCache(tmp_path/'cache.sqlite3')
    text='legacy document'
    with sqlite3.connect(cache.path) as connection:
        connection.execute('INSERT INTO embeddings VALUES(?,?,?)',
                           ('legacy-digest',hashlib.sha256(text.encode()).hexdigest(),'{invalid-json'))
    provider=Mock(return_value=[[1.,0.]])
    vectors,stats=cache.embed([text],'legacy-digest',provider)
    provider.assert_called_once_with([text])
    assert vectors==[[1.,0.]] and stats['computed_unique']==1


def test_model_digest_keeps_dimensions_across_incremental_batches(tmp_path):
    cache=EmbeddingCache(tmp_path/'cache.sqlite3')
    cache.embed(['alpha'],'fixed-digest',lambda texts:[[1.,0.]])
    with pytest.raises(ValueError):
        cache.embed(['beta'],'fixed-digest',lambda texts:[[1.,0.,0.]])

    provider=Mock(return_value=[[0.,1.]])
    vectors,_=cache.embed(['alpha','beta'],'fixed-digest',provider)
    provider.assert_called_once_with(['beta'])
    assert vectors==[[1.,0.],[0.,1.]]
    # A different digest can legitimately describe a different embedding space.
    other,_=cache.embed(['gamma'],'other-digest',lambda texts:[[1.,0.,0.]])
    assert other==[[1.,0.,0.]]


def test_all_cache_hits_still_reject_inconsistent_model_dimensions(tmp_path):
    cache=EmbeddingCache(tmp_path/'cache.sqlite3')
    seed_cached_vector(cache,'alpha','legacy-digest',[1.,0.])
    seed_cached_vector(cache,'beta','legacy-digest',[1.,0.,0.])
    with pytest.raises(ValueError):
        cache.embed(['alpha','beta'],'legacy-digest',
                    Mock(side_effect=AssertionError('Dimension validation must not need inference')))


@pytest.mark.parametrize('overrides',[
    {'vector_backend':'unknown'},
    {'retrieval_mode':'rrf-typo'},
    {'num_ctx':2048,'num_predict':2048},
    {'num_ctx':2048,'num_predict':256},
    {'unrecognised_setting':True},
])
def test_settings_reject_invalid_runtime_contracts(overrides):
    with pytest.raises(ValidationError):
        Settings.model_validate(overrides)


def test_valid_smaller_context_and_modes_remain_usable():
    settings=Settings(num_ctx=4096,num_predict=512,vector_backend='numpy',retrieval_mode='dense')
    assert settings.num_ctx==4096 and settings.num_predict==512


def test_removing_last_real_pdf_closes_index_before_reporting_empty_library(tmp_path):
    inbox=tmp_path/'inbox'
    inbox.mkdir()
    pdf_path=inbox/'manual.pdf'
    with fitz.open() as pdf:
        page=pdf.new_page()
        page.insert_text((50,70),'Retry configuration')
        page.insert_text((50,100),'The retry limit is five attempts. This text supports local document search.')
        pdf.save(pdf_path)

    class FixedEmbeddingClient:
        embedding_model='fixed-runtime-embedding'
        config={'vector_backend':'numpy'}
        def __init__(self):
            self.calls=0
        def embed(self,texts):
            self.calls+=1
            return [[1.,0.5] for _ in texts]

    client=FixedEmbeddingClient()
    runtime=LibraryRuntime(client,inbox,tmp_path/'library',tmp_path/'index')
    index,_=runtime.prepare()
    assert index.chunks and runtime.report['imported_count']==1
    close=Mock(wraps=index.close)
    index.close=close
    calls_before_removal=client.calls
    pdf_path.unlink()

    with pytest.raises(ToolFailure,match='没有可检索'):
        runtime.prepare()
    assert runtime.index is None and runtime.report['imported_count']==0
    close.assert_called_once_with()
    assert client.calls==calls_before_removal
    runtime.close()
    close.assert_called_once_with()
