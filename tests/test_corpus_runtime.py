import json

from app.corpus_runtime import CorpusRuntime


class Embed:
    embedding_model='fixed-test'
    config={'vector_backend':'numpy'}
    def __init__(self):self.calls=0
    def embed(self,texts):
        self.calls+=1
        return [[1.,float(len(t))+1] for t in texts]


def test_prepared_corpus_reuses_index_and_rebuilds_after_source_change(tmp_path):
    corpus=tmp_path/'corpus';corpus.mkdir()
    source=corpus/'paper.md'
    source.write_text('# Paper\n\n## Method\n\nA documented method.\n',encoding='utf-8')
    (corpus/'manifest.json').write_text(json.dumps({'default_version':'local','documents':[
        {'doc_id':'paper','product':'test','version':'local','path':'paper.md'}]}),encoding='utf-8')
    client=Embed();runtime=CorpusRuntime(client,corpus,tmp_path/'index')
    initial,rebuilt=runtime.prepare()
    assert rebuilt and client.calls==1
    cached,rebuilt=runtime.prepare()
    assert cached is initial and not rebuilt and client.calls==1
    source.write_text(source.read_text(encoding='utf-8')+'Changed methodology.\n',encoding='utf-8')
    updated,rebuilt=runtime.prepare()
    assert rebuilt and updated.snapshot!=initial.snapshot and client.calls==2
    runtime.close()
    assert runtime.index is None


def test_prepared_corpus_restarts_without_reembedding(tmp_path):
    corpus=tmp_path/'corpus';corpus.mkdir()
    (corpus/'paper.md').write_text('# Paper\n\nA persistent source.\n',encoding='utf-8')
    (corpus/'manifest.json').write_text(json.dumps({'default_version':'local','documents':[
        {'doc_id':'paper','product':'test','version':'local','path':'paper.md'}]}),encoding='utf-8')
    client=Embed();first=CorpusRuntime(client,corpus,tmp_path/'index')
    expected=first.prepare()[0].snapshot;first.close()
    second=CorpusRuntime(client,corpus,tmp_path/'index')
    actual,rebuilt=second.prepare()
    assert not rebuilt and actual.snapshot==expected and client.calls==1
    second.close()
