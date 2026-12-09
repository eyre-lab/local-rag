"""Observe nvidia-smi without sending any inference request.

GPU-level memory includes desktop/other processes. WDDM may omit per-process
memory or names; missing data is recorded as unavailable, never as zero.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import io
import json
import locale
from pathlib import Path
import shutil
import subprocess
import time


def timestamp():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def number(value):
    try:
        return int(value.strip())
    except (TypeError, ValueError):
        return None


def query(executable, kind, fields):
    command = [executable, f'--query-{kind}='+','.join(fields), '--format=csv,noheader,nounits']
    completed = subprocess.run(command, capture_output=True, timeout=8)
    raw = completed.stdout
    try:
        output = raw.decode('utf-8')
    except UnicodeDecodeError:
        output = raw.decode(locale.getpreferredencoding(False), errors='replace')
    if completed.returncode:
        error = completed.stderr.decode('utf-8', errors='replace').strip()
        return [], {'returncode':completed.returncode, 'message':error or output.strip()}
    result = []
    for row in csv.reader(io.StringIO(output)):
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) != len(fields):
            return result, {'message':'Unexpected nvidia-smi CSV column count', 'raw_row':row}
        result.append({key:value.strip() for key,value in zip(fields,row)})
    return result, None


def summarize(samples):
    devices = {}
    for sample in samples:
        for gpu in sample.get('gpus', []):
            identity = gpu['uuid']
            observed = devices.setdefault(identity, {'uuid':identity,'index':gpu['index'],
                'name':gpu['name'],'total_MiB':gpu['memory.total'],'sample_count':0,
                'min_used_MiB':None,'max_used_MiB':None,'min_free_MiB':None,
                'max_used_timestamp':None})
            observed['sample_count'] += 1
            used, free = gpu['memory.used'], gpu['memory.free']
            if used is not None:
                if observed['max_used_MiB'] is None or used > observed['max_used_MiB']:
                    observed['max_used_MiB'] = used
                    observed['max_used_timestamp'] = sample['timestamp']
                if observed['min_used_MiB'] is None or used < observed['min_used_MiB']:
                    observed['min_used_MiB'] = used
            if free is not None and (observed['min_free_MiB'] is None or free < observed['min_free_MiB']):
                observed['min_free_MiB'] = free
    peaks = [d['max_used_MiB'] for d in devices.values() if d['max_used_MiB'] is not None]
    return {'sample_count':len(samples),'gpus':list(devices.values()),
            'maxMiB':max(peaks) if peaks else None,
            'samples_with_query_errors':sum(bool(s.get('errors')) for s in samples),
            'per_process_memory_available':any(p.get('used_gpu_memory') is not None
                for s in samples for p in s.get('processes',[]))}


def save(path, record):
    record['summary'] = summarize(record['samples'])
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--duration-seconds',type=float,default=180)
    parser.add_argument('--interval-seconds',type=float,default=1)
    parser.add_argument('--benchmark',default=None)
    parser.add_argument('--benchmark-already-running',action='store_true')
    args = parser.parse_args()
    if not 0 < args.duration_seconds <= 180:
        parser.error('duration must be greater than zero and at most 180 seconds')
    if args.interval_seconds < 1:
        parser.error('interval must be at least one second')
    if args.output.exists():
        raise FileExistsError('Observation already exists; choose a new output file')
    executable = shutil.which('nvidia-smi')
    if not executable:
        raise FileNotFoundError('nvidia-smi was not found')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    gpu_fields = ['index','uuid','name','memory.total','memory.used','memory.free','utilization.gpu']
    process_fields = ['gpu_uuid','pid','process_name','used_gpu_memory']
    record = {'schema':1,'started_at':timestamp(),'ended_at':None,'status':'running',
        'benchmark':args.benchmark,'benchmark_already_running_at_start':args.benchmark_already_running,
        'duration_seconds_requested':args.duration_seconds,'interval_seconds_requested':args.interval_seconds,
        'observer':'nvidia-smi GPU query and compute-app query; no model/API requests are made',
        'claim_boundary':[
            'Sampling began after the named benchmark had already been running; this is not a full-run or cold-start peak.',
            'GPU-level memory includes desktop, Ollama, observer surroundings and any other GPU users; it is not Qwen-only allocation.',
            'Sampling approximately once per second can miss short-lived peaks; maxMiB is the maximum observed sample, not a guaranteed peak.',
            'Windows WDDM/permissions can hide per-process memory or names; unavailable numeric values are null, not zero, and name permission markers are retained verbatim.',
            'GPU memory total/used/free are driver-reported values; reserved memory may prevent used plus free equalling total.'
        ],'samples':[]}
    began = time.monotonic()
    iteration = 0
    print('GPU observation started: '+record['started_at'],flush=True)
    try:
        while time.monotonic()-began < args.duration_seconds:
            sample = {'timestamp':timestamp(),'elapsed_seconds':round(time.monotonic()-began,3),
                      'gpus':[],'processes':[],'errors':[]}
            for kind,fields,target in [('gpu',gpu_fields,'gpus'),('compute-apps',process_fields,'processes')]:
                try:
                    rows,error = query(executable,kind,fields)
                    for row in rows:
                        numeric = ['index','memory.total','memory.used','memory.free','utilization.gpu'] if kind=='gpu' else ['pid','used_gpu_memory']
                        for field in numeric:
                            row[field] = number(row[field])
                    sample[target] = rows
                    if error:
                        sample['errors'].append({'query':kind,**error})
                except (OSError,subprocess.TimeoutExpired) as exc:
                    sample['errors'].append({'query':kind,'message':str(exc)})
            sample['query_seconds'] = round(time.monotonic()-began-sample['elapsed_seconds'],3)
            record['samples'].append(sample)
            record['elapsed_seconds'] = round(time.monotonic()-began,3)
            save(args.output,record)
            if iteration % 30 == 0:
                print(json.dumps({'elapsed_seconds':record['elapsed_seconds'],**record['summary']},ensure_ascii=True),flush=True)
            iteration += 1
            next_elapsed = min(iteration*args.interval_seconds,args.duration_seconds)
            time.sleep(max(0,next_elapsed-(time.monotonic()-began)))
        record['status'] = 'complete'
    except KeyboardInterrupt:
        record['status'] = 'interrupted'
    finally:
        record['ended_at'] = timestamp()
        record['elapsed_seconds'] = round(time.monotonic()-began,3)
        save(args.output,record)
        print(json.dumps({'status':record['status'],'output':str(args.output),
                          'elapsed_seconds':record['elapsed_seconds'],**record['summary']},ensure_ascii=True),flush=True)


if __name__ == '__main__':
    main()
