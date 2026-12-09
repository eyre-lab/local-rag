"""Record real cold/warm latency, streaming first-content time, GPU samples."""
import ctypes
import json
import platform
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.index import ROOT
from app.ollama_client import OllamaClient


def command(args):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace').stdout.strip()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    client = OllamaClient()
    samples, stop = [], threading.Event()
    def sampler():
        while not stop.is_set():
            samples.append({'time': time.time(), 'csv': command(['nvidia-smi',
                '--query-gpu=name,memory.total,memory.used,memory.free,driver_version', '--format=csv,noheader,nounits'])})
            stop.wait(0.5)
    report = {'timestamp': datetime.now().astimezone().isoformat(), 'os': platform.platform(),
              'python': sys.version, 'python_executable': sys.executable,
              'git': command(['git', '--version']),
              'ollama': command([str(ROOT / '.runtime/ollama/ollama.exe'), '--version']),
              'identities': client.identities(), 'config': client.config,
              'cim_note': 'CIM access denied in sandbox; OS verified using registry and RuntimeInformation.',
              'streaming_smoke': []}
    if sys.platform == 'win32':
        import struct
        memory = ctypes.create_string_buffer(64)
        ctypes.c_ulong.from_buffer(memory).value = 64
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(memory):
            report['ram_total_bytes'] = struct.unpack_from('Q', memory, 8)[0]
    thread = threading.Thread(target=sampler, daemon=True)
    thread.start()
    try:
        # Explicit unload before cold measurement.
        client.request('/api/generate', {'model': client.chat_model, 'keep_alive': 0})
        for label in ['cold_after_unload', 'warm']:
            body = {'model': client.chat_model, 'messages': [{'role': 'user', 'content': '请只回复：本地模型已就绪'}],
                    'stream': True, 'keep_alive': '10m',
                    'options': {'num_ctx': client.config['num_ctx'], 'num_predict': 80, 'temperature': 0, 'seed': 42}}
            req = urllib.request.Request(client.config['base_url'] + '/api/chat',
                data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
            began, first, content, final = time.monotonic(), None, '', {}
            with client.opener.open(req, timeout=180) as response:
                for line in response:
                    event = json.loads(line)
                    token = event.get('message', {}).get('content', '')
                    if token and first is None:
                        first = time.monotonic() - began
                    content += token
                    if event.get('done'):
                        final = event
            report['streaming_smoke'].append({'label': label, 'content': content,
                'first_content_seconds': first, 'total_seconds': time.monotonic()-began,
                'metrics': {k: final.get(k) for k in ['load_duration', 'prompt_eval_count', 'eval_count', 'done_reason']}})
            print(label, content, flush=True)
        t = time.monotonic()
        embedding = client.embed(['本地技术手册的重试配置'])
        report['embedding_smoke'] = {'dimensions': len(embedding[0]), 'seconds': time.monotonic()-t}
        report['resident_models'] = client.request('/api/ps')
    finally:
        stop.set()
        thread.join()
        report['gpu_samples'] = samples
        report['sample_period_seconds'] = 0.5
        report['peak_sampled_gpu_used_mib'] = max(int(s['csv'].split(',')[2]) for s in samples if s['csv'])
        report['peak_note'] = 'Whole GPU sampled usage, includes desktop/other processes; sampling can miss short peaks.'
        (ROOT / 'runs/environment.smoke.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
