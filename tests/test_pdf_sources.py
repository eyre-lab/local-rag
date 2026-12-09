"""Temporary real-PDF pipeline tests; embeddings/model decisions are fixed fakes.

These tests validate page/span integrity and integration, not model quality.
They do not contact Ollama, run OCR, or create a user-facing PDF artifact.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import fitz
import pytest

from app.graph import Agent, resolve_scope
from app.index import ROOT, build_index, load_chunks, read_source
from app.ingest import import_documents
from app.ollama_client import InvalidOutput, ToolFailure
from app.retrieve import Index
from app.schemas import Grade, Selections, Support
from app.sources import make_citation, validate_existing_citation


class FixedPDFClient:
    """Deterministic ranking/decisions for integrity tests, never real inference."""

    embedding_model = 'fixed-pdf-integration-embedding'
    mode = 'fixed_pdf_integration_fixture'

    def __init__(self):
        self.config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
        self.config['vector_backend'] = 'numpy'
        self.embedding_calls = self.model_calls = 0

    def embed(self, texts):
        self.embedding_calls += 1
        return [[0.1 + float('retry' in t.lower()),
                 0.1 + float('timeout' in t.lower()), 0.1] for t in texts]

    def structured(self, schema, system, user, timeout):
        self.model_calls += 1
        payload = json.loads(user)
        if schema is Grade:
            relevant = [c for c in payload['candidates'] if 'timeout' in c['text'].lower()]
            output = {'relevant_ids': [c['chunk_id'] for c in relevant],
                      'sufficient': bool(relevant), 'missing': '',
                      'reason': 'Fixed test decision; not model inference.'}
        elif schema is Selections:
            chunk = next(c for c in payload['evidence'] if 'timeout' in c['text'].lower())
            output = {'evidence': [{'chunk_id': chunk['chunk_id'], 'quote': chunk['text'].strip()}]}
        elif schema is Support:
            output = {'supported': True, 'reason': 'Fixed test support decision.'}
        else:
            raise AssertionError(f'Unexpected model schema in fixed test: {schema}')
        return schema.model_validate(output), {'fixed_response': True, 'inference_performed': False}


def make_manual(path: Path, scan_middle=False):
    """Build a tiny temporary PDF with a long first page and distinct final page."""
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 60), 'Retry settings', fontsize=20)
        for i in range(28):
            page.insert_text((50, 100 + 18 * i),
                             f'Retry rule {i}: maximum attempts is five including the first attempt.',
                             fontsize=10)
        if scan_middle:
            page = pdf.new_page()
            pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 32, 32), 0)
            pixmap.clear_with(255)
            page.insert_image(page.rect, pixmap=pixmap)
        page = pdf.new_page()
        page.insert_text((50, 60), 'Timeout settings', fontsize=20)
        page.insert_text((50, 100), 'Service v2 timeout is twenty seconds for each request.', fontsize=10)
        page.insert_text((50, 125), 'Restart the worker after changing its timeout configuration.', fontsize=10)
        pdf.set_toc([[1, 'Service reference', 1], [2, 'Retry settings', 1],
                     [2, 'Timeout settings', 3 if scan_middle else 2]])
        pdf.save(path)


def pipeline(tmp_path, scan_middle=False):
    inbox, library, data = (tmp_path / name for name in ('inbox', 'library', 'data'))
    inbox.mkdir()
    original = inbox / 'actual.pdf'
    make_manual(original, scan_middle)
    report = import_documents(inbox, library)
    client = FixedPDFClient()
    meta = build_index(client, data, library)
    index = Index(client, data, library)
    manifest = json.loads((library / 'manifest.json').read_text(encoding='utf-8'))
    document = manifest['documents'][0]
    mapping_path = library / document['source_map_path']
    mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
    return original, library, data, client, index, document, mapping_path, mapping, report, meta


def test_import_index_retrieve_and_cite_preserve_pdf_page_and_exact_body_spans(tmp_path):
    original, library, _, _, index, document, map_path, mapping, _, meta = pipeline(tmp_path)
    assert index.corpus_dir == library
    assert index.snapshot == meta['snapshot']
    assert len(index.chunks) > 2  # Long page was genuinely chunked.
    assert {c['page_number'] for c in index.chunks} == {1, 2}
    raw_sha = hashlib.sha256(original.read_bytes()).hexdigest()
    map_sha = hashlib.sha256(map_path.read_bytes()).hexdigest()
    pages = {p['page_number']: p for p in mapping['pages']}
    for chunk in index.chunks:
        page = pages[chunk['page_number']]
        source = read_source(Path(chunk['source_path']))
        assert page['text_start'] <= chunk['start'] < chunk['end'] <= page['text_end']
        assert source[chunk['start']:chunk['end']] == chunk['text']
        assert '## PDF 第' not in chunk['text']
        assert chunk['source_type'] == 'pdf'
        assert chunk['original_sha'] == raw_sha == document['original_sha']
        assert chunk['source_map_sha'] == map_sha
        assert chunk['source_blocks'] and all(len(b['bbox']) == 4 for b in chunk['source_blocks'])
        citation = make_citation(chunk, chunk['text'].strip())
        assert citation['page_number'] == chunk['page_number']
        assert citation['source_map_sha'] == map_sha
        assert citation['bounding_boxes'] and all(len(b) == 4 for b in citation['bounding_boxes'])
        assert citation['start'] >= page['text_start'] and citation['end'] <= page['text_end']
        assert validate_existing_citation(citation) == citation
    hits = index.search('timeout', ['local'], k=1)
    assert len(hits) == 1 and hits[0]['page_number'] == 2
    assert 'timeout' in hits[0]['text'].lower()


def test_synthetic_page_heading_and_wrong_physical_page_cannot_be_cited(tmp_path):
    _, _, _, _, index, _, _, _, _, _ = pipeline(tmp_path)
    chunk = next(c for c in index.chunks if c['page_number'] == 2)
    with pytest.raises(InvalidOutput):
        make_citation(chunk, '## PDF 第 2 页')
    citation = make_citation(chunk, chunk['text'].strip())
    citation['page_number'] = 1
    with pytest.raises(InvalidOutput, match='物理页'):
        validate_existing_citation(citation)


def test_original_pdf_change_rejects_loaded_and_new_indexes_and_old_citations(tmp_path):
    original, library, data, client, index, _, _, _, _, _ = pipeline(tmp_path)
    citation = make_citation(index.chunks[0], index.chunks[0]['text'].strip())
    # A valid PDF can gain a trailing comment without modifying its text layer;
    # raw source identity must still invalidate the index and citation.
    original.write_bytes(original.read_bytes() + b'\n% source changed after indexing\n')
    with pytest.raises(ValueError, match='Corpus'):
        Index(client, data, library)
    with pytest.raises(ValueError, match='changed'):
        index.search('retry', ['local'])
    with pytest.raises(ToolFailure, match='原PDF已改变'):
        validate_existing_citation(citation)


def test_source_map_tampering_rejects_index_and_citation(tmp_path):
    _, library, data, client, index, _, map_path, mapping, _, _ = pipeline(tmp_path)
    citation = make_citation(index.chunks[0], index.chunks[0]['text'].strip())
    mapping['pages'][0]['blocks'][0]['bbox'][0] += 10
    map_path.write_text(json.dumps(mapping), encoding='utf-8')
    with pytest.raises(ValueError, match='Corpus'):
        Index(client, data, library)
    with pytest.raises(ToolFailure, match='位置映射已改变'):
        validate_existing_citation(citation)


def test_editing_extracted_text_before_rebuild_cannot_change_the_pdf_facts(tmp_path):
    _, library, data, client, _, document, _, _, _, _ = pipeline(tmp_path)
    extracted_path = library / document['path']
    before = extracted_path.read_text(encoding='utf-8')
    after = before.replace('twenty seconds', 'sixty  seconds', 1)
    assert after != before and len(after) == len(before)
    extracted_path.write_text(after, encoding='utf-8')
    # Rebuilding must not bless an edited text snapshot as if those facts came
    # from the unchanged PDF at the old mapped page coordinates.
    with pytest.raises(ValueError):
        build_index(client, data, library)


def test_unindexed_scan_page_does_not_compress_following_physical_page_numbers(tmp_path):
    _, library, _, _, index, _, _, mapping, report, _ = pipeline(tmp_path, scan_middle=True)
    assert report['ocr_performed'] is False
    assert report['files'][0]['unindexed_pages'] == [2]
    assert report['files'][0]['requires_ocr_pages'] == [2]
    assert {c['page_number'] for c in index.chunks} == {1, 3}
    assert mapping['pages'][1]['indexed'] is False
    assert all(c['page_number'] != 2 for c in load_chunks(library))
    chunk = next(c for c in index.chunks if c['page_number'] == 3)
    citation = make_citation(chunk, chunk['text'].strip())
    assert citation['page_number'] == 3 and citation['page_label'] == '3'


def test_agent_uses_loaded_pdf_manifest_and_textual_v2_is_not_library_scope(tmp_path):
    _, library, _, client, index, _, _, _, _, _ = pipeline(tmp_path)
    agent = Agent(index, client)
    assert agent.manifest == json.loads((library / 'manifest.json').read_text(encoding='utf-8'))
    assert resolve_scope('这里有没有 v2 的 timeout 介绍？', None, agent.manifest) == (['local'], '')
    result = agent.ask('v2 的 timeout 是多少？', log_dir=None)
    assert result['status'] == 'answered'
    assert result['versions'] == ['local'] and result['mode'] == 'fixed_pdf_integration_fixture'
    assert result['llm_calls'] == client.model_calls == 3
    assert result['rewrites'] == 0
    assert result['citations'] and all(c['page_number'] == 2 for c in result['citations'])
    assert 'twenty seconds' in result['answer']


def test_pdf_whitespace_only_quote_restores_actual_source_span(tmp_path):
    import re
    from app.ollama_client import InvalidOutput
    _, _, _, _, index, _, _, _, _, _ = pipeline(tmp_path)
    chunk = next(c for c in index.chunks if 'twenty seconds' in c['text'])
    model_quote = re.sub(r'\s+', ' ', chunk['text']).strip()
    citation = make_citation(chunk, model_quote)
    assert citation['quote'] in chunk['text']
    assert citation['quote'].replace('\n', ' ').strip()
    with pytest.raises(InvalidOutput):
        make_citation(chunk, model_quote.replace('twenty', 'sixty'))
