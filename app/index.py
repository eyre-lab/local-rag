"""Markdown ingestion with exact spans in LF-normalized source text.

The initial demo uses a 1,000 *character* budget, not a tokenizer estimate.
Small sections remain whole; larger sections split at paragraph/fence boundaries.
Chunks do not overlap. Oversized fenced code blocks fail explicitly.
"""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left
from pathlib import Path
import time

import numpy as np

from .paths import PROJECT_ROOT as ROOT
MAX_CHARS = 1000
INDEX_SCHEMA = 2


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    """Hash current bytes with bounded memory; no cross-request freshness cache."""
    checksum = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def read_source(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def _fence(line: str):
    return re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\n"))


def _closes(line: str, marker: str) -> bool:
    return bool(re.match(r"^ {0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}\s*$", line))


def _sections(text: str):
    """Yield (start, end, heading path); code-contained # is never a heading."""
    boundaries = []
    headings: list[tuple[int, str]] = []
    marker = None
    offset = 0
    for line in text.splitlines(keepends=True):
        fence = _fence(line)
        if marker:
            if _closes(line, marker):
                marker = None
        elif fence:
            marker = fence.group(1)
        else:
            header = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line.rstrip("\n"))
            if header:
                level, title = len(header.group(1)), header.group(2)
                headings = [(lev, name) for lev, name in headings if lev < level]
                headings.append((level, title))
                boundaries.append((offset, " > ".join(name for _, name in headings)))
        offset += len(line)
    if marker:
        raise ValueError("Unclosed Markdown code fence")
    if not boundaries or boundaries[0][0] != 0:
        boundaries.insert(0, (0, "前言"))
    for i, (start, section) in enumerate(boundaries):
        end = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(text)
        if text[start:end].strip():
            yield start, end, section


def _units(text: str, start: int, end: int):
    """Paragraphs and entire fenced code blocks as contiguous exact spans."""
    unit_start, offset, marker = start, start, None
    for line in text[start:end].splitlines(keepends=True):
        fence = _fence(line)
        if marker:
            offset += len(line)
            if _closes(line, marker):
                yield unit_start, offset, True
                unit_start, marker = offset, None
            continue
        if fence:
            if offset > unit_start:
                yield unit_start, offset, False
            unit_start, marker = offset, fence.group(1)
        offset += len(line)
        if not marker and not line.strip():
            yield unit_start, offset, False
            unit_start = offset
    if offset > unit_start:
        yield unit_start, offset, bool(marker)


