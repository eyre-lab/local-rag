"""Record deterministic branches separately from actual-model evaluation."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.fixtures import FIXTURE_NOTES, run_fixture
from app.index import ROOT

rows = []
for name in FIXTURE_NOTES:
    r = run_fixture(name, ROOT / 'runs/fixtures')
    rows.append({k: r[k] for k in ('trace_id', 'status', 'rewrites', 'llm_calls', 'mode', 'fixture')})
    print(name, r['status'], flush=True)
(ROOT / 'eval/results.fixtures.json').write_text(json.dumps({
    'kind': 'fixed_retrieval_and_fixed_model_returns_control_flow_only', 'results': rows},
    ensure_ascii=False, indent=2), encoding='utf-8')
