"""Small development acceptance run. No held-out benchmark or invented scores."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.graph import Agent
from app.index import ROOT
from app.ollama_client import OllamaClient
from app.retrieve import Index
import numpy as np


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    client = OllamaClient()
    index = Index(client)
    agent = Agent(index, client)
    cases = json.loads((ROOT / 'eval/cases.json').read_text(encoding='utf-8'))
    identities = client.identities()
    results = []
    for case in cases:
        result = agent.ask(case['question'], case['version'], log_dir=ROOT / 'runs/real')
        first_hits = next((e['hits'] for e in result['trace'] if e['node'] == 'retrieval'), [])
        gold = case['gold_sections']
        # Per requested version, each gold section must appear in initial dense top3.
        required = [(v, section) for v in result['versions'] for section in gold]
        found = sum(any(h['version'] == v and section in h['section'] for h in first_hits) for v, section in required)
        result['model_identities'] = identities
        result['case_id'] = case['id']
        (ROOT / 'runs/real' / f"{result['trace_id']}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        row = {**case, 'actual_status': result['status'], 'trace_id': result['trace_id'],
               'status_match': result['status'] == case['expected_status'],
               'term_check': all(term in result['answer'] for term in case['expected_terms']),
               'initial_recall_at_3': found / len(required) if required else None,
               'seconds': result['elapsed_seconds'], 'llm_calls': result['llm_calls'], 'rewrites': result['rewrites']}
        results.append(row)
        print(f"{case['id']}: {result['status']} {result['elapsed_seconds']}s terms={row['term_check']}", flush=True)
        # Persist after each row so an interrupted run remains auditable.
        report = {'kind': 'development_acceptance_not_held_out', 'model_identities': identities,
                  'config': client.config, 'snapshot': index.snapshot, 'results': results}
        (ROOT / 'eval/results.real.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    times = [r['seconds'] for r in results]
    answerable = [r for r in results if r['expected_status'] == 'answered']
    unanswerable = [r for r in results if r['expected_status'] == 'insufficient_evidence']
    report['summary'] = {
        'n': len(results), 'status_matches': sum(r['status_match'] for r in results),
        'keyword_checks_passed': sum(r['term_check'] and r['status_match'] for r in answerable),
        'answerable_n': len(answerable),
        'correct_refusal_n': sum(r['actual_status'] == 'insufficient_evidence' for r in unanswerable),
        'unanswerable_n': len(unanswerable),
        'false_refusal_n': sum(r['actual_status'] == 'insufficient_evidence' for r in answerable),
        'initial_recall_at_3': float(np.mean([r['initial_recall_at_3'] for r in answerable])),
        'p50_seconds': float(np.percentile(times, 50)), 'p95_seconds': float(np.percentile(times, 95)),
        'note': '关键词检查不能代替人工事实核验；没有B0/B1消融，没有封存测试集。'}
    (ROOT / 'eval/results.real.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
