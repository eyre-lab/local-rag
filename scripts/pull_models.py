"""Local server must be running; official Ollama pull verifies model layers."""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ollama_client import OllamaClient

client = OllamaClient()
for model in [client.embedding_model, client.chat_model]:
    print('Pulling', model, flush=True)
    req = urllib.request.Request(client.config['base_url'] + '/api/pull',
        data=json.dumps({'model': model, 'stream': True}).encode(), headers={'Content-Type': 'application/json'})
    last_bucket, last_status = -1, ''
    with client.opener.open(req, timeout=600) as response:
        for line in response:
            event = json.loads(line)
            if 'error' in event:
                raise RuntimeError(event['error'])
            total, completed = event.get('total', 0), event.get('completed', 0)
            bucket = int(completed * 20 / total) if total else -1
            if event['status'] != last_status or bucket != last_bucket:
                print(model, event['status'], f'{bucket*5}%' if total else '', flush=True)
                last_bucket, last_status = bucket, event['status']
print(json.dumps(client.identities(), indent=2), flush=True)
