"""Loopback-only JSON API for the local PDF library and chat sessions.

The service owns one local runtime. Request bodies cannot choose filesystem
paths. One RLock serialises import, embedding and generation; /health remains
available while a model request is running. This is a local demo HTTP service.
"""
from __future__ import annotations

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
from urllib.parse import urlsplit

from .conversation import ChatSession
from .graph import Agent
from .index import ROOT
from .library import LibraryRuntime
from .ollama_client import InvalidOutput, OllamaClient, ToolFailure

MAX_BODY_BYTES = 1024 * 1024


class RequestError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class APIState:
    def __init__(self, runtime):
        self.runtime = runtime
        self.lock = threading.RLock()
        self.sessions: dict[str, ChatSession] = {}
        self.agent = None
        self.snapshot = None

    def clear_sessions(self):
        for session in self.sessions.values():
            session.clear()

    def prepare(self, force_import=False):
        """Caller holds lock. No old conversation survives a failed refresh."""
        try:
            index, changed = self.runtime.prepare(force_import=force_import)
            snapshot = getattr(index, 'snapshot', None)
            changed = bool(changed or (self.snapshot is not None and snapshot != self.snapshot))
            if changed:
                self.clear_sessions()
            if self.agent is None or changed:
                self.agent = Agent(index, self.runtime.client)
                for session in self.sessions.values():
                    session.agent = self.agent
            self.snapshot = snapshot
            return changed
        except (ToolFailure, InvalidOutput, OSError, ValueError, KeyError):
            self.clear_sessions()
            self.agent = None
            self.snapshot = None
            raise

    def documents(self):
        """Read existing publication only; never run imports or model calls."""
        library_dir = self.runtime.library_dir
        manifest_path = library_dir / 'manifest.json'
        if not manifest_path.exists():
            return {'status': 'not_imported', 'documents': [], 'import_report': None}
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        report_name = manifest.get('import_report_path', 'import_report.json')
        report_path = (library_dir / report_name).resolve()
        if not report_path.is_relative_to(library_dir.resolve()):
            raise ToolFailure('Import report path escapes the configured library directory')
        report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else None
        return {'status': 'ready' if manifest.get('documents') else 'no_searchable_documents',
                'documents': manifest.get('documents', []), 'import_report': report,
                'default_version': manifest.get('default_version')}


class LocalAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    server_version = 'LocalDocumentRAG/1.0'

    @property
    def state(self):
        return self.server.api_state

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, fmt, *args):
        # Do not include chat questions or model outputs in HTTP access logs.
        return

    def send_json(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        if self.headers.get('Transfer-Encoding'):
            raise RequestError(400, 'Transfer-Encoding is not supported; send Content-Length')
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError as exc:
            raise RequestError(400, 'Invalid Content-Length') from exc
        if length < 0:
            raise RequestError(400, 'Invalid Content-Length')
        if length > MAX_BODY_BYTES:
            raise RequestError(413, 'JSON body exceeds the 1 MiB limit')
        if not length:
            return {}
        content_type = self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
        if content_type and content_type != 'application/json':
            raise RequestError(400, 'Content-Type must be application/json')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise RequestError(400, 'Incomplete JSON body')
        try:
            body = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError) as exc:
            raise RequestError(400, 'Invalid UTF-8 JSON body') from exc
        if not isinstance(body, dict):
            raise RequestError(400, 'JSON body must be an object')
        return body

    @staticmethod
    def require_fields(body, allowed):
        unknown = set(body) - set(allowed)
        if unknown:
            raise RequestError(400, 'Unsupported fields: ' + ', '.join(sorted(unknown)))

    def _session(self, session_id):
        session = self.state.sessions.get(session_id)
        if session is None:
            raise RequestError(404, 'Unknown session_id')
        return session

    def get(self, path):
        if path == '/health':
            return 200, {'service': 'local-document-rag', 'status': 'ok',
                         'runtime_ready': self.state.agent is not None}
        if path == '/documents':
            return 200, self.state.documents()
        match = re.fullmatch(r'/sessions/([^/]+)', path)
        if match:
            with self.state.lock:
                session = self._session(match.group(1))
                return 200, {'session_id': session.session_id, 'history': copy.deepcopy(session.history)}
        raise RequestError(404, 'Unknown endpoint')

    def post(self, path, body):
        if path == '/import':
            self.require_fields(body, ())
            with self.state.lock:
                changed = self.state.prepare(force_import=True)
                # Explicit import resets contexts even if a custom runtime
                # reports that no bytes changed.
                self.state.clear_sessions()
                return 200, {'status': 'ready', 'corpus_refreshed': changed,
                             'import_report': self.state.runtime.report,
                             'documents': self.state.documents()['documents']}
        if path == '/sessions':
            self.require_fields(body, ())
            with self.state.lock:
                changed = self.state.prepare()
                session = ChatSession(self.state.agent)
                self.state.sessions[session.session_id] = session
                return 201, {'session_id': session.session_id, 'corpus_refreshed': changed}
        match = re.fullmatch(r'/sessions/([^/]+)/(messages|clear)', path)
        if not match:
            raise RequestError(404, 'Unknown endpoint')
        session_id, action = match.groups()
        if action == 'clear':
            self.require_fields(body, ())
            with self.state.lock:
                session = self._session(session_id)
                session.clear()
                return 200, {'session_id': session_id, 'status': 'cleared'}
        self.require_fields(body, ('question', 'version'))
        question, version = body.get('question'), body.get('version')
        if not isinstance(question, str) or not question.strip():
            raise RequestError(400, 'question must be a non-empty string')
        if version is not None and (not isinstance(version, str) or not version.strip()):
            raise RequestError(400, 'version must be a non-empty string or null')
        with self.state.lock:
            session = self._session(session_id)
            changed = self.state.prepare()
            result = session.ask(question, version)
            result['corpus_refreshed'] = changed
            return (503 if result['status'] == 'unavailable' else 200), result

    def dispatch(self, method):
        try:
            path = urlsplit(self.path).path.rstrip('/') or '/'
            code, payload = self.get(path) if method == 'GET' else self.post(path, self.read_json())
            self.send_json(code, payload)
        except RequestError as exc:
            self.send_json(exc.code, {'status': 'error', 'error': str(exc)})
        except (ToolFailure, InvalidOutput, OSError, ValueError, KeyError) as exc:
            self.send_json(503, {'status': 'unavailable', 'error': str(exc),
                                 'import_report': getattr(self.state.runtime, 'report', None)})
        except Exception as exc:
            self.log_error('Unexpected API error: %s', type(exc).__name__)
            self.send_json(500, {'status': 'error', 'error': 'Internal API error'})

    def do_GET(self):
        self.dispatch('GET')

    def do_POST(self):
        self.dispatch('POST')


def create_server(host='127.0.0.1', port=8000, runtime=None):
    if host not in ('127.0.0.1', 'localhost'):
        raise ValueError('The local demo API may bind only to 127.0.0.1 or localhost')
    state = APIState(runtime if runtime is not None else LibraryRuntime(OllamaClient()))
    server = LocalAPIServer((host, port), Handler)
    server.api_state = state
    return server


def serve(host='127.0.0.1', port=8000, input_dir=ROOT/'inbox', library_dir=ROOT/'library', data_dir=ROOT/'data/library'):
    runtime = LibraryRuntime(OllamaClient(), input_dir, library_dir, data_dir)
    server = create_server(host, port, runtime)
    print(f'本地文档问答 API：http://127.0.0.1:{server.server_port}；PDF目录：{runtime.input_dir}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
