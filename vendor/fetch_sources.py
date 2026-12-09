"""Refresh official source snapshots and their byte-level provenance.

Run from any directory: python vendor/fetch_sources.py
The baseline notebook is pinned. The current tutorial and docs license are
intentionally fetched from the current official documentation on each refresh.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen


BASE = Path(__file__).resolve().parent
COMMIT = "23961cff61a42b52525f3b20b4094d8d2fba1744"
SOURCES = [
    (
        "langgraph_adaptive_rag_local.ipynb",
        f"https://raw.githubusercontent.com/langchain-ai/langgraph/{COMMIT}/docs/docs/tutorials/rag/langgraph_adaptive_rag_local.ipynb",
        COMMIT,
    ),
    (
        "langgraph-LICENSE",
        f"https://raw.githubusercontent.com/langchain-ai/langgraph/{COMMIT}/LICENSE",
        COMMIT,
    ),
    (
        "agentic-rag-current.md",
        "https://docs.langchain.com/oss/python/langgraph/agentic-rag.md",
        None,
    ),
    (
        "langchain-docs-LICENSE",
        "https://raw.githubusercontent.com/langchain-ai/docs/main/LICENSE",
        None,
    ),
]


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    records = []
    for filename, url, revision in SOURCES:
        request = Request(url, headers={"User-Agent": "local-rag-demo-source-audit/1.0"})
        with urlopen(request, timeout=60) as response:
            content = response.read()
            final_url = response.url
        if not content:
            raise RuntimeError(f"Empty source: {url}")
        if filename.endswith(".ipynb"):
            notebook = json.loads(content)
            if not notebook.get("cells"):
                raise RuntimeError("Notebook has no cells")
        if filename.endswith("LICENSE") and b"MIT License" not in content:
            raise RuntimeError(f"Unexpected license: {url}")
        (BASE / filename).write_bytes(content)
        accessed_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        record = {
            "file": filename,
            "url": url,
            "resolved_url": final_url,
            "revision": revision,
            "accessed_at": accessed_at,
            "accessed_date": accessed_at[:10],
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        }
        records.append(record)
        # Persist completed downloads even if a later source cannot be fetched.
        manifest = {
            "timezone": "Asia/Shanghai",
            "baseline_commit": COMMIT,
            "note": "Current tutorial and docs license are snapshots of mutable official URLs; SHA-256 identifies the downloaded bytes.",
            "sources": records,
        }
        (BASE / "sources.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"{filename}: {len(content)} bytes, sha256={record['sha256']}")


if __name__ == "__main__":
    main()
