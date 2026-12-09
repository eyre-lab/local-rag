"""Runtime for a prepared Markdown corpus; never ingests evaluation labels."""
import json
from pathlib import Path

from .catalog import Catalog
from .index import build_index, corpus_fingerprints
from .retrieve import Index


class CorpusRuntime:
    def __init__(self, client, corpus_dir, data_dir):
        self.client=client
        self.library_dir=Path(corpus_dir).resolve()
        self.input_dir=self.library_dir
        self.data_dir=Path(data_dir).resolve()
        self.index=None
        self.report=None

    def close(self):
        if self.index is not None:
            self.index.close()
            self.index=None

    def prepare(self, force_import=False):
        if self.index is not None and not force_import:
            if self.index.meta['sources']==corpus_fingerprints(self.library_dir):
                return self.index,False
        self.close()
        rebuilt=False
        try:
            if force_import: raise ValueError('Explicit corpus refresh')
            loaded=Index(self.client,self.data_dir,self.library_dir)
        except (FileNotFoundError,ValueError,KeyError):
            catalog=Catalog(self.data_dir/'catalog.sqlite3')
            job=catalog.begin()
            try:
                meta=build_index(self.client,self.data_dir,self.library_dir,
                                 progress=lambda e:print(json.dumps(e,ensure_ascii=False),flush=True))
                manifest=json.loads((self.library_dir/'manifest.json').read_text(encoding='utf-8'))
                catalog.finish(job,'ready',{'corpus_type':'prepared_markdown'},manifest,meta)
                loaded=Index(self.client,self.data_dir,self.library_dir)
            except Exception as exc:
                catalog.finish(job,'failed',{'error':str(exc)})
                raise
            rebuilt=True
        self.index=loaded
        return loaded,rebuilt

    def coverage(self):
        return {'source_type':'prepared_markdown','pdf_pages':None,'ocr_performed':False}
