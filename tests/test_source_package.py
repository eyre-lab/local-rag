"""Public archives must not inherit runtime, secret or full-run folders."""
from scripts.package_source import FILES, public_files


def test_public_archive_selects_source_and_attribution_but_no_local_resources(tmp_path):
    for name in FILES:
        target = tmp_path/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('required source metadata', encoding='utf-8')
    candidates = [
        'app/cli.py', 'docs/INTERVIEW_GUIDE.md', 'eval/release/ATTRIBUTION.md',
        'examples/pdf/demo.pdf', 'eval/PUBLIC_RESULTS.json',
        'eval/release/actual-summary.json', 'eval/release/dataset.json', 'eval/v2/dataset.json',
        'eval/release/runs/secret/source/app/cli.py',
        'eval/release/runs/secret/records/answer.json',
        'eval/v2/runs/secret/results.json', 'inbox/personal.pdf',
        '.runtime/model.py', '.venv/secrets.py', 'data/index.json',
        'datasets/qasper/full-text.json', 'runs/question.json',
        '.env', 'scripts/.env.py', 'scripts/secret.key', 'app/debug.log',
        'docs/nested/unreviewed.json',
    ]
    for name in candidates:
        target=tmp_path/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text('test fixture, not private content',encoding='utf-8')
    selected={p.relative_to(tmp_path).as_posix() for p in public_files(tmp_path)}
    assert set(candidates[:5]).issubset(selected)
    assert not set(candidates[5:]) & selected
    assert '.env.example' in selected