def _chunk_spans(text: str, start: int, end: int, max_chars: int):
    if end - start <= max_chars:
        yield start, end
        return
    pending_start, pending_end = start, start
    for unit_start, unit_end, is_code in _units(text, start, end):
        if is_code and unit_end - unit_start > max_chars:
            raise ValueError(f"Code fence at character {unit_start} exceeds {max_chars} character budget")
        if unit_end - pending_start > max_chars and pending_end > pending_start:
            yield pending_start, pending_end
            pending_start = unit_start
        while unit_end - pending_start > max_chars:
            # Only an oversized ordinary paragraph reaches this branch.
            cut = pending_start + max_chars
            newline = text.rfind("\n", pending_start + max_chars // 2, cut)
            if newline >= 0:
                cut = newline + 1
            yield pending_start, cut
            pending_start = cut
        pending_end = unit_end
    if pending_end > pending_start:
        yield pending_start, pending_end


def corpus_fingerprints(corpus_dir: Path) -> dict[str, str]:
    manifest_path = corpus_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    paths = [manifest_path] + [corpus_dir / d["path"] for d in manifest["documents"]]
    fingerprints = {str(p.relative_to(corpus_dir)).replace("\\", "/"): file_digest(p) for p in paths}
    if manifest.get('import_report_path'):
        report_path = (corpus_dir / manifest['import_report_path']).resolve()
        if not report_path.is_relative_to(corpus_dir.resolve()):
            raise ValueError('Import report must stay in corpus directory')
        fingerprints['import_report'] = file_digest(report_path)
    for d in manifest['documents']:
        if d.get('source_type') == 'pdf':
            mapping = (corpus_dir / d['source_map_path']).resolve()
            if not mapping.is_relative_to(corpus_dir.resolve()):
                raise ValueError('Source map must stay in corpus directory')
            original = Path(d['original_path'])
            if not original.is_absolute():
                original = ROOT / original
            fingerprints['map:' + d['doc_id']] = file_digest(mapping)
            fingerprints['original:' + d['doc_id']] = file_digest(original)
    return fingerprints


def _display_path(path):
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def load_chunks(corpus_dir: Path = ROOT / "corpus", max_chars: int = MAX_CHARS) -> list[dict]:
    corpus_dir = Path(corpus_dir).resolve()
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    manifest = json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    chunks = []
    for document in manifest["documents"]:
        path = (corpus_dir / document["path"]).resolve()
        if not path.is_relative_to(corpus_dir):
            raise ValueError("Document path must stay inside corpus directory")
        source = read_source(path)
        source_sha = digest(source.encode("utf-8"))
        # Equivalent to source.count('\n', 0, offset), without rescanning the
        # entire document prefix for every chunk in a multi-thousand-page PDF.
        newline_offsets = [match.start() for match in re.finditer('\n', source)]
        try:
            source_path = path.relative_to(ROOT).as_posix()
        except ValueError:
            source_path = path.as_posix()
        regions = list(_sections(source)) if document.get('source_type') != 'pdf' else []
        pdf_regions = []
        if document.get('source_type') == 'pdf':
            map_path = (corpus_dir / document['source_map_path']).resolve()
            if not map_path.is_relative_to(corpus_dir):
                raise ValueError('Source map must stay in corpus directory')
            map_bytes = map_path.read_bytes()
            source_map_sha = digest(map_bytes)
            mapping = json.loads(map_bytes)
            if source_sha != document.get('extracted_sha') or source_sha != mapping.get('extracted_sha'):
                raise ValueError('Extracted PDF text checksum changed; reimport original PDF')
            if mapping.get('original_sha') != document['original_sha']:
                raise ValueError('PDF mapping original checksum mismatch; reimport')
            original = Path(document['original_path'])
            if not original.is_absolute():
                original = ROOT / original
            if file_digest(original) != document['original_sha']:
                raise ValueError('Original PDF changed; reimport documents')
            for page in mapping['pages']:
                if not page.get('indexed', True) or page['text_end'] <= page['text_start']:
                    continue
                for section in page.get('sections') or [page]:
                    lo = max(page['text_start'], section['text_start'])
                    hi = min(page['text_end'], section['text_end'])
                    if hi > lo:
                        pdf_regions.append((lo, hi, section.get('section') or '未识别章节', page, section))
            regions = [(lo, hi, title) for lo, hi, title, _, _ in pdf_regions]
        for region_number, (section_start, section_end, section) in enumerate(regions):
            for start, end in _chunk_spans(source, section_start, section_end, max_chars):
                text = source[start:end]
                if not text.strip():
                    continue
                identity = f"{document['doc_id']}:{document['version']}:{source_sha}:{start}:{end}"
                chunk = {
                    "chunk_id": digest(identity.encode("utf-8"))[:20],
                    "doc_id": document["doc_id"], "product": document["product"],
                    "version": document["version"], "source_path": source_path,
                    "source_sha": source_sha, "section": section,
                    "start": start, "end": end, "text": text,
                    "line_start": bisect_left(newline_offsets, start) + 1,
                    "line_end": bisect_left(newline_offsets, max(start, end - 1)) + 1,
                }
                if document.get('source_type') == 'pdf':
                    _, _, _, page, location = pdf_regions[region_number]
                    chunk.update(source_type='pdf', original_path=_display_path(original),
                        original_sha=document['original_sha'], source_map_path=_display_path(map_path),
                        source_map_sha=source_map_sha, page_number=page['page_number'],
                        page_label=page.get('page_label'), section_source=location.get('section_source', page.get('section_source','unknown')),
                        page_width=page.get('width'), page_height=page.get('height'),
                        source_blocks=[b for b in page.get('blocks', []) if b['text_start'] < end and b['text_end'] > start])
                chunks.append(chunk)
    if not chunks:
        raise ValueError("Corpus contains no non-empty Markdown chunks")
    return chunks


def normalize_vectors(vectors) -> np.ndarray:
    matrix = np.asarray(vectors, dtype=np.float32)
    if matrix.ndim != 2 or not matrix.shape[0] or not matrix.shape[1] or not np.isfinite(matrix).all():
        raise ValueError("Embeddings must be a non-empty finite matrix")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if np.any(norms <= 0):
        raise ValueError("Embedding contains a zero vector")
    return matrix / norms


def embedding_digest(client) -> str | None:
    """Resolve the local model identity when supported; test fakes need no server."""
    identities = getattr(client, "identities", None)
    if not callable(identities):
        return None
    identity = identities().get(client.embedding_model)
    if not isinstance(identity, dict) or not isinstance(identity.get("digest"), str) or not identity["digest"]:
        raise ValueError("Embedding model identity is missing; check local model installation")
    return identity["digest"]


def build_index(client, out_dir: Path = ROOT / "data", corpus_dir: Path = ROOT / "corpus", progress=None) -> dict:
    """Build an immutable index; optional progress events never enter its hash.

    ``progress`` receives JSON-serializable dictionaries. It is deliberately
    opt-in so CLI JSON output and fixed tests retain their original contract.
    """
    started = time.monotonic()
    def report(stage, completed=0, chunks_total=None):
        if progress is not None:
            progress({'stage':stage, 'completed':completed, 'chunks_total':chunks_total,
                      'seconds':round(time.monotonic()-started,3)})
    corpus_dir, out_dir = Path(corpus_dir).resolve(), Path(out_dir).resolve()
    report('parse')
    chunks = load_chunks(corpus_dir)
    report('parsed', chunks_total=len(chunks))
    model_digest = embedding_digest(client)
    sources_before = corpus_fingerprints(corpus_dir)
    # Bound embedding batches for folders containing several long PDFs.
    raw_vectors = []
    embed_documents = getattr(client, 'embed_documents', client.embed)
    for first in range(0, len(chunks), 24):
        raw_vectors.extend(embed_documents([c['text'] for c in chunks[first:first + 24]]))
        report('embedding', min(first+24,len(chunks)), len(chunks))
    vectors = normalize_vectors(raw_vectors)
    if vectors.shape[0] != len(chunks):
        raise ValueError("Embedding row count differs from chunk count")
    if embedding_digest(client) != model_digest:
        raise ValueError("Embedding model digest changed during indexing; rebuild index")
    sources = corpus_fingerprints(corpus_dir)
    if sources_before != sources:
        raise ValueError('Corpus changed while indexing; reimport and rebuild')
    config = getattr(client, 'config', {})
    backend = config.get('vector_backend', 'numpy')
    if backend not in ('qdrant', 'numpy'):
        raise ValueError('vector_backend must be qdrant or numpy')
    meta = {
        "schema": INDEX_SCHEMA, "embedding_model": client.embedding_model, "embedding_digest": model_digest,
        "sources": sources, "chunk_count": len(chunks), "dimensions": vectors.shape[1],
        "max_chars": MAX_CHARS, "overlap_chars": 0,
        "vector_backend": backend,
        "normalization": "UTF-8, BOM removed, CRLF/CR -> LF; spans are Python characters",
    }
    snapshot_data = {"meta": meta, "chunks": chunks, "vectors_sha": digest(vectors.tobytes())}
    meta["snapshot"] = digest(json.dumps(snapshot_data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    if backend == 'qdrant':
        from .vector_store import QdrantStore
        report('persist_vectors', len(chunks), len(chunks))
        with QdrantStore(config) as store:
            meta['vector_store'] = store.ensure_snapshot(meta['snapshot'], chunks, vectors)
    else:
        meta['vector_store'] = {'backend':'numpy','execution_mode':'audit_compatibility_exact'}
    stats = getattr(client, 'last_document_embedding_stats', None)
    if stats:
        # Operational counters are not part of the immutable content snapshot.
        meta['document_embedding_stats'] = json.loads(json.dumps(stats))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    np.save(out_dir / "vectors.npy", vectors, allow_pickle=False)
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    report('complete', len(chunks), len(chunks))
    return meta
