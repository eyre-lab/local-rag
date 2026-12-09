"""Download a pinned official portable runtime into this project only."""
import pathlib
import time
import urllib.request
import zipfile

root = pathlib.Path(__file__).resolve().parents[1]
dest = root / '.runtime'
dest.mkdir(exist_ok=True)
url = 'https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64.zip'
archive = dest / 'ollama-windows-amd64.zip'
with urllib.request.urlopen(url, timeout=120) as response, archive.open('wb') as f:
    n, last = 0, 0
    while block := response.read(4 * 1024 * 1024):
        f.write(block)
        n += len(block)
        if time.monotonic() - last > 15:
            print(f'{n / 1024**2:.0f} MiB downloaded', flush=True)
            last = time.monotonic()
print('Extracting...', flush=True)
with zipfile.ZipFile(archive) as z:
    z.extractall(dest / 'ollama')
print('Ollama ready', flush=True)
