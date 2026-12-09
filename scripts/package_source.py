"""Build a reviewed public source ZIP; never include local runtime resources.

Patterns below are the complete public allowlist. Full evaluation runs are not
public source artifacts, including their frozen source/corpus subdirectories.
This command writes a local archive and SHA-256 manifest; it never uploads.
"""
from pathlib import Path
import hashlib
import json
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'CONTRIBUTING.md',
    'PUBLICATION.md', 'PUBLICATION.json', 'pyproject.toml',
    'requirements.lock.txt', 'requirements.in', 'config.json',
    'config.qasper.json', 'config.qasper-eval.json',
    '.env.example', '.gitignore', '.dockerignore',
    '开始PDF对话.cmd', '启动论文库API.cmd',
    'Dockerfile', 'compose.yaml', 'MANIFEST.in',
)
PATTERNS = (
    'app/*.py', 'app/static/*.html', 'app/static/*.css', 'app/static/*.js',
    'evaluation/*.py', 'corpus/*.md', 'corpus/*.json', 'tests/*.py',
    'scripts/*.py', 'scripts/*.ps1', 'docs/*.md',
    'vendor/*.md', 'vendor/*.json', 'vendor/*.ipynb', 'vendor/*LICENSE', 'vendor/*.py',
    'examples/*.md', 'examples/pdf/*.pdf',
    'eval/PUBLIC_RESULTS.json', 'eval/v2/gates.json', 'eval/v2/*.md',
    'eval/v2/verification/*.md',
    'eval/release/gates.json', 'eval/release/*.md',
    '.github/workflows/*.yml', '.github/workflows/*.yaml',
)
PRIVATE_PARTS = {
    '.git', '.venv', '.runtime', '__pycache__', '.pytest_cache', '.ruff_cache',
    'runs', 'data', 'datasets', 'inbox', 'library', 'tmp', 'dist', 'build',
    'node_modules',
}
PRIVATE_SUFFIXES = {'.pyc', '.log', '.pid', '.db', '.sqlite', '.sqlite3', '.pem', '.key', '.p12', '.pfx'}


def public_files(root=ROOT):
    """Return only reviewed file classes, rejecting links outside the workspace."""
    root = Path(root).resolve()
    selected = {root / name for name in FILES}
    missing = [str(p.relative_to(root)) for p in selected if not p.is_file()]
    if missing:
        raise FileNotFoundError('Required public deliverables are missing: ' + ', '.join(sorted(missing)))
    for pattern in PATTERNS:
        selected.update(p for p in root.glob(pattern) if p.is_file())
    safe = []
    for path in sorted(selected):
        relative = path.relative_to(root)
        if any(part in PRIVATE_PARTS or part.endswith('.egg-info') for part in relative.parts):
            continue
        if path.suffix.lower() in PRIVATE_SUFFIXES:
            continue
        if path.name.startswith('.env') and relative.as_posix() != '.env.example':
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('Refusing a linked public source path: ' + relative.as_posix())
        safe.append(path)
    return safe


def main():
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    target = ROOT / f'dist/traceable-local-rag-source-{version}.zip'
    files = public_files()
    manifest = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, 'traceable-local-rag/' + path.relative_to(ROOT).as_posix())
        archive.writestr('traceable-local-rag/SOURCE_MANIFEST.json', json.dumps(manifest, indent=2, ensure_ascii=False))
    with zipfile.ZipFile(target) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError('Archive checksum failed: ' + bad)
    print(json.dumps({'archive': str(target), 'files': len(files), 'bytes': target.stat().st_size,
                      'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
