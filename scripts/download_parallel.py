"""Download the pinned OFFICIAL Ollama release with verified HTTP byte ranges.

All downloaded, assembled and extracted files stay under this project's .runtime.
Reject ignored/mismatched ranges; verify archive size, ZIP CRC and extraction paths.
No mirrors, global installation, or interruption of any other download process.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import shutil
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

URL = "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64.zip"
ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
USER_AGENT = "local-rag-demo-official-runtime-download/1.0"


def request(url, start, end):
    return urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}",
        "Accept-Encoding": "identity",
    })


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, choices=(16, 32), default=32)
    parser.add_argument("--chunk-mib", type=int, default=8)
    args = parser.parse_args()
    if not 1 <= args.chunk_mib <= 64:
        parser.error("--chunk-mib must be between 1 and 64")
    RUNTIME.mkdir(exist_ok=True)
    with urllib.request.urlopen(request(URL, 0, 0), timeout=60) as probe:
        match = re.fullmatch(r"bytes 0-0/(\d+)", probe.headers.get("Content-Range", ""))
        if probe.status != 206 or not match or probe.read(2) != b"P":
            raise RuntimeError("Official endpoint did not honor HTTP Range bytes=0-0")
        asset_url, total = probe.url, int(match.group(1))
        etag = probe.headers.get("ETag")
        if not asset_url.startswith("https://release-assets.githubusercontent.com/"):
            raise RuntimeError("Unexpected release redirect host")
    parts_dir = RUNTIME / "ollama-parts-v0.40.19"
    parts_dir.mkdir(exist_ok=True)
    metadata = {"url": URL, "total_bytes": total, "etag": etag, "chunk_bytes": args.chunk_mib * 1024**2}
    metadata_path = parts_dir / "download-info.json"
    if metadata_path.exists() and json.loads(metadata_path.read_text()) != metadata:
        raise RuntimeError("Existing part metadata differs; cannot safely reuse downloads")
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    chunk_size = metadata["chunk_bytes"]
    intervals = [(i, start, min(total - 1, start + chunk_size - 1)) for i, start in enumerate(range(0, total, chunk_size))]
    counter = {"bytes": 0, "complete": 0}
    lock, stop = threading.Lock(), threading.Event()
    began = time.monotonic()
    print(f"Verified official HTTP 206 byte ranges: {total / 1024**2:.1f} MiB; {args.workers} workers; {len(intervals)} parts", flush=True)

    def progress():
        while not stop.wait(10):
            with lock:
                downloaded, complete = counter["bytes"], counter["complete"]
            elapsed = time.monotonic() - began
            print(f"{downloaded / 1024**2:.1f}/{total / 1024**2:.1f} MiB ({100 * downloaded / total:.1f}%); {complete}/{len(intervals)} verified parts; {downloaded / 1024**2 / max(elapsed, .1):.2f} MiB/s", flush=True)

    def download(interval):
        i, start, end = interval
        expected = end - start + 1
        done, partial = parts_dir / f"{i:05}.bin", parts_dir / f"{i:05}.part"
        if done.exists() and done.stat().st_size == expected:
            with lock:
                counter["bytes"] += expected
                counter["complete"] += 1
            return done
        last_error = None
        for attempt in range(6):
            received = 0
            try:
                with urllib.request.urlopen(request(asset_url, start, end), timeout=120) as response:
                    content_range = response.headers.get("Content-Range", "")
                    wanted = f"bytes {start}-{end}/{total}"
                    if response.status != 206 or content_range != wanted:
                        raise RuntimeError(f"Range ignored/mismatched for part {i}: HTTP {response.status}, Content-Range={content_range!r}")
                    if response.headers.get("ETag") != etag:
                        raise RuntimeError(f"Release asset ETag changed for part {i}")
                    if int(response.headers.get("Content-Length", "-1")) != expected:
                        raise RuntimeError(f"Incorrect content length for part {i}")
                    with partial.open("wb") as output:
                        while block := response.read(256 * 1024):
                            received += len(block)
                            if received > expected:
                                raise RuntimeError(f"Part {i} exceeded requested range")
                            output.write(block)
                            with lock:
                                counter["bytes"] += len(block)
                    if received != expected:
                        raise RuntimeError(f"Truncated range part {i}: {received}/{expected}")
                partial.replace(done)
                with lock:
                    counter["complete"] += 1
                return done
            except Exception as exc:
                with lock:
                    counter["bytes"] -= received
                last_error = exc
                # Do not print expiring signed URLs, request headers or tokens.
                print(f"Retrying part {i}, attempt {attempt + 1}/6: {type(exc).__name__}", flush=True)
                time.sleep(min(2 * (attempt + 1), 10))
        raise RuntimeError(f"Part {i} failed after retries: {type(last_error).__name__}") from last_error

    reporter = threading.Thread(target=progress, daemon=True)
    reporter.start()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            parts = list(pool.map(download, intervals))
    finally:
        stop.set()
        reporter.join()
    archive = RUNTIME / "ollama-parallel-v0.40.19.zip"
    sha = hashlib.sha256()
    print("Assembling verified parts...", flush=True)
    with archive.open("wb") as output:
        for part in parts:
            with part.open("rb") as stream:
                while block := stream.read(4 * 1024**2):
                    sha.update(block)
                    output.write(block)
    if archive.stat().st_size != total:
        raise RuntimeError("Assembled archive size mismatch")
    print("Checking complete ZIP CRC...", flush=True)
    staging = RUNTIME / "ollama-unpack-v0.40.19"
    destination = RUNTIME / "ollama"
    if destination.exists():
        raise RuntimeError(".runtime/ollama already exists; refusing to overwrite another runtime")
    with zipfile.ZipFile(archive) as zipped:
        for member in zipped.infolist():
            resolved = (staging / member.filename).resolve()
            if not resolved.is_relative_to(staging.resolve()):
                raise RuntimeError("Unsafe ZIP extraction path")
        bad_member = zipped.testzip()
        if bad_member:
            raise RuntimeError(f"ZIP CRC failed: {bad_member}")
        print("Extracting official runtime...", flush=True)
        zipped.extractall(staging)
    if not (staging / "ollama.exe").is_file():
        raise RuntimeError("Extracted runtime missing ollama.exe")
    staging.rename(destination)
    result = {**metadata, "sha256": sha.hexdigest(), "zip_crc": "all members passed", "elapsed_seconds": round(time.monotonic() - began, 2)}
    (RUNTIME / "ollama-download-verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Ollama ready: {total} bytes; SHA256 {sha.hexdigest()}; ZIP CRC all passed; {time.monotonic() - began:.1f}s", flush=True)


if __name__ == "__main__":
    main()
