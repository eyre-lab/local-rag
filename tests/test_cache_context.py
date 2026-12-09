from app.embedding_cache import EmbeddingCache
from app.context import fit_chunks


def test_embedding_cache_reuses_text_but_invalidates_changed_model(tmp_path):
    cache = EmbeddingCache(tmp_path/'cache.sqlite3')
    batches = []
    def model(texts):
        batches.append(texts)
        return [[float(len(t)),1.] for t in texts]
    _, first = cache.embed(['a','bb','a'], 'weights-v1', model)
    _, second = cache.embed(['bb','a'], 'weights-v1', model)
    _, third = cache.embed(['a'], 'weights-v2', model)
    assert first['computed_unique']==2 and second['cache_hits']==2
    assert third['computed_unique']==1 and batches==[['a','bb'],['a']]


def test_context_keeps_whole_chunks_and_balances_versions():
    chunks = [{'chunk_id':str(i),'version':v,'section':'test','text':'界'*100} for i,v in enumerate(['v1','v1','v2'])]
    config = {'num_ctx':2400,'num_predict':128,'evidence_char_budget':1000}
    chosen, info = fit_chunks(chunks,['v1','v2'],config)
    assert info['selected_bytes']<=info['budget_byte_upper_bound']
    assert chosen[0]['version']=='v1'
    assert all(c['text']=='界'*100 for c in chosen)
