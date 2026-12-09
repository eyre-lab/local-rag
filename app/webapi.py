"""Typed FastAPI boundary for the local document, retrieval and chat workflow.

Run one worker for embedded Qdrant. Heavy operations share one lock; liveness,
readiness and metrics do not wait for a model generation to finish. The service
reads a configured local input directory rather than accepting arbitrary paths.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
import copy
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Literal
import uuid

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .conversation import ChatSession
from .corpus_runtime import CorpusRuntime
from .graph import Agent, resolve_scope, resolve_document_scope
from .index import ROOT
from .library import LibraryRuntime
from .ollama_client import InvalidOutput, OllamaClient, ToolFailure

MAX_BODY_BYTES = 1024 * 1024
SERVICE_VERSION = '2.0.0'
STATIC_DIR = Path(__file__).resolve().parent/'static'


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class EmptyRequest(StrictRequest):
    pass


class MessageRequest(StrictRequest):
    question: str = Field(min_length=1, max_length=4000)
    version: str | None = Field(default=None, min_length=1, max_length=100)
    doc_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)


class SearchRequest(StrictRequest):
    query: str = Field(min_length=1, max_length=2000)
    version: str | None = Field(default=None, min_length=1, max_length=100)
    k: int = Field(default=5, ge=1, le=20, strict=True)
    mode: Literal['dense', 'hybrid'] = 'hybrid'
    doc_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)


class Envelope(BaseModel):
    request_id: str


class ErrorResponse(Envelope):
    status: Literal['error', 'unavailable']
    error: str


class UiConfigResponse(Envelope):
    library_kind: Literal['corpus', 'pdf']
    title: str
    description: str
    source_hint: str
    input_directory: str | None


class LivenessResponse(Envelope):
    service: str = 'local-document-rag'
    version: str = SERVICE_VERSION
    status: Literal['ok'] = 'ok'
    runtime_ready: bool


class ReadinessResponse(Envelope):
    status: Literal['ready', 'not_ready']
    documents_published: bool
    index_loaded: bool
    models_available: bool
    required_models: list[str]
    available_models: list[str]
    reason: str | None = None


class DocumentsResponse(Envelope):
    status: str
    documents: list[dict[str, Any]]
    import_report: dict[str, Any] | None = None
    default_version: str | None = None
    snapshot: str | None = None


class IngestResponse(DocumentsResponse):
    corpus_refreshed: bool


class SessionResponse(Envelope):
    session_id: str
    corpus_refreshed: bool


class SessionHistoryResponse(Envelope):
    session_id: str
    history: list[dict[str, Any]]


class ClearedResponse(Envelope):
    session_id: str
    status: Literal['cleared'] = 'cleared'


class MessageResponse(Envelope):
    # Preserve trace/provenance fields from the bounded graph rather than
    # silently discarding them when Pydantic renders the HTTP response.
    model_config = ConfigDict(extra='allow')
    status: Literal['answered', 'need_clarification', 'insufficient_evidence', 'unavailable']
    answer: str
    citations: list[dict[str, Any]]
    session_id: str
    turn: int
    response_mode: str
    llm_calls: int | None
    corpus_refreshed: bool
    doc_ids: list[str] | None = None


class SearchResponse(Envelope):
    status: Literal['ok'] = 'ok'
    query: str
    versions: list[str]
    mode: Literal['dense', 'hybrid']
    doc_ids: list[str] | None = None
    hits: list[dict[str, Any]]
    snapshot: str
    corpus_refreshed: bool


class CollectionsResponse(Envelope):
    status: Literal['loaded', 'not_loaded']
    backend: str
    active_snapshot: str | None
    collections: list[dict[str, Any]]


class MetricsResponse(Envelope):
    completed_requests: int
    in_flight: int
    http_errors: int
    status_codes: dict[str, int]
    llm_calls_observed: int
    results_without_call_count: int
    citation_followups: int
    duration_seconds: dict[str, dict[str, Any]]


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.completed = self.in_flight = self.errors = 0
        self.codes = Counter()
        self.llm_calls = self.unknown_calls = self.followups = 0
        self.latencies = defaultdict(lambda: deque(maxlen=512))

    def begin(self):
        with self.lock:
            self.in_flight += 1

    def finish(self, route, status_code, elapsed):
        with self.lock:
            self.in_flight -= 1
            self.completed += 1
            self.errors += int(status_code >= 400)
            self.codes[str(status_code)] += 1
            self.latencies[route].append(elapsed)

    def observe_result(self, result):
        with self.lock:
            calls = result.get('llm_calls')
            if isinstance(calls, int) and not isinstance(calls, bool):
                self.llm_calls += calls
            else:
                self.unknown_calls += 1
            self.followups += int(result.get('response_mode') == 'citation_followup' and result.get('status') == 'answered')

    def snapshot(self):
        with self.lock:
            latency = {}
            bounds = (0.1, 0.5, 1, 2, 5, 10, 30, 60)
            for route, values in self.latencies.items():
                observed = sorted(values)
                def percentile(q):
                    p = (len(observed)-1)*q
                    lo = int(p)
                    hi = min(lo+1, len(observed)-1)
                    return observed[lo]+(observed[hi]-observed[lo])*(p-lo)
                latency[route] = {'sample_count':len(observed), 'retained_limit':512,
                    'p50':round(percentile(0.5),6), 'p95':round(percentile(0.95),6),
                    'le_buckets':{str(b):sum(v <= b for v in values) for b in bounds}}
            return {'completed_requests':self.completed, 'in_flight':self.in_flight,
                    'http_errors':self.errors, 'status_codes':dict(self.codes),
                    'llm_calls_observed':self.llm_calls, 'results_without_call_count':self.unknown_calls,
                    'citation_followups':self.followups, 'duration_seconds':latency}


class ServiceState:
    def __init__(self, runtime, session_dir):
        self.runtime = runtime
        self.session_dir = Path(session_dir) if session_dir is not None else None
        self.lock = threading.RLock()
        self.sessions: dict[str, ChatSession] = {}
        self.agent = None
        self.snapshot = None
        self.metrics = Metrics()

    def clear_sessions(self):
        for session in self.sessions.values():
            session.clear()

    def prepare(self, force_import=False):
        try:
            index, changed = self.runtime.prepare(force_import=force_import)
            snapshot = index.snapshot
            changed = bool(changed or self.snapshot is not None and snapshot != self.snapshot)
            if changed:
                self.clear_sessions()
            if self.agent is None or changed:
                self.agent = Agent(index, self.runtime.client)
                for session in self.sessions.values():
                    session.agent = self.agent
            self.snapshot = snapshot
            return index, changed
        except (ToolFailure, InvalidOutput, OSError, ValueError, KeyError):
            self.clear_sessions()
            self.agent = None
            self.snapshot = None
            raise

    def documents(self):
        library = Path(self.runtime.library_dir).resolve()
        manifest_file = library/'manifest.json'
        if not manifest_file.exists():
            return {'status':'not_imported','documents':[], 'import_report':None, 'snapshot':None}
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        report_path = (library/manifest.get('import_report_path','import_report.json')).resolve()
        if not report_path.is_relative_to(library):
            raise ToolFailure('Import report must stay inside the configured library')
        report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else None
        return {'status':'ready' if manifest.get('documents') else 'no_searchable_documents',
                'documents':manifest.get('documents',[]), 'import_report':report,
                'default_version':manifest.get('default_version'), 'snapshot':manifest.get('import_snapshot')}

    def session(self, session_id):
        session = self.sessions.get(session_id)
        if session is None:
            raise HTTPException(404, 'Unknown session_id')
        return session

    def readiness(self):
        available, required, reason = [], [], None
        try:
            config = getattr(self.runtime.client,'config',{})
            required = [config[k] for k in ('chat_model','embedding_model') if config.get(k)]
            request = getattr(self.runtime.client,'request',None)
            if callable(request):
                tags = request('/api/tags',timeout=3)
                models = tags.get('models')
                if not isinstance(models,list) or not all(
                    isinstance(model,dict) and isinstance(model.get('name'),str) and model['name']
                    for model in models
                ):
                    raise ToolFailure('Ollama /api/tags: invalid model list')
                available = [model['name'] for model in models]
            else:
                available = list(self.runtime.client.identities())
            published = bool(self.documents()['documents'])
            models = bool(required) and set(required) <= set(available)
            loaded = self.agent is not None and getattr(self.runtime,'index',None) is not None
            ready = published and models and loaded
            if not ready:
                reason = 'Initial ingest/index preparation is required' if not loaded else 'Documents or required local models are unavailable'
        except (ToolFailure, OSError, ValueError, KeyError, AttributeError) as exc:
            published, models, loaded, ready = False, False, False, False
            reason = str(exc)
        return {'status':'ready' if ready else 'not_ready', 'documents_published':published,
                'index_loaded':loaded,'models_available':models,'required_models':required,
                'available_models':available,'reason':reason}

    def collections(self):
        index = getattr(self.runtime,'index',None)
        config = getattr(self.runtime.client,'config',{})
        store = getattr(index,'store',None)
        collections = []
        if store is not None:
            listing = getattr(store,'list_collections',None) or getattr(store,'list_snapshots',None)
            if callable(listing):
                values = listing()
                if hasattr(values,'collections'):
                    values = values.collections
                for value in values:
                    if isinstance(value,str):
                        collections.append({'name':value})
                    elif hasattr(value,'model_dump'):
                        collections.append(value.model_dump(mode='json'))
                    else:
                        collections.append(dict(value))
        return {'status':'loaded' if index is not None else 'not_loaded',
                'backend':config.get('vector_backend','numpy_snapshot'),
                'active_snapshot':getattr(index,'snapshot',None), 'collections':collections}

    def close(self):
        with self.lock:
            closer = getattr(self.runtime,'close',None)
            if not callable(closer):
                closer = getattr(getattr(self.runtime,'index',None),'close',None)
            if callable(closer):
                closer()


def create_app(runtime=None, session_dir=ROOT/'runs/chat'):
    state = ServiceState(runtime if runtime is not None else LibraryRuntime(OllamaClient()),session_dir)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        state.close()

    app = FastAPI(title='本地文档问答 · 接口文档', version=SERVICE_VERSION,
        description='面向开发者的调试接口。[返回中文问答首页](/)：选择文档、连续问答，并查看经过原文校验的章节和页码引用。',
        lifespan=lifespan)
    app.state.rag = state
    app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')

    @app.middleware('http')
    async def request_context(request: Request, call_next):
        started = time.monotonic()
        supplied = request.headers.get('x-request-id','')
        request_id = supplied if re.fullmatch(r'[A-Za-z0-9._:-]{1,80}',supplied) else uuid.uuid4().hex
        request.state.request_id = request_id
        state.metrics.begin()
        code = 500
        try:
            try:
                length = int(request.headers.get('content-length','0'))
            except ValueError:
                length = -1
            if length < 0:
                response = JSONResponse(status_code=400, content={'status':'error','error':'Invalid Content-Length','request_id':request_id})
            elif length > MAX_BODY_BYTES:
                response = JSONResponse(status_code=413, content={'status':'error','error':'Body exceeds 1 MiB','request_id':request_id})
            elif request.method in ('POST','PUT','PATCH') and len(await request.body()) > MAX_BODY_BYTES:
                response = JSONResponse(status_code=413, content={'status':'error','error':'Body exceeds 1 MiB','request_id':request_id})
            else:
                response = await call_next(request)
            code = response.status_code
            response.headers['X-Request-ID'] = request_id
            response.headers['Cache-Control'] = 'no-store'
            return response
        finally:
            route = getattr(request.scope.get('route'),'path','<unmatched>')
            state.metrics.finish(route,code,time.monotonic()-started)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse(status_code=exc.status_code,content={'status':'error','error':str(exc.detail),'request_id':request.state.request_id})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Field locations/types are sufficient; avoid copying full PDF questions
        # into generic error messages and access logs.
        details = [{'loc':e['loc'],'type':e['type'],'msg':e['msg']} for e in exc.errors()]
        return JSONResponse(status_code=422,content={'status':'error','error':'Invalid request','details':details,'request_id':request.state.request_id})

    async def unavailable(request: Request, exc):
        return JSONResponse(status_code=503,content={'status':'unavailable','error':str(exc),'request_id':request.state.request_id})
    for exception in (ToolFailure,InvalidOutput,OSError,ValueError,KeyError):
        app.add_exception_handler(exception,unavailable)

    @app.get('/',include_in_schema=False)
    def root():
        return FileResponse(STATIC_DIR/'index.html')

    @app.get('/ui/config',response_model=UiConfigResponse,tags=['界面'],summary='获取当前文档库的使用说明')
    def ui_config(request: Request):
        # Reading the home page must not load vectors or contact the model.
        corpus = isinstance(state.runtime, CorpusRuntime)
        directory = None
        if not corpus:
            directory = str(getattr(state.runtime,'input_dir','inbox'))
        return UiConfigResponse(request_id=request.state.request_id,
            library_kind='corpus' if corpus else 'pdf',
            title='本地文档问答',
            description='选择一份文档，提问并回查原文章节。' if corpus else '导入本机PDF，提问并回查原文章节和页码。',
            source_hint='当前为结构化论文正文，可定位章节和行号，不包含原始PDF物理页码。' if corpus else '当前为本机PDF文档库；引用页码按PDF文件物理页计数，可能与印刷页码不同。扫描件需要先完成OCR。',
            input_directory=directory)

    @app.get('/health/liveness',response_model=LivenessResponse,tags=['health'])
    @app.get('/health',response_model=LivenessResponse,include_in_schema=False)
    def liveness(request: Request):
        return LivenessResponse(request_id=request.state.request_id,runtime_ready=state.agent is not None)

    @app.get('/health/readiness',response_model=ReadinessResponse,tags=['health'],responses={503:{'model':ReadinessResponse}})
    def readiness(request: Request,response: Response):
        result = state.readiness()
        if result['status']!='ready':
            response.status_code=503
        return ReadinessResponse(request_id=request.state.request_id,**result)

    @app.get('/documents',response_model=DocumentsResponse,tags=['documents'])
    def documents(request: Request):
        return DocumentsResponse(request_id=request.state.request_id,**state.documents())

    @app.post('/ingest',response_model=IngestResponse,tags=['documents'],responses={503:{'model':ErrorResponse}})
    @app.post('/import',response_model=IngestResponse,include_in_schema=False)
    def ingest(request: Request,body: EmptyRequest=EmptyRequest()):
        with state.lock:
            _, changed = state.prepare(force_import=True)
            state.clear_sessions()
            return IngestResponse(request_id=request.state.request_id,corpus_refreshed=changed,**state.documents())

    @app.post('/sessions',response_model=SessionResponse,status_code=201,tags=['sessions'])
    def create_session(request: Request,body: EmptyRequest=EmptyRequest()):
        with state.lock:
            _, changed = state.prepare()
            session = ChatSession(state.agent,log_dir=state.session_dir)
            state.sessions[session.session_id]=session
            return SessionResponse(request_id=request.state.request_id,session_id=session.session_id,corpus_refreshed=changed)

    @app.get('/sessions/{session_id}',response_model=SessionHistoryResponse,tags=['sessions'])
    def history(session_id: str,request: Request):
        with state.lock:
            session=state.session(session_id)
            return SessionHistoryResponse(request_id=request.state.request_id,session_id=session_id,history=copy.deepcopy(session.history))

    @app.post('/sessions/{session_id}/clear',response_model=ClearedResponse,tags=['sessions'])
    def clear(session_id: str,request: Request,body: EmptyRequest=EmptyRequest()):
        with state.lock:
            state.session(session_id).clear()
            return ClearedResponse(request_id=request.state.request_id,session_id=session_id)

    @app.post('/sessions/{session_id}/messages',response_model=MessageResponse,tags=['sessions'])
    def message(session_id: str,body: MessageRequest,request: Request,response: Response):
        with state.lock:
            session=state.session(session_id)
            _, changed=state.prepare()
            if body.doc_ids is not None:
                _, error = resolve_document_scope(body.doc_ids,state.documents())
                if error:
                    raise HTTPException(422,error)
            result=session.ask(body.question,body.version,doc_ids=body.doc_ids)
            state.metrics.observe_result(result)
            if result['status']=='unavailable':
                response.status_code=503
            return MessageResponse(**result,request_id=request.state.request_id,corpus_refreshed=changed)

    @app.post('/search',response_model=SearchResponse,tags=['retrieval'])
    def search(body: SearchRequest,request: Request):
        with state.lock:
            index,changed=state.prepare()
            selected_docs, error = resolve_document_scope(body.doc_ids,state.documents())
            if error:
                raise HTTPException(422,error)
            versions,clarification=resolve_scope(body.query,body.version,state.agent.manifest)
            if clarification:
                raise HTTPException(422,clarification)
            hits=index.search(body.query,versions,k=body.k,mode=body.mode,doc_ids=selected_docs)
            return SearchResponse(request_id=request.state.request_id,query=body.query,versions=versions,
                mode=body.mode,doc_ids=selected_docs,hits=hits,snapshot=index.snapshot,corpus_refreshed=changed)

    @app.get('/collections',response_model=CollectionsResponse,tags=['retrieval'])
    def collections(request: Request):
        with state.lock:
            return CollectionsResponse(request_id=request.state.request_id,**state.collections())

    @app.get('/metrics',response_model=MetricsResponse,tags=['observability'])
    def metrics(request: Request):
        return MetricsResponse(request_id=request.state.request_id,**state.metrics.snapshot())

    return app


app=create_app()
