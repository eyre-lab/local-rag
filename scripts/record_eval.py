"""Run real evaluation while sampling whole-GPU usage, save actual measurements."""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parents[1]
samples = []
process = subprocess.Popen([sys.executable, '-u', str(root / 'scripts/evaluate.py')], cwd=root)
while process.poll() is None:
    result = subprocess.run(['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
                            capture_output=True, text=True)
    if result.returncode == 0:
        used, total = map(int, result.stdout.strip().split(','))
        samples.append({'unix_time': time.time(), 'used_mib': used, 'total_mib': total})
    time.sleep(0.5)
report = {'timestamp': datetime.now().astimezone().isoformat(), 'process_exit_code': process.returncode,
          'peak_sampled_gpu_used_mib': max((s['used_mib'] for s in samples), default=None),
          'sample_period_seconds': 0.5, 'samples': samples,
          'note': 'Whole GPU including desktop/other processes; observed sampled maximum, not guaranteed true peak.'}
(root / 'eval/gpu.real.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
raise SystemExit(process.returncode)
