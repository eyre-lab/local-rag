"""Version-filtered Qdrant snapshot storage.

Embedded local mode is persistent and useful for a single-process installation.
It uses Qdrant's local exact search, not a measured server/HNSW deployment. Set
QDRANT_URL (or qdrant_url) to use a separately managed Qdrant server instead.
"""
from __future__ import annotations

import atexit
from dataclasses import dataclass, field
import hashlib
from importlib.metadata import version as package_version
import json
import os
from pathlib import Path
import re
import threading
import uuid

import numpy as np

from .paths import PROJECT_ROOT as ROOT
COLLECTION_PREFIX = 'rag_'
_POOL_LOCK = threading.RLock()
_POOL: dict[tuple, '_Connection'] = {}


def chunk_digest(chunk):
    return hashlib.sha256(json.dumps(chunk, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')).hexdigest()


def point_id(chunk_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'local-document-rag:' + chunk_id))


def collection_name(snapshot):
    if not re.fullmatch(r'[a-f0-9]{64}', snapshot):
        raise ValueError('Snapshot must be a full SHA-256 hex digest')
    return COLLECTION_PREFIX + snapshot[:24]


def connection_config(config=None):
    config = dict(config or {})
    url = os.environ.get('QDRANT_URL') or config.get('qdrant_url')
    path = Path(os.environ.get('QDRANT_PATH') or config.get('qdrant_path') or 'data/qdrant')
    if not path.is_absolute():
        path = ROOT / path
    return {'qdrant_url': url, 'qdrant_path': str(path.resolve())}


@dataclass
class _Connection:
    client: object
    references: int = 0
    lock: threading.RLock = field(default_factory=threading.RLock)


def _close_all():
    with _POOL_LOCK:
        for entry in list(_POOL.values()):
            try:
                entry.client.close()
            except Exception:
                pass
        _POOL.clear()


atexit.register(_close_all)


class QdrantStore:
    """Reference-counted client pool; one local database owner per OS process."""

    def __init__(self, config=None):
        from qdrant_client import QdrantClient

        self.config = connection_config(config)
        self.local = not bool(self.config['qdrant_url'])
        self.key = ('local', self.config['qdrant_path']) if self.local else ('server', self.config['qdrant_url'])
        self._closed = False
        with _POOL_LOCK:
            entry = _POOL.get(self.key)
            if entry is None:
                if self.local:
                    Path(self.config['qdrant_path']).mkdir(parents=True, exist_ok=True)
                    try:
                        client = QdrantClient(path=self.config['qdrant_path'])
                    except RuntimeError as exc:
                        raise ValueError('Qdrant local database is already in use by another process. '
                                         'Use one local application process, or configure QDRANT_URL for server mode.') from exc
                else:
                    client = QdrantClient(url=self.config['qdrant_url'],
                                          api_key=os.environ.get('QDRANT_API_KEY'), timeout=30)
                entry = _Connection(client)
                _POOL[self.key] = entry
            entry.references += 1
            self._entry = entry

    def _check_open(self):
        if self._closed:
            raise ValueError('QdrantStore is closed')

    @staticmethod
    def _payload(snapshot, chunk, vector):
        return {**chunk, '_snapshot': snapshot, '_chunk_digest': chunk_digest(chunk),
                '_vector_digest': hashlib.sha256(np.asarray(vector, dtype=np.float32).tobytes()).hexdigest()}

    def metadata(self, snapshot):
        result = {'backend': 'qdrant', 'collection': collection_name(snapshot),
                  'client_version': package_version('qdrant-client'),
                  'execution_mode': 'embedded_local_exact' if self.local else 'remote_server',
                  'distance': 'Cosine'}
        if self.local:
            result['path'] = self.config['qdrant_path']
        else:
            result['url'] = self.config['qdrant_url']
        return result

    def ensure_snapshot(self, snapshot, chunks, vectors):
        """Publish an immutable collection; retrying an incomplete upload is idempotent."""
        from qdrant_client import models

        self._check_open()
        name = collection_name(snapshot)
        matrix = np.asarray(vectors, dtype=np.float32)
        if matrix.ndim != 2 or matrix.shape[0] != len(chunks) or not len(chunks) or not np.isfinite(matrix).all():
            raise ValueError('Qdrant requires a finite nonempty vector per chunk')
        if len({c['chunk_id'] for c in chunks}) != len(chunks):
            raise ValueError('Duplicate chunk IDs cannot form a snapshot')
        expected = {point_id(c['chunk_id']): self._payload(snapshot, c, vector)
                    for c, vector in zip(chunks, matrix)}
        with self._entry.lock:
            client = self._entry.client
            exists = client.collection_exists(name)
            if not exists:
                client.create_collection(name, vectors_config=models.VectorParams(
                    size=matrix.shape[1], distance=models.Distance.COSINE))
            else:
                self._verify_dimensions(name, matrix.shape[1])
                # Existing immutable points must agree with the candidate
                # snapshot. Partial own uploads may resume; foreign/tampered
                # payloads are not silently blessed or deleted.
                offset = None
                existing_count = 0
                while True:
                    records, offset = client.scroll(name, limit=128, offset=offset,
                                                    with_payload=True, with_vectors=False)
                    for record in records:
                        payload = expected.get(str(record.id))
                        if payload is None or record.payload != payload:
                            raise ValueError('Existing Qdrant snapshot payload differs; refuse to overwrite immutable data')
                        existing_count += 1
                    if offset is None:
                        break
                if existing_count == len(chunks):
                    return self.metadata(snapshot)
            for start in range(0, len(chunks), 128):
                points = [models.PointStruct(id=point_id(c['chunk_id']), vector=matrix[i].tolist(),
                                             payload=expected[point_id(c['chunk_id'])])
                          for i, c in enumerate(chunks[start:start+128], start)]
                client.upsert(name, points=points, wait=True)
            if client.count(name, exact=True).count != len(chunks):
                raise ValueError('Qdrant upload did not publish every point')
        return self.metadata(snapshot)

    def _verify_dimensions(self, name, dimensions):
        info = self._entry.client.get_collection(name)
        params = info.config.params.vectors
        if isinstance(params, dict) or params.size != dimensions or str(params.distance).lower() != 'cosine':
            raise ValueError('Qdrant vector schema changed; rebuild into a new snapshot')

    def validate_snapshot(self, snapshot, chunks, dimensions):
        """Check existence/count/schema; each returned payload is checked against the audit snapshot."""
        self._check_open()
        name = collection_name(snapshot)
        with self._entry.lock:
            client = self._entry.client
            if not client.collection_exists(name):
                raise ValueError('Qdrant snapshot collection is missing; rebuild index')
            self._verify_dimensions(name, dimensions)
            if client.count(name, exact=True).count != len(chunks):
                raise ValueError('Qdrant snapshot point count differs; rebuild index')
            expected = {point_id(c['chunk_id']): chunk_digest(c) for c in chunks}
            records = client.retrieve(name, ids=list(expected), with_payload=True, with_vectors=False)
            if len(records) != len(expected) or any(
                    r.payload.get('_snapshot') != snapshot or
                    r.payload.get('_chunk_digest') != expected.get(str(r.id)) or
                    chunk_digest({k:v for k,v in r.payload.items() if not k.startswith('_')}) != expected.get(str(r.id))
                    for r in records):
                raise ValueError('Qdrant snapshot payload checksum mismatch; refuse corrupted metadata')

    def search(self, snapshot, vector, versions, limit=12, doc_ids=None):
        from qdrant_client import models

        self._check_open()
        if not versions or doc_ids == []:
            return []
        if limit < 1:
            raise ValueError('Qdrant search limit must be positive')
        must = [models.FieldCondition(key='_snapshot', match=models.MatchValue(value=snapshot)),
                models.FieldCondition(key='version', match=models.MatchAny(any=list(dict.fromkeys(versions))))]
        if doc_ids is not None:
            must.append(models.FieldCondition(key='doc_id', match=models.MatchAny(any=list(dict.fromkeys(doc_ids)))))
        with self._entry.lock:
            response = self._entry.client.query_points(
                collection_name=collection_name(snapshot), query=np.asarray(vector,dtype=np.float32).tolist(),
                query_filter=models.Filter(must=must), limit=limit, with_payload=True, with_vectors=False)
            return [{'chunk_id': point.payload['chunk_id'], 'score': float(point.score),
                     'payload': point.payload} for point in response.points]

    def list_snapshots(self):
        self._check_open()
        with self._entry.lock:
            results = []
            for collection in self._entry.client.get_collections().collections:
                if not re.fullmatch(r'rag_[a-f0-9]{24}', collection.name):
                    continue
                records, _ = self._entry.client.scroll(collection.name, limit=1, with_payload=True, with_vectors=False)
                results.append({'collection': collection.name,
                                'snapshot': records[0].payload.get('_snapshot') if records else None,
                                'points': self._entry.client.count(collection.name,exact=True).count})
            return sorted(results,key=lambda r:r['collection'])

    def delete_snapshot(self, snapshot, *, confirm=False):
        """Explicit management action; no automatic deletion of historical collections."""
        self._check_open()
        if not confirm:
            raise ValueError('Deleting an immutable snapshot requires confirm=True')
        with self._entry.lock:
            name = collection_name(snapshot)
            if not self._entry.client.collection_exists(name):
                return False
            records, _ = self._entry.client.scroll(name, limit=1, with_payload=True, with_vectors=False)
            if records and records[0].payload.get('_snapshot') != snapshot:
                raise ValueError('Collection does not belong to the requested snapshot')
            self._entry.client.delete_collection(name)
            return True

    def close(self):
        if self._closed:
            return
        with _POOL_LOCK:
            self._closed = True
            entry = _POOL.get(self.key)
            if entry is self._entry:
                entry.references -= 1
                if entry.references == 0:
                    with entry.lock:
                        entry.client.close()
                    del _POOL[self.key]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def __del__(self):
        if hasattr(self,'_closed'):
            try:
                self.close()
            except Exception:
                pass
