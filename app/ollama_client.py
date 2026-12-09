import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from pydantic import BaseModel, ValidationError
from .settings import load_settings

from .paths import PROJECT_ROOT as ROOT


class ToolFailure(RuntimeError):
    pass


class InvalidOutput(RuntimeError):
    def __init__(self, message, raw_output=None, metrics=None):
        super().__init__(message)
        self.raw_output = raw_output
        self.metrics = metrics


class OllamaClient:
    mode = 'real_ollama'

    def __init__(self, config=None):
        self.config = config or load_settings()
        self.embedding_model = self.config['embedding_model']
        self.chat_model = self.config['chat_model']
        # Do not send localhost traffic through system proxy settings.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.last_document_embedding_stats = []

    def request(self, endpoint, body=None, timeout=None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(self.config['base_url'] + endpoint, data=data,
                                     headers={'Content-Type': 'application/json'})
        try:
            with self.opener.open(req, timeout=timeout or self.config['request_timeout']) as r:
                result = json.load(r)
            if not isinstance(result, dict):
                raise ToolFailure(f'Ollama {endpoint}: 响应顶层不是 JSON object')
            if result.get('error'):
                raise ToolFailure(f'Ollama {endpoint}: {result["error"]}')
            return result
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ToolFailure(f'Ollama {endpoint}: {exc}') from exc

    def embed(self, texts):
        result = self.request('/api/embed', {'model': self.embedding_model, 'input': texts,
                                           'truncate': False, 'keep_alive': '10m'})
        vectors = result.get('embeddings', [])
        if not isinstance(vectors, list) or len(vectors) != len(texts) or not vectors or not all(isinstance(v, list) and v for v in vectors):
            raise ToolFailure('Ollama returned invalid embeddings')
        return vectors

    def embed_documents(self, texts):
        from .embedding_cache import EmbeddingCache
        path = self.config.get('embedding_cache_path')
        if not path:
            return self.embed(texts)
        path = Path(path)
        if not path.is_absolute():
            path = ROOT/path
        identity = self.identities().get(self.embedding_model)
        if not identity:
            raise ToolFailure('Embedding model is not installed')
        result, stats = EmbeddingCache(path).embed(texts, identity['digest'], self.embed)
        self.last_document_embedding_stats.append(stats)
        return result

    def structured(self, schema: type[BaseModel], system, user, timeout):
        output_schema = schema.model_json_schema()
        payload = json.loads(user)
        # Enum-constrain opaque IDs to this request's candidates. Small models
        # can otherwise change one hex digit while copying an ID.
        ids = [c['chunk_id'] for c in payload.get('candidates', payload.get('evidence', []))]
        if ids and schema.__name__ == 'Grade':
            output_schema['properties']['relevant_ids']['items']['enum'] = ids
        if ids and schema.__name__ == 'Selections':
            output_schema['$defs']['Evidence']['properties']['chunk_id']['enum'] = ids
        if ids and schema.__name__ == 'TopicMatch':
            output_schema['properties']['matched_ids']['items']['enum'] = ids
        result = self.request('/api/chat', {
            'model': self.chat_model, 'stream': False, 'format': output_schema,
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
            'options': {k: self.config[k] for k in ('num_ctx', 'num_predict', 'temperature', 'seed')},
            'keep_alive': '10m',
        }, timeout=timeout)
        metrics = {k: result.get(k) for k in (
            'total_duration', 'load_duration', 'prompt_eval_count', 'eval_count', 'done_reason')}
        try:
            parsed = schema.model_validate_json(result['message']['content'])
        except (ValidationError, KeyError, TypeError) as exc:
            raise InvalidOutput(str(exc), result.get('message', {}).get('content'), metrics) from exc
        return parsed, metrics

    def identities(self):
        tags = self.request('/api/tags').get('models')
        if not isinstance(tags, list) or not all(isinstance(m, dict) and all(k in m for k in ('name', 'digest', 'size')) for m in tags):
            raise ToolFailure('Ollama /api/tags: 模型清单结构无效')
        return {m['name']: {'digest': m['digest'], 'size': m['size'], 'details': m.get('details')}
                for m in tags if m['name'] in (self.embedding_model, self.chat_model)}
