# Development

Use Python 3.11–3.13 and an isolated environment. `python -m pip install -e ".[dev]"` installs source in editable mode; `requirements.lock.txt` captures the exact validated Windows environment. Run `python -m pytest -q` before changes are accepted.

Tests that fix model responses prove control flow, not answer quality. Changes to retrieval, prompts, chunking or context budgets require a real evaluation run with frozen corpus/model/source fingerprints. Do not tune against a reported test split and then describe it as unseen. Add failures to development regression cases, preserving the first result.

Keep source PDFs and personal documents out of commits. Use `corpus/` and the documented synthetic dataset for public reproducibility. Cite upstream code and keep third-party license notices. New PDF ingestion must preserve original-file hashes and physical page mappings. Runtime errors must never masquerade as missing evidence.

Qdrant local persistence is single-process. Use Qdrant server mode for multiple application processes. Server-mode configuration is provided separately; only tested deployments belong in results.
