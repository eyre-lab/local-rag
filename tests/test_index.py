import json
from pathlib import Path

import numpy as np
import pytest

from app.index import build_index, load_chunks, read_source
from app.retrieve import Index


class FakeEmbed:
    embedding_model = "test-fixed-embedding"

    def embed(self, texts):
        return [[float("重试" in t) + 0.1, float("超时" in t) + 0.1, 0.1] for t in texts]


def corpus(tmp_path, body=None):
    directory = tmp_path / "corpus"
    directory.mkdir()
    docs = []
    for version in ("v1", "v2"):
        text = body or f"# 手册 {version}\n\n## 重试\n\n重试次数为 {3 if version == 'v1' else 5}。\n\n## 超时\n\n超时30秒。\n"
        (directory / f"{version}.md").write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
        docs.append({"doc_id": f"manual-{version}", "product": "test", "version": version, "path": f"{version}.md"})
    (directory / "manifest.json").write_text(json.dumps({"product": "test", "default_version": "v2", "documents": docs}), encoding="utf-8")
    return directory


def test_exact_normalized_spans_and_stable_ids(tmp_path):
    directory = corpus(tmp_path)
    chunks = load_chunks(directory)
    assert chunks == load_chunks(directory)
    for chunk in chunks:
        source = read_source(Path(chunk["source_path"]))
        assert source[chunk["start"]:chunk["end"]] == chunk["text"]
        assert "\r" not in chunk["text"]
        assert chunk["line_start"] == source[:chunk["start"]].count("\n") + 1


def test_fence_is_atomic_and_hash_is_not_a_heading(tmp_path):
    code = "```python\n# code heading\nprint(1)\n```\n"
    directory = corpus(tmp_path, "# 手册\n\n## 示例\n\n" + "段落。" * 20 + "\n\n" + code + "\n后文。\n")
    chunks = load_chunks(directory, max_chars=100)
    holders = [c for c in chunks if "print(1)" in c["text"]]
    assert len(holders) == 2
    assert all(code in c["text"] and "code heading" not in c["section"] for c in holders)
    assert all(len(c["text"]) <= 100 for c in chunks)


def test_oversized_or_unclosed_fence_is_rejected(tmp_path):
    directory = corpus(tmp_path, "# 手册\n\n```\n" + "x" * 110 + "\n```\n")
    with pytest.raises(ValueError, match="exceeds"):
        load_chunks(directory, max_chars=100)
    (directory / "v1.md").write_text("# 手册\n```\n未闭合\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unclosed"):
        load_chunks(directory)


def test_filter_before_ranking_and_normalized_matrix(tmp_path):
    directory = corpus(tmp_path)
    client = FakeEmbed()
    data = tmp_path / "data"
    meta = build_index(client, data, directory)
    index = Index(client, data, directory)
    assert index.snapshot == meta["snapshot"]
    assert np.allclose(np.linalg.norm(index.vectors, axis=1), 1)
    results = index.search("重试", ["v2"], k=2)
    assert results and all(c["version"] == "v2" for c in results)
    assert "重试" in results[0]["section"]
    both = index.search("重试", ["v1", "v2"], k=1)
    assert [c["version"] for c in both] == ["v1", "v2"]


def test_stale_corpus_model_and_tampering_rejected(tmp_path):
    directory = corpus(tmp_path)
    client = FakeEmbed()
    data = tmp_path / "data"
    build_index(client, data, directory)
    client.embedding_model = "changed"
    with pytest.raises(ValueError, match="model changed"):
        Index(client, data, directory)
    client.embedding_model = "test-fixed-embedding"
    chunks_path = data / "chunks.json"
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    chunks[0]["text"] += "tamper"
    chunks_path.write_text(json.dumps(chunks), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        Index(client, data, directory)
    build_index(client, data, directory)
    with (directory / "v1.md").open("a", encoding="utf-8") as stream:
        stream.write("changed")
    with pytest.raises(ValueError, match="Corpus"):
        Index(client, data, directory)


def test_same_tag_with_changed_digest_requires_rebuild(tmp_path):
    class IdentifiedEmbed(FakeEmbed):
        digest = "sha256:original-weights"

        def identities(self):
            return {self.embedding_model: {"digest": self.digest, "size": 123}}

    directory = corpus(tmp_path)
    client = IdentifiedEmbed()
    data = tmp_path / "data"
    meta = build_index(client, data, directory)
    assert meta["embedding_digest"] == "sha256:original-weights"
    Index(client, data, directory)
    client.digest = "sha256:replacement-weights-same-tag"
    with pytest.raises(ValueError, match="digest changed"):
        Index(client, data, directory)


def test_digest_changing_during_build_is_rejected(tmp_path):
    class ReplacedDuringEmbed(FakeEmbed):
        digest = "before"

        def identities(self):
            return {self.embedding_model: {"digest": self.digest}}

        def embed(self, texts):
            self.digest = "after"
            return super().embed(texts)

    directory = corpus(tmp_path)
    with pytest.raises(ValueError, match="digest changed during indexing"):
        build_index(ReplacedDuringEmbed(), tmp_path / "data", directory)
