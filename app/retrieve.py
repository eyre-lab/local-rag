"""Filtered Qdrant dense search and application-side BM25/RRF retrieval."""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .index import ROOT, INDEX_SCHEMA, corpus_fingerprints, digest, embedding_digest, normalize_vectors


def lexical_tokens(text):
    """Keep identifiers intact; Chinese bigrams need no downloaded tokenizer."""
    text = text.lower()
    words = re.findall(r'[a-z][a-z0-9_@.\-]*|\d+', text)
    # Recover line-wrapped technical identifiers, not ordinary English words.
    compact = re.sub(r'\s+', '', text)
    words.extend(word for word in re.findall(r'[a-z][a-z0-9_@.\-]*', compact)
                 if any(marker in word for marker in ('_', '@', '.')))
    chinese = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', text)
    for run in re.findall(r'[\u3400-\u9fff]+', chinese):
        words.extend(run[i:i+2] for i in range(max(len(run)-1, 0)))
    return words


class Index:
    def __init__(self, client, data_dir: Path = ROOT/'data', corpus_dir: Path = ROOT/'corpus'):
        self.client = client
        self.data_dir, self.corpus_dir = Path(data_dir).resolve(), Path(corpus_dir).resolve()
        self.store = None
        self.config = dict(getattr(client, 'config', {}))
        self.meta = json.loads((self.data_dir/'meta.json').read_text(encoding='utf-8'))
        if self.meta.get('schema') != INDEX_SCHEMA:
            raise ValueError('Index schema changed; rebuild index to migrate the historical snapshot')
        if self.meta['embedding_model'] != client.embedding_model:
            raise ValueError('Embedding model changed; rebuild index')
        current_digest = embedding_digest(client)
        if current_digest is not None and self.meta.get('embedding_digest') != current_digest:
            raise ValueError('Embedding model digest changed; rebuild index')
        if self.meta['sources'] != corpus_fingerprints(self.corpus_dir):
            raise ValueError('Corpus or manifest changed; rebuild index')
        self.chunks = json.loads((self.data_dir/'chunks.json').read_text(encoding='utf-8'))
        self.vectors = np.load(self.data_dir/'vectors.npy', allow_pickle=False)
        if self.vectors.shape != (len(self.chunks), self.meta['dimensions']):
            raise ValueError('Index shape is invalid; rebuild index')
        excluded = ('snapshot', 'vector_store', 'document_embedding_stats')
        snapshot_meta = {k:v for k,v in self.meta.items() if k not in excluded}
        snapshot_data = {'meta':snapshot_meta, 'chunks':self.chunks, 'vectors_sha':digest(self.vectors.tobytes())}
        actual = digest(json.dumps(snapshot_data,ensure_ascii=False,sort_keys=True).encode('utf-8'))
        if actual != self.meta['snapshot']:
            raise ValueError('Index snapshot checksum mismatch; rebuild index')
        self.snapshot = actual
        self.backend = self.meta['vector_backend']
        if self.backend != self.config.get('vector_backend', 'numpy'):
            raise ValueError('Vector backend changed; rebuild index')
        self._by_id = {c['chunk_id']:c for c in self.chunks}
        self._indices = {c['chunk_id']:i for i,c in enumerate(self.chunks)}
        if self.backend == 'qdrant':
            from .vector_store import QdrantStore
            self.store = QdrantStore(self.config)
            try:
                requested = self.store.metadata(self.snapshot)
                persisted = self.meta['vector_store']
                for key in ('backend','collection','path','url','execution_mode','distance'):
                    if requested.get(key) != persisted.get(key):
                        raise ValueError('Qdrant connection configuration changed; rebuild index')
                self.store.validate_snapshot(self.snapshot,self.chunks,self.meta['dimensions'])
            except Exception:
                self.store.close()
                self.store = None
                raise
        self.default_mode = self.config.get('retrieval_mode') or (
            'hybrid' if any(c.get('source_type')=='pdf' for c in self.chunks) else 'dense')
        self.hybrid = self.default_mode != 'dense'
        self.candidate_k = int(self.config.get('candidate_k',self.config.get('retrieval_candidate_k',12)))
        self.rrf_k = int(self.config.get('rrf_k',60))
        if self.candidate_k < 1 or self.rrf_k < 1:
            raise ValueError('candidate_k and rrf_k must be positive')
        self.term_counts = [Counter(lexical_tokens(c['section']+'\n'+c['text'])) for c in self.chunks]
        self.term_lengths = [sum(c.values()) for c in self.term_counts]
        self.term_postings = defaultdict(set)
        self.version_indices = defaultdict(list)
        for i, counts in enumerate(self.term_counts):
            for term in counts:
                self.term_postings[term].add(i)
            self.version_indices[self.chunks[i]['version']].append(i)

    def _dense(self, vector, version, eligible, limit, doc_ids):
        if self.store:
            from .vector_store import chunk_digest
            points = self.store.search(self.snapshot,vector,[version],limit=limit,doc_ids=doc_ids)
            ranked=[]
            for point in points:
                cid, payload = point['chunk_id'],point['payload']
                canonical = self._by_id.get(cid)
                if canonical is None or payload.get('_snapshot') != self.snapshot or payload.get('_chunk_digest') != chunk_digest(canonical):
                    raise ValueError('Qdrant returned metadata outside the verified audit snapshot')
                if canonical['version']!=version or (doc_ids is not None and canonical['doc_id'] not in doc_ids):
                    raise ValueError('Qdrant result violates requested document/version filter')
                ranked.append((self._indices[cid],point['score']))
        else:
            ranked=[(i,float(self.vectors[i]@vector)) for i in eligible]
        ranked.sort(key=lambda item:(-item[1],self.chunks[item[0]]['chunk_id']))
        return ranked[:limit]

    def _bm25(self, query, eligible, limit):
        if not eligible:
            return []
        terms=set(lexical_tokens(query))
        average=sum(self.term_lengths[i] for i in eligible)/len(eligible)
        eligible_set = set(eligible)
        matches={term:self.term_postings.get(term,set()) & eligible_set for term in terms}
        document_frequencies={term:len(indices) for term,indices in matches.items()}
        candidates=set().union(*matches.values()) if matches else set()
        ranked=[]
        for i in candidates:
            score=0.0
            for term in terms:
                frequency=self.term_counts[i][term]
                if frequency:
                    df=document_frequencies[term]
                    idf=math.log(1+(len(eligible)-df+0.5)/(df+0.5))
                    score+=idf*frequency*2.5/(frequency+1.5*(0.25+0.75*self.term_lengths[i]/max(average,1)))
            if score>0:
                ranked.append((i,score))
        ranked.sort(key=lambda item:(-item[1],self.chunks[item[0]]['chunk_id']))
        return ranked[:limit]

    def search(self, query: str, versions: list[str], k: int=5, mode=None, doc_ids=None):
        if k<1:
            raise ValueError('k must be positive')
        mode=mode or self.default_mode
        if mode not in ('dense','hybrid','agent'):
            raise ValueError('retrieval mode must be dense, hybrid or agent')
        if self.meta['sources']!=corpus_fingerprints(self.corpus_dir):
            raise ValueError('Corpus or original PDF changed; reimport and rebuild index')
        if not versions or doc_ids==[]:
            return []
        query_vector=normalize_vectors(self.client.embed([query]))[0]
        if query_vector.shape[0]!=self.meta['dimensions']:
            raise ValueError('Query embedding dimension changed; rebuild index')
        found=[]
        limit=max(self.candidate_k,k)
        for version in dict.fromkeys(versions):
            eligible=[i for i in self.version_indices.get(version,[])
                      if doc_ids is None or self.chunks[i]['doc_id'] in doc_ids]
            if not eligible:
                continue
            dense=self._dense(query_vector,version,eligible,limit,doc_ids)
            sparse=self._bm25(query,eligible,limit) if mode!='dense' else []
            dense_scores=dict(dense); sparse_scores=dict(sparse)
            dense_ranks={i:rank for rank,(i,_) in enumerate(dense,1)}
            sparse_ranks={i:rank for rank,(i,_) in enumerate(sparse,1)}
            if mode=='dense':
                ranked=dense
            else:
                ranked=[(i,(1/(self.rrf_k+dense_ranks[i]) if i in dense_ranks else 0)+
                            (1/(self.rrf_k+sparse_ranks[i]) if i in sparse_ranks else 0))
                        for i in set(dense_ranks)|set(sparse_ranks)]
                ranked.sort(key=lambda item:(-item[1],self.chunks[item[0]]['chunk_id']))
            for i,score in ranked[:k]:
                found.append({**self.chunks[i], 'score':round(score,9),
                              'retrieval_method':('qdrant_' if self.store else 'numpy_')+('dense' if mode=='dense' else 'dense_bm25_rrf'),
                              'dense_rank':dense_ranks.get(i),'sparse_rank':sparse_ranks.get(i),
                              'dense_score':round(dense_scores[i],9) if i in dense_scores else None,
                              'bm25_score':round(sparse_scores.get(i,0),9)})
        return found

    def close(self):
        if self.store:
            self.store.close()
            self.store=None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
