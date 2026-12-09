"""Incremental document embedding reuse, keyed by exact model digest and text."""
import hashlib
import json
import math
import sqlite3
from pathlib import Path


def valid_vector(vector):
    return (isinstance(vector, list) and bool(vector)
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in vector)
            and any(x != 0 for x in vector))


class EmbeddingCache:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.execute('CREATE TABLE IF NOT EXISTS embeddings (model_digest TEXT, text_sha TEXT, vector TEXT NOT NULL, PRIMARY KEY(model_digest,text_sha))')
            connection.execute('CREATE TABLE IF NOT EXISTS embedding_models (model_digest TEXT PRIMARY KEY, dimensions INTEGER NOT NULL)')

    def embed(self, texts, model_digest, embed_missing):
        hashes = [hashlib.sha256(t.encode('utf-8')).hexdigest() for t in texts]
        known = {}
        with sqlite3.connect(self.path) as connection:
            record = connection.execute('SELECT dimensions FROM embedding_models WHERE model_digest=?', (model_digest,)).fetchone()
            dimensions = record[0] if record else None
            if dimensions is None:
                for row in connection.execute('SELECT vector FROM embeddings WHERE model_digest=?', (model_digest,)):
                    try:
                        old = json.loads(row[0])
                    except (TypeError, ValueError):
                        continue
                    if valid_vector(old):
                        dimensions = len(old)
                        break
            for key in set(hashes):
                row = connection.execute('SELECT vector FROM embeddings WHERE model_digest=? AND text_sha=?', (model_digest,key)).fetchone()
                if row:
                    try:
                        vector = json.loads(row[0])
                    except (TypeError, ValueError):
                        vector = None
                    if valid_vector(vector):
                        if dimensions is not None and len(vector) != dimensions:
                            raise ValueError('Cached embedding dimension differs within one model digest')
                        known[key] = vector
                    else:
                        connection.execute('DELETE FROM embeddings WHERE model_digest=? AND text_sha=?', (model_digest,key))
            missing = list(dict.fromkeys(h for h in hashes if h not in known))
            first = {h:texts[hashes.index(h)] for h in missing}
            if missing:
                vectors = embed_missing([first[h] for h in missing])
                if len(vectors) != len(missing):
                    raise ValueError('Embedding cache received wrong row count')
                if not all(valid_vector(v) for v in vectors) or len({len(v) for v in list(known.values()) + list(vectors)}) > 1:
                    raise ValueError('Embedding cache received nonfinite, zero or inconsistent vectors')
                if dimensions is not None and any(len(v) != dimensions for v in vectors):
                    raise ValueError('Embedding model digest returned different vector dimensions')
                dimensions = dimensions or len(vectors[0])
                for key, vector in zip(missing, vectors):
                    known[key] = vector
                    connection.execute('INSERT OR REPLACE INTO embeddings VALUES(?,?,?)', (model_digest,key,json.dumps(vector,allow_nan=False)))
            if dimensions is not None:
                connection.execute('INSERT OR IGNORE INTO embedding_models VALUES(?,?)', (model_digest,dimensions))
        return [known[h] for h in hashes], {'requested':len(texts),'cache_hits':sum(h not in missing for h in hashes),
                                            'computed_unique':len(missing),'model_digest':model_digest}
