"""Freeze source/config hashes for review; runtime/models and venv excluded."""
import hashlib
import json
import argparse
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--output', default='runs/source-manifest.json')
args = parser.parse_args()
output = Path(args.output)
if not output.is_absolute():
    output = root / output
if not output.resolve().is_relative_to(root.resolve()):
    raise ValueError('Source manifest output must stay inside the project')
paths = []
for folder in ('app', 'corpus', 'scripts', 'tests'):
    paths.extend(p for p in (root / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
paths += [root / p for p in ('config.json', 'requirements.lock.txt', 'eval/cases.json')]
data = {'timestamp': datetime.now().astimezone().isoformat(),
        'files': {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}}
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(data, indent=2), encoding='utf-8')
print(f'Frozen {len(paths)} source/config files')
