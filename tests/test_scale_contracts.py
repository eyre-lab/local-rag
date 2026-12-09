"""Large-document optimizations preserve spans, ranking and freshness checks.

PDF fixtures and embedding decisions are fixed; these are program contracts,
not GPU throughput measurements or answer-quality evaluation.
"""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

import fitz
import pytest

from app.index import build_index, digest, file_digest, load_chunks, read_source
from app.ingest import import_documents
from app.ollama_client import ToolFailure
from app.retrieve import Index, lexical_tokens
from app.sources import SourceValidationContext, make_citation, validate_existing_citation


class FixedEmbedding:
    embedding_model = 'scale-contract-fixed-vector'
    def embed(self, texts):
        return [[1.0,float(len(t)),0.5] for t in texts]


def pdf_library(tmp_path):
    inbox=tmp_path/'inbox'
    library=tmp_path/'library'
    inbox.mkdir()
    original=inbox/'manual.pdf'
    with fitz.open() as pdf:
        for number in range(3):
            page=pdf.new_page()
            page.insert_text((40,50),f'Chapter {number+1}',fontsize=18)
            for i in range(30):
                page.insert_text((40,90+i*18),
                    f'Rule {number}-{i}: database retry policy requires a restart after changing settings.',fontsize=9)
        pdf.set_toc([[1,f'Chapter {i+1}',i+1] for i in range(3)])
        pdf.save(original)
    import_documents(inbox,library)
    manifest=json.loads((library/'manifest.json').read_text(encoding='utf-8'))
    doc=manifest['documents'][0]
    return library,original,library/doc['source_map_path']


def test_streaming_digest_reads_current_content_even_if_stat_identity_is_restored(tmp_path):
    import os
    path=tmp_path/'large.bin'
    before=b'x'*(3*1024*1024+7)
    path.write_bytes(before)
    stamp=path.stat()
    assert file_digest(path)==hashlib.sha256(before).hexdigest()
    path.write_bytes(b'y'+before[1:])
    os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    assert path.stat().st_size==stamp.st_size
    assert file_digest(path)!=hashlib.sha256(before).hexdigest()


def test_pdf_mapping_is_read_once_while_all_chunk_coordinates_and_ids_are_preserved(tmp_path,monkeypatch):
    library,_,map_path=pdf_library(tmp_path)
    original_read=Path.read_bytes
    reads=[]
    def counted(path):
        if path.resolve()==map_path.resolve(): reads.append(path)
        return original_read(path)
    monkeypatch.setattr(Path,'read_bytes',counted)
    chunks=load_chunks(library)
    assert len(chunks)>6 and len(reads)==1
    expected_map_sha=file_digest(map_path)
    for c in chunks:
        source=read_source(Path(c['source_path']))
        assert source[c['start']:c['end']]==c['text']
        assert c['line_start']==source.count('\n',0,c['start'])+1
        assert c['line_end']==source.count('\n',0,max(c['start'],c['end']-1))+1
        identity=f"{c['doc_id']}:{c['version']}:{c['source_sha']}:{c['start']}:{c['end']}"
        assert c['chunk_id']==digest(identity.encode('utf-8'))[:20]
        assert c['source_map_sha']==expected_map_sha


def test_scoped_quotes_share_map_parse_and_scope_cannot_be_reused_for_a_new_request(tmp_path,monkeypatch):
    library,_,map_path=pdf_library(tmp_path)
    chunks=load_chunks(library)
    original_read=Path.read_bytes
    map_reads=[]
    def counted(path):
        if path.resolve()==map_path.resolve(): map_reads.append(path)
        return original_read(path)
    monkeypatch.setattr(Path,'read_bytes',counted)
    with SourceValidationContext() as context:
        citations=[make_citation(c,c['text'].strip(),context=context) for c in chunks[:3]]
        for citation in citations:
            assert validate_existing_citation(citation,context=context)==citation
    assert len(map_reads)==1
    with pytest.raises(ToolFailure,match='上下文已结束'):
        validate_existing_citation(citations[0],context=context)


def test_mid_batch_document_mutation_fails_context_exit_and_standalone_revalidation(tmp_path):
    library,original,_=pdf_library(tmp_path)
    chunk=load_chunks(library)[0]
    with pytest.raises(ToolFailure,match='复核期间'):
        with SourceValidationContext() as context:
            citation=make_citation(chunk,chunk['text'].strip(),context=context)
            original.write_bytes(original.read_bytes()+b'\n% mutation during quote batch\n')
    with pytest.raises(ToolFailure,match='原PDF已改变'):
        validate_existing_citation(citation)


def _reference_scan(index,query,eligible,limit):
    """Pre-optimization exhaustive BM25 used as a differential reference."""
    terms=set(lexical_tokens(query))
    average=sum(index.term_lengths[i] for i in eligible)/len(eligible)
    df={t:sum(t in index.term_counts[i] for i in eligible) for t in terms}
    ranked=[]
    for i in eligible:
        score=0.0
        for term in terms:
            frequency=index.term_counts[i][term]
            if frequency:
                idf=math.log(1+(len(eligible)-df[term]+0.5)/(df[term]+0.5))
                score+=idf*frequency*2.5/(frequency+1.5*(0.25+0.75*index.term_lengths[i]/max(average,1)))
        if score>0: ranked.append((i,score))
    return sorted(ranked,key=lambda x:(-x[1],index.chunks[x[0]]['chunk_id']))[:limit]


def test_inverted_bm25_is_equivalent_to_exhaustive_scan_under_document_filters(tmp_path):
    corpus=tmp_path/'corpus'
    corpus.mkdir()
    documents=[]
    for version in ('v1','v2'):
        text=f'# Manual {version}\n\n'+''.join(
            f'## Chapter {i}\n\nworker.timeout_seconds retry rule {i%7} '+('数据库配置 '*((i%3)+1))+'\n\n'
            for i in range(35))
        (corpus/f'{version}.md').write_text(text,encoding='utf-8')
        documents.append({'doc_id':version,'version':version,'product':'fixed','path':f'{version}.md'})
    (corpus/'manifest.json').write_text(json.dumps({'documents':documents,'default_version':'v2'}),encoding='utf-8')
    client=FixedEmbedding()
    build_index(client,tmp_path/'index',corpus)
    index=Index(client,tmp_path/'index',corpus)
    for query in ('worker.timeout_seconds 数据库配置','rule 3','absent-unmatched-token','数据库'):
        for eligible in (list(range(len(index.chunks))),index.version_indices['v1'],list(range(0,len(index.chunks),3))):
            assert index._bm25(query,eligible,12)==_reference_scan(index,query,eligible,12)


def test_progress_reports_work_without_changing_the_content_snapshot(tmp_path):
    library,_,_=pdf_library(tmp_path)
    events=[]
    client=FixedEmbedding()
    first=build_index(client,tmp_path/'first',library,progress=events.append)
    second=build_index(client,tmp_path/'second',library)
    assert first['snapshot']==second['snapshot']
    assert events[0]['stage']=='parse' and events[-1]['stage']=='complete'
    complete=events[-1]
    assert complete['completed']==complete['chunks_total']==first['chunk_count']
    assert all(e['seconds']>=0 for e in events)
