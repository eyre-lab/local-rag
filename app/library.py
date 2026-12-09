"""Refresh a dropped-PDF library only when files or extraction/index format change."""
import json
from pathlib import Path

from .index import ROOT, build_index, corpus_fingerprints
from .catalog import Catalog
from .ingest import EXTRACTION_SCHEMA, import_documents, input_fingerprints
from .ollama_client import ToolFailure
from .retrieve import Index


class LibraryRuntime:
    def __init__(self, client, input_dir=ROOT/'inbox', library_dir=ROOT/'library', data_dir=ROOT/'data/library'):
        self.client = client
        self.input_dir = Path(input_dir).resolve()
        self.library_dir = Path(library_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.index = None
        self.report = None

    def close(self):
        if self.index is not None:
            close = getattr(self.index, 'close', None)
            if callable(close):
                close()
            self.index = None

    def prepare(self, force_import=False):
        self.input_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = self.library_dir/'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else None
        fingerprints = input_fingerprints(self.input_dir)
        refresh = (force_import or manifest is None or manifest.get('input_fingerprints') != fingerprints
                   or manifest.get('ingestion_schema') != EXTRACTION_SCHEMA)
        if refresh:
            self.report = import_documents(self.input_dir, self.library_dir)
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        else:
            self.report = json.loads((self.library_dir/manifest['import_report_path']).read_text(encoding='utf-8'))
        if not manifest['documents']:
            self.close()
            raise ToolFailure('收件目录没有可检索的PDF文本。请放入有文本层的PDF；扫描页需先OCR。查看 library/import_report.json。')
        if not refresh and self.index is not None:
            if self.index.meta.get('sources') == corpus_fingerprints(self.library_dir):
                return self.index, False
            self.close()
        catalog = Catalog(self.library_dir/'catalog.sqlite3')
        job = catalog.begin()
        try:
            try:
                if refresh:
                    self.close()
                    raise ValueError('Input documents refreshed')
                loaded = Index(self.client, self.data_dir, self.library_dir)
            except (FileNotFoundError, ValueError, KeyError):
                build_index(self.client, self.data_dir, self.library_dir)
                loaded = Index(self.client, self.data_dir, self.library_dir)
                refresh = True
            catalog.finish(job, 'ready', {'rebuilt':refresh,'documents':len(manifest['documents']),
                            'embedding_cache':getattr(self.client,'last_document_embedding_stats',[])}, manifest, loaded.meta)
        except Exception as exc:
            catalog.finish(job,'failed',{'error':str(exc)})
            raise
        self.index = loaded
        return loaded, refresh

    def coverage(self):
        r = self.report or {}
        return {'imported_files': r.get('imported_count', 0), 'failed_files': r.get('failed_count', 0),
                'requires_ocr_files': r.get('requires_ocr_count', 0),
                'unindexed_pages': [{'file': f['input_path'], 'pages': f.get('unindexed_pages', [])}
                                    for f in r.get('files', []) if f.get('unindexed_pages')]}
