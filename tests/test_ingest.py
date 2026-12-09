"""PDF import tests use local temporary fixture files; no model calls or OCR."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import fitz
import pytest

from app.ingest import import_documents, input_fingerprints


def make_pdf(path, pages, toc=None):
    doc = fitz.open()
    for title, body, image_only in pages:
        page = doc.new_page()
        if image_only:
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), 0)
            pix.clear_with(255)
            page.insert_image(page.rect, pixmap=pix)
        else:
            if title:
                page.insert_text((50, 65), title, fontsize=18)
            if body:
                page.insert_textbox(fitz.Rect(50, 90, 540, 700), body, fontsize=11)
    if toc:
        doc.set_toc(toc)
    doc.save(path)
    doc.close()


def read_library(library):
    manifest = json.loads((library / 'manifest.json').read_text(encoding='utf-8'))
    document = manifest['documents'][0]
    source = (library / document['path']).read_text(encoding='utf-8')
    mapping = json.loads((library / document['source_map_path']).read_text(encoding='utf-8'))
    return manifest, document, source, mapping


def test_physical_pages_exact_spans_bounding_boxes_and_source_digest(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    pdf_path = inbox / 'real-manual.PDF'
    make_pdf(pdf_path, [('Retry settings', 'The retry count is five including the first attempt.\nChange it in the service configuration.', False),
                        ('Timeout settings', 'The default request timeout is twenty seconds.\nRestart the worker after updating the setting.', False)])
    report = import_documents(inbox, library)
    assert report['imported_count'] == 1 and report['failed_count'] == 0
    manifest, document, source, mapping = read_library(library)
    assert document['original_sha'] == hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    assert document['extracted_sha'] == hashlib.sha256(source.encode()).hexdigest()
    assert [p['page_number'] for p in mapping['pages']] == [1, 2]
    assert mapping['pages'][1]['section'].endswith('Timeout settings')
    assert mapping['pages'][1]['section_source'] == 'font_heuristic'
    for page in mapping['pages']:
        body = source[page['text_start']:page['text_end']]
        assert body.strip() and '## PDF' not in body
        assert page['indexed'] and not page['requires_ocr']
        for block in page['blocks']:
            assert page['text_start'] <= block['text_start'] < block['text_end'] <= page['text_end']
            assert len(block['bbox']) == 4
            for line in block['lines']:
                assert source[line['text_start']:line['text_end']].strip()
                assert len(line['bbox']) == 4
    assert manifest['input_fingerprints'] == input_fingerprints(inbox)
    repeated = import_documents(inbox, library)
    assert report['snapshot'] == repeated['snapshot']


def test_multiple_sections_on_one_page_and_continuation_inherit_prior_section(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((50, 60), 'Chapter One', fontsize=20)
    p.insert_textbox(fitz.Rect(50, 80, 540, 140), 'Some introductory content about the service. ' * 3, fontsize=11)
    p.insert_text((50, 170), 'Retry Limits', fontsize=15)
    p.insert_textbox(fitz.Rect(50, 190, 540, 340), 'The retry count is five including the first attempt. ' * 5, fontsize=11)
    p = doc.new_page()
    p.insert_textbox(fitz.Rect(50, 60, 540, 140), 'This paragraph continues the retry limits from the previous page. ' * 3, fontsize=11)
    p.insert_text((50, 170), 'Timeout Limits', fontsize=15)
    p.insert_textbox(fitz.Rect(50, 190, 540, 340), 'The timeout should be twenty seconds for each request. ' * 5, fontsize=11)
    doc.set_toc([[1, 'Chapter One', 1]])
    doc.save(inbox / 'sections.pdf')
    doc.close()
    import_documents(inbox, library)
    _, _, source, mapping = read_library(library)
    first, second = mapping['pages']
    assert len(first['sections']) >= 2
    assert second['sections'][0]['section'].endswith('Retry Limits')
    assert source[second['sections'][0]['text_start']:second['sections'][0]['text_end']].startswith('This paragraph')
    assert second['sections'][-1]['section'].endswith('Timeout Limits')


def test_pdf_magic_and_invalid_extension_are_reported_without_silent_acceptance(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    make_pdf(inbox / 'content.bin', [('A manual', 'This is genuine PDF content with enough useful searchable text.', False)])
    (inbox / 'fake.pdf').write_text('not a PDF', encoding='utf-8')
    (inbox / 'broken.pdf').write_bytes(b'%PDF-1.7\nthis PDF is truncated')
    (inbox / 'notes.txt').write_text('plain text is not imported as a PDF', encoding='utf-8')
    report = import_documents(inbox, library)
    statuses = {row['input_path']: row for row in report['files']}
    assert statuses['content.bin']['status'] == 'imported'
    assert '扩展名' in statuses['content.bin']['warnings'][0]
    assert statuses['fake.pdf']['status'] == 'failed'
    assert statuses['broken.pdf']['status'] == 'failed'
    assert statuses['notes.txt']['status'] == 'skipped'
    assert report['imported_count'] == 1 and report['failed_count'] == 2


def test_scanned_pages_are_explicitly_unindexed_and_no_ocr_is_claimed(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    make_pdf(inbox / 'mixed.pdf', [('Retry settings', 'There is useful searchable text on the first physical page.', False),
                                  ('', '', True),
                                  ('Timeout settings', 'The third physical page has a default timeout of twenty seconds.', False)])
    make_pdf(inbox / 'scan.pdf', [('', '', True)])
    report = import_documents(inbox, library)
    rows = {row['input_path']: row for row in report['files']}
    assert rows['mixed.pdf']['status'] == 'imported'
    assert rows['mixed.pdf']['indexed_pages'] == [1, 3]
    assert rows['mixed.pdf']['unindexed_pages'] == rows['mixed.pdf']['requires_ocr_pages'] == [2]
    assert rows['scan.pdf']['status'] == 'requires_ocr'
    assert report['requires_ocr_count'] == 1
    assert report['ocr_performed'] is False
    manifest, _, _, mapping = read_library(library)
    assert len(manifest['documents']) == 1
    assert mapping['pages'][1]['page_number'] == 2
    assert mapping['pages'][1]['indexed'] is False


def test_removed_documents_are_removed_from_manifest_not_original_files(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    path = inbox / 'manual.pdf'
    make_pdf(path, [('A manual', 'The service has a retry limit and request timeout setting.', False)])
    import_documents(inbox, library)
    assert path.is_file()
    path.unlink()
    report = import_documents(inbox, library)
    manifest = json.loads((library / 'manifest.json').read_text(encoding='utf-8'))
    assert report['imported_count'] == 0 and manifest['documents'] == []
    assert list((library / 'generations').iterdir())  # Historical generated snapshots remain reviewable.


def test_source_change_during_import_does_not_publish_a_stale_manifest(tmp_path, monkeypatch):
    import app.ingest as ingest
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    path = inbox / 'manual.pdf'
    make_pdf(path, [('A manual', 'The default retry limit is five including the first attempt.', False)])
    import_documents(inbox, library)
    manifest_before = (library / 'manifest.json').read_bytes()
    original_extract = ingest._extract_pdf
    def changed_source(data, source_path):
        result = original_extract(data, source_path)
        source_path.write_bytes(data + b'\n% changed during import\n')
        return result
    monkeypatch.setattr(ingest, '_extract_pdf', changed_source)
    with pytest.raises(ValueError, match='本轮未发布'):
        import_documents(inbox, library)
    assert (library / 'manifest.json').read_bytes() == manifest_before


def test_symlink_to_outside_import_directory_is_not_read(tmp_path):
    inbox, library = tmp_path / 'inbox', tmp_path / 'library'
    inbox.mkdir()
    outside = tmp_path / 'outside.pdf'
    make_pdf(outside, [('A manual', 'This text is outside the explicitly chosen import directory.', False)])
    link = inbox / 'linked.pdf'
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip('Creating Windows symlinks is not permitted in this environment')
    report = import_documents(inbox, library)
    assert report['files'][0]['status'] == 'failed'
    assert report['source_fingerprints']['linked.pdf'] == 'rejected_path_escape'
    assert report['imported_count'] == 0
