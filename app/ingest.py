"""Import local PDF files into a versioned text library with physical page maps.

Page numbers are one-based PDF file positions, not printed footer numbers. The
map's text ranges refer to LF-normalized generated Markdown; synthetic Markdown
headings are deliberately outside those ranges. Font-based sections are labelled
as heuristics, never presented as authoritative PDF chapter structure.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import uuid

from .index import ROOT, file_digest

EXTRACTION_SCHEMA = 1


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _text(text: str) -> str:
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _line_key(text: str) -> str:
    return re.sub(r'\d+', '#', ' '.join(text.split())).strip()


def _read_pages(pdf):
    pages, sizes, page_line_counts = [], Counter(), Counter()
    for page in pdf:
        blocks = []
        seen = set()
        for block in page.get_text('dict', sort=True)['blocks']:
            if block.get('type') != 0:
                continue
            lines = []
            for line in block.get('lines', []):
                spans = line.get('spans', [])
                value = _text(''.join(span.get('text', '') for span in spans)).rstrip()
                if not value.strip():
                    continue
                size = max((float(span.get('size', 0)) for span in spans), default=0)
                bold = any(int(span.get('flags', 0)) & 16 for span in spans)
                lines.append({'text': value, 'font_size': size, 'bold': bold,
                              'bbox': [round(float(v), 3) for v in line['bbox']]})
                for span in spans:
                    sizes[round(float(span.get('size', 0)) * 2) / 2] += len(span.get('text', '').strip())
                key = _line_key(value)
                if key:
                    seen.add(key)
            if lines:
                blocks.append({'lines': lines, 'bbox': [round(float(v), 3) for v in block['bbox']]})
        page_line_counts.update(seen)
        pages.append({'page_number': page.number + 1, 'page_label': page.get_label() or str(page.number + 1),
                      'width': float(page.rect.width), 'height': float(page.rect.height),
                      'contains_images': bool(page.get_images(full=True)), 'blocks': blocks})
    body_size = sizes.most_common(1)[0][0] if sizes else 10
    repeated = {line for line, count in page_line_counts.items() if count >= max(2, len(pages) // 2)}
    return pages, body_size, repeated


def _heading(line, body_size, repeated):
    text = line['text'].strip()
    if len(text) < 3 or len(text) > 100 or not any(c.isalpha() for c in text):
        return False
    if _line_key(text) in repeated:
        return False
    if re.fullmatch(r'[\d\s\-—/.]+', text):
        return False
    if line['font_size'] >= body_size * 1.13 + 0.3:
        return True
    numbered = re.match(r'^(第[一二三四五六七八九十百0-9]+[章节篇部]|[1-9]\d*(?:\.\d+){0,3}[ .、]\s*\S)', text)
    return bool(numbered and line['bold'] and line['font_size'] >= body_size)


def _outline_entries(pdf):
    entries, stack = [], []
    for level, title, page_number in pdf.get_toc(simple=True):
        title = str(title).strip()
        if not title or not 1 <= page_number <= len(pdf):
            continue
        stack = [(lev, name) for lev, name in stack if lev < level]
        stack.append((level, title))
        entries.append({'page_number': page_number, 'title': title,
                        'section': ' > '.join(name for _, name in stack)})
    return entries


def _extract_pdf(data: bytes, path: Path):
    import fitz

    with fitz.open(stream=data, filetype='pdf') as pdf:
        if pdf.needs_pass:
            raise ValueError('PDF 已加密，需要密码；当前导入不接受加密文档')
        if not len(pdf):
            raise ValueError('PDF 没有页面')
        pages, body_size, repeated = _read_pages(pdf)
        outlines = _outline_entries(pdf)
        heading_sizes = sorted({round(line['font_size'], 2) for page in pages for block in page['blocks']
                                for line in block['lines'] if _heading(line, body_size, repeated)}, reverse=True)
        heading_levels = {size:level for level,size in enumerate(heading_sizes,1)}
        # Keep PDF outline order semantics, including unusual non-monotonic
        # page destinations, without scanning every entry for every text line.
        matching_outlines = {}
        for entry in outlines:
            matching_outlines.setdefault((entry['page_number'],_line_key(entry['title'])),entry)
        destinations = sorted(enumerate(outlines), key=lambda item:(item[1]['page_number'],item[0]))
        active_by_page, position, last_index = {}, 0, -1
        for number in range(1,len(pages)+1):
            while position < len(destinations) and destinations[position][1]['page_number'] <= number:
                last_index = max(last_index,destinations[position][0])
                position += 1
            active_by_page[number] = outlines[last_index] if last_index >= 0 else None
        pieces, maps, cursor = [], [], 0
        font_stack = []
        carried_section = None
        carried_source = 'unknown'
        previous_outline = None

        def append(value):
            nonlocal cursor
            pieces.append(value)
            cursor += len(value)

        append('# ' + path.name.replace('\n', ' ').replace('\r', ' ') + '\n\n')
        for page in pages:
            page_number = page['page_number']
            active_outline = active_by_page[page_number]
            if active_outline:
                outline_title = active_outline['section']
                if outline_title == previous_outline and carried_section:
                    section, section_source = carried_section, carried_source
                else:
                    section, section_source = outline_title, 'outline'
                previous_outline = outline_title
            else:
                section, section_source = carried_section, carried_source
            append(f'## PDF 第 {page_number} 页\n\n')
            page_start = cursor
            page_piece_start = len(pieces)
            mapped_blocks, transitions = [], []
            for block in page['blocks']:
                block_start = cursor
                mapped_lines = []
                for line in block['lines']:
                    start = cursor
                    matching = matching_outlines.get((page_number,_line_key(line['text'])))
                    is_heading = _heading(line, body_size, repeated)
                    if matching:
                        section, section_source = matching['section'], 'outline'
                    elif is_heading:
                        level = heading_levels[round(line['font_size'], 2)]
                        font_stack = [(lev, name) for lev, name in font_stack if lev < level]
                        font_stack.append((level, line['text'].strip()))
                        font_title = ' > '.join(name for _, name in font_stack)
                        if active_outline:
                            outline_title = active_outline['section']
                            section = outline_title if line['text'].strip() in outline_title else outline_title + ' > ' + line['text'].strip()
                        else:
                            section = font_title
                        section_source = 'font_heuristic'
                    if not transitions or transitions[-1]['section'] != section or transitions[-1]['section_source'] != section_source:
                        transitions.append({'text_start': start, 'section': section, 'section_source': section_source})
                    append(line['text'] + '\n')
                    mapped_lines.append({'text_start': start, 'text_end': cursor - 1,
                                         'bbox': line['bbox'], 'section': section,
                                         'section_source': section_source, 'is_heading': bool(matching or is_heading)})
                append('\n')
                mapped_blocks.append({'text_start': block_start, 'text_end': cursor,
                                      'bbox': block['bbox'], 'section': mapped_lines[0]['section'],
                                      'section_source': mapped_lines[0]['section_source'], 'lines': mapped_lines})
            page_end = cursor
            for i, transition in enumerate(transitions):
                transition['text_end'] = transitions[i + 1]['text_start'] if i + 1 < len(transitions) else page_end
            raw_page_text = ''.join(pieces[page_piece_start:])
            meaningful = sum(c.isalnum() for c in raw_page_text)
            has_text = bool(raw_page_text.strip())
            coverage = 'text' if meaningful >= 20 else ('low_text' if has_text else 'no_text')
            requires_ocr = page['contains_images'] and meaningful < 20
            maps.append({k: page[k] for k in ('page_number', 'page_label', 'width', 'height', 'contains_images')}
                        | {'text_start': page_start, 'text_end': page_end,
                           'section': transitions[0]['section'] if transitions else section,
                           'section_source': transitions[0]['section_source'] if transitions else section_source,
                           'sections': transitions, 'blocks': mapped_blocks, 'coverage_status': coverage,
                           'indexed': has_text and not requires_ocr, 'requires_ocr': requires_ocr,
                           'extracted_characters': meaningful})
            carried_section, carried_source = section, section_source
        output = ''.join(pieces)
        engine = {'name': 'PyMuPDF', 'version': fitz.VersionBind, 'schema': EXTRACTION_SCHEMA}
        mapping = {'schema': EXTRACTION_SCHEMA, 'original_path': _display_path(path), 'original_sha': _sha(data),
                   'extracted_sha': _sha(output.encode('utf-8')), 'extraction_engine': engine,
                   'offset_unit': 'Python Unicode characters in LF-normalized generated Markdown',
                   'page_number_kind': 'physical_1_based', 'pages': maps}
        return output, mapping


def input_fingerprints(input_dir: Path) -> dict[str, str]:
    """Fingerprint actual folder contents so additions/removals cannot look current."""
    directory = Path(input_dir).resolve()
    result = {}
    for path in sorted(directory.rglob('*'), key=lambda item: item.as_posix().casefold()):
        if not path.is_file():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(directory):
            result[path.relative_to(directory).as_posix()] = 'rejected_path_escape'
            continue
        result[path.relative_to(directory).as_posix()] = file_digest(path)
    return result


def _atomic_json(path: Path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(_json(data), encoding='utf-8')
    temporary.replace(path)


def import_documents(input_dir: Path = ROOT / 'inbox', library_dir: Path = ROOT / 'library') -> dict:
    """Process a dropped-file folder, publish a complete immutable generation.

    Pure scanned/image-only PDFs are reported as requires_ocr and excluded from
    searchable documents. Mixed PDFs retain extractable pages with honest partial
    coverage. No OCR or image understanding is silently simulated.
    """
    input_dir, library_dir = Path(input_dir).resolve(), Path(library_dir).resolve()
    if not input_dir.is_dir():
        raise FileNotFoundError(f'导入目录不存在：{input_dir}')
    if library_dir == input_dir or library_dir.is_relative_to(input_dir):
        raise ValueError('library_dir 不能位于 input_dir 内，避免导入生成文件')
    initial_fingerprints = input_fingerprints(input_dir)
    documents, generated, entries = [], {}, []
    files = sorted((p for p in input_dir.rglob('*') if p.is_file()), key=lambda item: item.as_posix().casefold())
    for path in files:
        relative = path.relative_to(input_dir).as_posix()
        item = {'input_path': relative, 'original_path': _display_path(path), 'warnings': []}
        if not path.resolve().is_relative_to(input_dir):
            item.update(status='failed', error='文件链接指向导入目录之外，已拒绝')
            entries.append(item)
            continue
        data = path.read_bytes()
        item['original_sha'] = _sha(data)
        has_magic = b'%PDF-' in data[:1024]
        if not has_magic:
            if path.suffix.lower() == '.pdf':
                item.update(status='failed', error='文件名是 PDF，但未检测到有效 PDF 文件头')
            else:
                item.update(status='skipped', reason='当前导入仅支持 PDF，文件内容不是 PDF')
            entries.append(item)
            continue
        if path.suffix.lower() != '.pdf':
            item['warnings'].append('按内容识别为 PDF，文件扩展名不是 .pdf')
        try:
            output, mapping = _extract_pdf(data, path)
            if file_digest(path) != item['original_sha']:
                raise ValueError('导入期间原始 PDF 被修改，请重新导入')
            pages = mapping['pages']
            unindexed_pages = [p['page_number'] for p in pages if not p['indexed']]
            needs_ocr = [p['page_number'] for p in pages if p['requires_ocr']]
            searchable = any(page['indexed'] for page in pages)
            if any(page['contains_images'] for page in pages):
                item['warnings'].append('仅提取文本层；图片和图表内容未被理解')
            if needs_ocr:
                item['warnings'].append('检测到扫描或图片为主的页面，需要 OCR 后重新导入；当前未执行 OCR')
            if not all(page['section_source'] == 'outline' for page in pages if page['indexed']):
                item['warnings'].append('部分章节由字体启发式识别或未识别，不能当作完整 PDF 结构目录')
            item.update(page_count=len(pages), indexed_pages=[p['page_number'] for p in pages if p['indexed']],
                        unindexed_pages=unindexed_pages, requires_ocr_pages=needs_ocr,
                        coverage='partial' if unindexed_pages else 'text_layer_only',
                        pages=[{k: p[k] for k in ('page_number', 'page_label', 'coverage_status', 'indexed', 'requires_ocr')}
                               for p in pages])
            if not searchable:
                item.update(status='requires_ocr' if needs_ocr else 'failed',
                            error='没有可检索文本页，需先完成 OCR 或提供有文本层的 PDF')
                entries.append(item)
                continue
            doc_id = 'pdf-' + _sha(relative.encode('utf-8'))[:16]
            md_name, map_name = doc_id + '.md', doc_id + '.source-map.json'
            generated[md_name] = output
            generated[map_name] = _json(mapping)
            documents.append({'doc_id': doc_id, 'product': 'local-documents', 'version': 'local',
                              'path': md_name, 'source_type': 'pdf', 'original_path': _display_path(path),
                              'original_sha': item['original_sha'], 'source_map_path': map_name,
                              'extraction_engine': mapping['extraction_engine'], 'extracted_sha': mapping['extracted_sha'],
                              'page_count': len(pages), 'coverage': item['coverage'], 'unindexed_pages': unindexed_pages})
            item.update(status='imported', doc_id=doc_id)
        except Exception as exc:
            item.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        entries.append(item)
    final_fingerprints = input_fingerprints(input_dir)
    if initial_fingerprints != final_fingerprints:
        raise ValueError('导入期间目录中文件被添加、移除或修改，本轮未发布；请重新导入')
    static_report = {'schema': EXTRACTION_SCHEMA, 'input_dir': _display_path(input_dir),
                     'source_fingerprints': initial_fingerprints, 'files': entries,
                     'imported_count': sum(e['status'] == 'imported' for e in entries),
                     'failed_count': sum(e['status'] == 'failed' for e in entries),
                     'requires_ocr_count': sum(e['status'] == 'requires_ocr' for e in entries),
                     'skipped_count': sum(e['status'] == 'skipped' for e in entries),
                     'page_number_kind': 'physical_1_based', 'ocr_performed': False}
    snapshot = _sha(_json({'documents': documents, 'report': static_report,
                           'generated': {name: _sha(value.encode('utf-8')) for name, value in generated.items()}}).encode('utf-8'))
    report = static_report | {'snapshot': snapshot, 'imported_at': datetime.now().astimezone().isoformat()}
    generation_path = Path('generations') / snapshot[:24]
    for doc in documents:
        doc['path'] = (generation_path / doc['path']).as_posix()
        doc['source_map_path'] = (generation_path / doc['source_map_path']).as_posix()
    manifest = {'product': 'local-documents', 'default_version': 'local', 'documents': documents,
                'input_dir': _display_path(input_dir), 'input_fingerprints': initial_fingerprints,
                'import_report_path': (generation_path / 'import_report.json').as_posix(),
                'import_snapshot': snapshot, 'ingestion_schema': EXTRACTION_SCHEMA}
    library_dir.mkdir(parents=True, exist_ok=True)
    generations = library_dir / 'generations'
    generations.mkdir(exist_ok=True)
    # Published artifacts must inherit the library's access rights. On Windows
    # Python 3.13, tempfile.mkdtemp() creates a protected owner-only ACL (0700);
    # renaming that directory would keep the desktop user locked out when an
    # automated/sandbox account performed the import.
    staging = (generations / ('.ingest-' + uuid.uuid4().hex)).resolve()
    staging.mkdir(mode=0o777, exist_ok=False)
    target = (library_dir / generation_path).resolve()
    if not staging.is_relative_to(generations.resolve()) or not target.is_relative_to(generations.resolve()):
        raise ValueError('导入生成路径超出 library generations 目录')
    try:
        for name, value in generated.items():
            (staging / name).write_text(value, encoding='utf-8')
        (staging / 'import_report.json').write_text(_json(report), encoding='utf-8')
        if not target.exists():
            staging.rename(target)
        else:
            for name, value in generated.items():
                if (target / name).read_text(encoding='utf-8') != value:
                    raise ValueError('既有导入快照内容不匹配，拒绝覆盖')
        _atomic_json(library_dir / 'import_report.json', report)
        _atomic_json(library_dir / 'manifest.json', manifest)
    finally:
        if staging.exists():
            if not staging.resolve().is_relative_to(generations.resolve()):
                raise ValueError('拒绝清理 generations 以外路径')
            shutil.rmtree(staging)
    return report
