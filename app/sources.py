"""Source validation shared by generation and citation-only follow-up turns."""
import hashlib
import json
from pathlib import Path

from .index import ROOT, file_digest
from .ollama_client import InvalidOutput, ToolFailure


def resolve_path(path):
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


class SourceValidationContext:
    """Optional single-operation reuse for multiple quotes from a large PDF.

    Never retain this object across requests. The context manager re-hashes
    every distinct file before completing, so caching parsed source maps does
    not replace content freshness checks with a filesystem-stat assumption.
    Standalone citation calls create a fresh context and still read current
    source bytes, just as before this optimization.
    """
    def __init__(self):
        self._sources = {}
        self._maps = {}
        self._raw_hashes = {}
        self._aliases = {}
        self._closed = False

    def _path(self, path):
        if self._closed:
            raise ToolFailure('来源校验上下文已结束，请为新请求创建新的上下文。')
        alias = Path(path).absolute()
        resolved = alias.resolve()
        if alias in self._aliases and self._aliases[alias] != resolved:
            raise ToolFailure('引用复核期间来源路径发生变化，请重新导入后重试。')
        self._aliases[alias] = resolved
        return resolved

    def source(self, path):
        path = self._path(path)
        if path not in self._sources:
            data = path.read_bytes()
            self._raw_hashes[path] = hashlib.sha256(data).hexdigest()
            text = data.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
            self._sources[path] = (text,hashlib.sha256(text.encode('utf-8')).hexdigest())
        return self._sources[path]

    def original_digest(self, path):
        path = self._path(path)
        if path not in self._raw_hashes:
            self._raw_hashes[path] = file_digest(path)
        return self._raw_hashes[path]

    def mapping(self, path):
        path = self._path(path)
        if path not in self._maps:
            data = path.read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            self._raw_hashes[path] = checksum
            mapping = json.loads(data)
            self._maps[path] = (mapping,checksum,{p['page_number']:p for p in mapping['pages']})
        return self._maps[path]

    def verify_current(self):
        if self._closed:
            raise ToolFailure('来源校验上下文已结束')
        if any(alias.resolve()!=resolved for alias,resolved in self._aliases.items()):
            raise ToolFailure('引用复核期间来源路径发生变化，请重新导入后重试。')
        for path, checksum in self._raw_hashes.items():
            if file_digest(path) != checksum:
                raise ToolFailure('引用复核期间来源文件发生变化，请重新导入后重试。')

    def __enter__(self):
        if self._closed:
            raise ToolFailure('来源校验上下文已结束')
        return self

    def __exit__(self, kind, *_):
        try:
            if kind is None:
                self.verify_current()
        finally:
            self._closed = True


def validate_existing_citation(citation, context=None):
    c = dict(citation)
    context = context or SourceValidationContext()
    try:
        source, source_sha = context.source(resolve_path(c['source_path']))
        if source_sha != c['source_sha']:
            raise ToolFailure('引用原文已改变，请重新导入并建立索引。')
        if source[c['start']:c['end']] != c['quote']:
            raise InvalidOutput('引用与已保存的原文跨度不符')
        if c.get('source_type') == 'pdf':
            original = resolve_path(c['original_path'])
            if context.original_digest(original) != c['original_sha']:
                raise ToolFailure('原PDF已改变，请重新导入并建立索引。')
            map_path = resolve_path(c['source_map_path'])
            mapping, map_sha, pages = context.mapping(map_path)
            if map_sha != c['source_map_sha']:
                raise ToolFailure('PDF位置映射已改变，请重新导入。')
            if mapping.get('extracted_sha') != c['source_sha'] or mapping.get('original_sha') != c['original_sha']:
                raise InvalidOutput('PDF映射与原文件或提取文本摘要不符')
            page = pages.get(c['page_number'])
            if page is None or not (page['text_start'] <= c['start'] < c['end'] <= page['text_end']):
                raise InvalidOutput('引用未落在指定PDF物理页的提取文本中')
        return c
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise ToolFailure(f'无法复核引用来源，请重新导入：{exc}') from exc


def make_citation(chunk, quote, context=None):
    context = context or SourceValidationContext()
    quote = quote.replace('\r\n', '\n').replace('\r', '\n')
    method = 'exact'
    if quote not in chunk['text']:
        if chunk.get('source_type') != 'pdf':
            raise InvalidOutput('引文不是对应片段的逐字子串')
        # PDF wraps lines visually. Permit whitespace differences only, then
        # restore and publish the actual source span; never alter any glyph.
        positions = [i for i, char in enumerate(chunk['text']) if not char.isspace()]
        compact = ''.join(chunk['text'][i] for i in positions)
        needle = ''.join(char for char in quote if not char.isspace())
        offset = compact.find(needle) if len(needle) >= 8 else -1
        if offset < 0 or compact.find(needle, offset + 1) >= 0:
            raise InvalidOutput('PDF引文在仅忽略空白后仍不匹配或位置不唯一')
        quote = chunk['text'][positions[offset]:positions[offset + len(needle) - 1] + 1]
        method = 'pdf_whitespace_only'
    start = chunk['start'] + chunk['text'].index(quote)
    source, _ = context.source(resolve_path(chunk['source_path']))
    citation = {k: chunk[k] for k in ('chunk_id', 'doc_id', 'version', 'section', 'source_path', 'source_sha')}
    citation.update(quote=quote, start=start, end=start + len(quote), line=source.count('\n',0,start)+1)
    citation['quote_match_method'] = method
    if chunk.get('source_type') == 'pdf':
        for key in ('source_type', 'original_path', 'original_sha', 'source_map_path', 'source_map_sha',
                    'page_number', 'page_label', 'section_source', 'page_width', 'page_height'):
            if key in chunk:
                citation[key] = chunk[key]
        # Coordinates are source text block boxes, not a claim of glyph-level precision.
        locations = [line for block in chunk.get('source_blocks', [])
                     for line in block.get('lines', [block])
                     if line['text_start'] < citation['end'] and line['text_end'] > start]
        citation['bounding_boxes'] = [line['bbox'] for line in locations]
        citation['coordinate_unit'] = 'PDF points, origin at top left'
        citation['bbox_precision'] = 'extracted text lines, not individual glyphs'
    return validate_existing_citation(citation,context=context)
