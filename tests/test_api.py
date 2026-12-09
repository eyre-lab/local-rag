"""Loopback HTTP contract tests with fixed runtime/model returns only."""
from contextlib import contextmanager
import copy
import http.client
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

import app.api as api
from app.conversation import ChatSession
from app.ollama_client import ToolFailure


class FakeRuntime:
    def __init__(self, directory):
        self.library_dir = Path(directory)
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.client = object()
        self.index = type('FixedIndex', (), {'snapshot': 'fixed-snapshot'})()
        self.report = {'imported_count': 1, 'files': [], 'test_kind': 'fixed_return_not_real_model'}
        self.calls = []
        self.changed = True
        self.fail = False
        self.questions = []
        self.block_entered = threading.Event()
        self.block_release = threading.Event()
        self.block = False
        (self.library_dir/'manifest.json').write_text(json.dumps({
            'default_version': 'local', 'documents': [{'doc_id': 'fixed-doc', 'version': 'local'}],
            'import_report_path': 'import_report.json'}), encoding='utf-8')
        (self.library_dir/'import_report.json').write_text(json.dumps(self.report), encoding='utf-8')

    def prepare(self, force_import=False):
        self.calls.append(force_import)
        if self.fail:
            raise ToolFailure('fixed runtime unavailable')
        changed, self.changed = self.changed or force_import, False
        return self.index, changed


class FakeAgent:
    def __init__(self, runtime):
        self.runtime = runtime
        self.manifest = {'documents': [{'version': 'local'}]}

    def ask(self, question, version=None, log_dir=None):
        self.runtime.questions.append(question)
        if self.runtime.block:
            self.runtime.block_entered.set()
            assert self.runtime.block_release.wait(10)
        return {'status': 'answered', 'answer': '固定 HTTP 测试答案', 'citations': [], 'versions': ['local'],
                'llm_calls': 3, 'rewrites': 0, 'trace': [], 'mode': 'fixed_http_test_not_real_model'}


@contextmanager
def running_server(monkeypatch, tmp_path):
    runtime = FakeRuntime(tmp_path/'library')
    monkeypatch.setattr(api, 'Agent', lambda index, client: FakeAgent(runtime))
    monkeypatch.setattr(api, 'ChatSession', lambda agent: ChatSession(agent, log_dir=None))
    server = api.create_server(port=0, runtime=runtime)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'

    def call(method, path, body=None, raw=None):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode('utf-8'))
        request = urllib.request.Request(base+path, data=data, method=method,
                                         headers={'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            response = opener.open(request, timeout=15)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)
    try:
        yield runtime, call, server
    finally:
        runtime.block_release.set()
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_health_and_documents_are_read_only_without_prepare(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, _):
        code, data = call('GET', '/health')
        assert code == 200 and data['status'] == 'ok'
        assert data['runtime_ready'] is False
        code, data = call('GET', '/documents')
        assert code == 200 and data['documents'][0]['doc_id'] == 'fixed-doc'
        assert data['import_report']['test_kind'] == 'fixed_return_not_real_model'
        assert runtime.calls == []


def test_sessions_messages_history_and_clear_roundtrip(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, _):
        code, data = call('POST', '/sessions', {})
        assert code == 201 and data['corpus_refreshed'] is True
        sid = data['session_id']
        code, answer = call('POST', f'/sessions/{sid}/messages', {'question': '这里有什么内容？'})
        assert code == 200 and answer['response_mode'] == 'rag'
        assert answer['mode'] == 'fixed_http_test_not_real_model'
        assert answer['session_id'] == sid and answer['turn'] == 1
        assert answer['corpus_refreshed'] is False
        code, data = call('GET', f'/sessions/{sid}')
        assert code == 200 and len(data['history']) == 1
        code, data = call('POST', f'/sessions/{sid}/clear', {})
        assert code == 200 and data['status'] == 'cleared'
        assert call('GET', f'/sessions/{sid}')[1]['history'] == []


def test_import_and_auto_refresh_clear_all_session_context(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, server):
        sid1 = call('POST', '/sessions', {})[1]['session_id']
        sid2 = call('POST', '/sessions', {})[1]['session_id']
        call('POST', f'/sessions/{sid1}/messages', {'question': '第一个主题？'})
        call('POST', f'/sessions/{sid2}/messages', {'question': '第二个主题？'})
        runtime.changed = True
        code, answer = call('POST', f'/sessions/{sid1}/messages', {'question': '来源呢？'})
        assert code == 200 and answer['corpus_refreshed'] is True
        assert answer['status'] == 'need_clarification'
        assert server.api_state.sessions[sid2].history == []
        code, result = call('POST', '/import', {})
        assert code == 200 and result['corpus_refreshed'] is True
        assert runtime.calls[-1] is True
        assert all(not s.history for s in server.api_state.sessions.values())


def test_invalid_bodies_unknown_paths_and_body_limit(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, server):
        sid = call('POST', '/sessions', {})[1]['session_id']
        assert call('POST', '/sessions', raw=b'{bad')[0] == 400
        assert call('POST', '/sessions', raw=b'[]')[0] == 400
        assert call('POST', '/sessions', {'input_dir': 'C:/other'})[0] == 400
        assert call('POST', '/import', {'path': 'C:/other.pdf'})[0] == 400
        assert call('POST', f'/sessions/{sid}/messages', {})[0] == 400
        assert call('POST', f'/sessions/{sid}/messages', {'question': 5})[0] == 400
        assert call('POST', f'/sessions/{sid}/messages', {'question': 'x', 'version': []})[0] == 400
        assert call('GET', '/sessions/unknown')[0] == 404
        assert call('POST', '/sessions/unknown/messages', {'question': 'x'})[0] == 404
        assert call('GET', '/missing')[0] == 404
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        conn.putrequest('POST', '/sessions')
        conn.putheader('Content-Length', str(api.MAX_BODY_BYTES+1))
        conn.endheaders()
        response = conn.getresponse()
        assert response.status == 413
        response.read()
        conn.close()


def test_runtime_failure_returns_503_and_clears_existing_context(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, server):
        sid = call('POST', '/sessions', {})[1]['session_id']
        call('POST', f'/sessions/{sid}/messages', {'question': '正常主题？'})
        runtime.fail = True
        code, result = call('POST', f'/sessions/{sid}/messages', {'question': '再次询问？'})
        assert code == 503 and result['status'] == 'unavailable'
        assert server.api_state.sessions[sid].history == []
        assert call('POST', '/sessions', {})[0] == 503
        assert call('POST', '/import', {})[0] == 503
        assert call('GET', '/health')[0] == 200


def test_health_does_not_wait_for_model_lock(monkeypatch, tmp_path):
    with running_server(monkeypatch, tmp_path) as (runtime, call, _):
        sid = call('POST', '/sessions', {})[1]['session_id']
        runtime.block = True
        thread = threading.Thread(target=lambda: call('POST', f'/sessions/{sid}/messages', {'question': '阻塞模型测试'}))
        thread.start()
        assert runtime.block_entered.wait(5)
        assert call('GET', '/health')[0] == 200
        runtime.block_release.set()
        thread.join(5)
        assert not thread.is_alive()


def test_rejects_external_bind_addresses():
    with pytest.raises(ValueError, match='127.0.0.1'):
        api.create_server(host='0.0.0.0', port=0)
