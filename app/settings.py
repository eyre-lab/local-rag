"""Validated configuration with explicit environment overrides."""
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .paths import PROJECT_ROOT as ROOT


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    base_url: str = 'http://127.0.0.1:11434'
    chat_model: str = 'qwen2.5:7b-instruct-q4_K_M'
    embedding_model: str = 'bge-m3:567m-fp16'
    num_ctx: int = Field(default=8192, ge=2048, le=32768)
    num_predict: int = Field(default=900, ge=64, le=2048)
    temperature: float = Field(default=0, ge=0, le=2)
    seed: int = 42
    top_k: int = Field(default=5, ge=1, le=12)
    candidate_k: int = Field(default=12, ge=5, le=50)
    max_llm_calls: int = Field(default=7, ge=1, le=7)
    max_rewrites: int = Field(default=1, ge=0, le=1)
    request_timeout: float = Field(default=180, gt=0)
    total_timeout: float = Field(default=300, gt=0)
    evidence_char_budget: int = Field(default=4800, ge=500, le=16000)
    vector_backend: Literal['qdrant', 'numpy'] = 'qdrant'
    qdrant_path: str = 'data/qdrant'
    qdrant_url: str | None = None
    retrieval_mode: Literal['dense', 'hybrid'] = 'hybrid'
    embedding_cache_path: str = 'data/embedding_cache.sqlite3'

    @model_validator(mode='after')
    def context_has_room(self):
        if self.num_ctx - self.num_predict < 1856:
            raise ValueError('num_ctx must reserve at least 1856 tokens beyond num_predict for prompts and evidence')
        return self


def load_settings(path=None):
    path = Path(path or os.environ.get('RAG_CONFIG', ROOT/'config.json'))
    values = json.loads(path.read_text(encoding='utf-8'))
    for key, variable in {'base_url':'OLLAMA_BASE_URL','chat_model':'RAG_CHAT_MODEL',
                          'embedding_model':'RAG_EMBEDDING_MODEL','qdrant_url':'QDRANT_URL',
                          'qdrant_path':'QDRANT_PATH','vector_backend':'RAG_VECTOR_BACKEND'}.items():
        if os.environ.get(variable):
            values[key] = os.environ[variable]
    return Settings.model_validate(values).model_dump()
