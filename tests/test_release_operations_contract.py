"""Operations harness safety contracts; these are not real-model quality tests."""
import copy
import json

import pytest

from scripts.verify_release_operations import choose_cases, prepare_workspace


def case(doc_id,split='dev',answerable=True):
    return {'id':doc_id,'split':split,'answerable':answerable,'doc_ids':[doc_id],
            'question':'What is the method?'}


def config():
    return {'qdrant_path':'data/main','qdrant_url':'http://example.invalid',
            'vector_backend':'qdrant','embedding_cache_path':'data/cache.sqlite3'}


def corpus(tmp_path):
    source=tmp_path/'original';source.mkdir()
    docs=[]
    for name in ('paper-a','paper-b'):
        path=source/(name+'.md');path.write_text('# '+name+'\n\nSource article text.\n',encoding='utf-8')
        docs.append({'doc_id':name,'version':'local','product':'test','path':path.name})
    (source/'manifest.json').write_text(json.dumps({'documents':docs,'default_version':'local'}),encoding='utf-8')
    return source


def test_operations_selection_never_uses_test_or_repeated_papers():
    cases=[case('test','test'),case('negative',answerable=False),case('one'),case('one'),case('two')]
    assert [c['id'] for c in choose_cases({'cases':cases})]==['one','two']
    with pytest.raises(ValueError,match='two distinct'):
        choose_cases([case('only'),case('only')])


def test_workspace_isolates_vector_storage_and_does_not_leak_labels(tmp_path):
    source=corpus(tmp_path);settings=config();original=copy.deepcopy(settings)
    before={p.name:p.read_bytes() for p in source.iterdir()}
    prepared,cases,cloned=prepare_workspace(source,{'cases':[case('paper-a'),case('paper-b')],
        'labels':'ANSWERS_MUST_NOT_ENTER_CORPUS'},settings,tmp_path/'isolated')
    assert cloned['qdrant_url'] is None and cloned['qdrant_path']==str(tmp_path/'isolated/qdrant')
    assert settings==original
    assert {p.name:p.read_bytes() for p in source.iterdir()}==before
    assert all('ANSWERS_MUST_NOT_ENTER_CORPUS' not in p.read_text(encoding='utf-8') for p in prepared.rglob('*.md'))
    manifest=json.loads((prepared/'manifest.json').read_text(encoding='utf-8'))
    assert len(manifest['documents'])==2 and {c['doc_ids'][0] for c in cases}=={'paper-a','paper-b'}


def test_workspace_rejects_manifest_path_escape_before_copying(tmp_path):
    source=corpus(tmp_path)
    manifest=json.loads((source/'manifest.json').read_text(encoding='utf-8'))
    (tmp_path/'outside.md').write_text('not allowed',encoding='utf-8')
    manifest['documents'][0]['path']='../outside.md'
    (source/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    with pytest.raises(ValueError,match='escapes'):
        prepare_workspace(source,[case('paper-a'),case('paper-b')],config(),tmp_path/'isolated')
    assert not (tmp_path/'isolated/corpus/papers/paper-a.md').exists()


def test_existing_operations_workspace_cannot_be_reused(tmp_path):
    source=corpus(tmp_path);workspace=tmp_path/'used';workspace.mkdir()
    with pytest.raises(FileExistsError):
        prepare_workspace(source,[case('paper-a'),case('paper-b')],config(),workspace)
