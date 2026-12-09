"""Fetch the official QASPER v0.3 archives with published SHA-256 checksums.

Only named regular JSON files are extracted; no tar member paths are trusted.
The raw external data are local resources, not automatically published by the
repository's public-source packaging script.
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
ASSETS={
 'qasper-train-dev-v0.3.tgz':('a28fdf966db827bcee3d873107d6b6669864fb7ca8fbf73a192f5e39191bdb5a',10835856),
 'qasper-test-and-evaluator-v0.3.tgz':('72a52a41193e2838b8074f80ac074b94f956b84886c36a61c58a7df4171bdd72',3865061),
}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'datasets/qasper/raw')
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    records=[]
    opener=urllib.request.build_opener()
    for name,(expected,size) in ASSETS.items():
        target=args.output/name
        url='https://qasper-dataset.s3.us-west-2.amazonaws.com/'+name
        if not target.exists():
            request=urllib.request.Request(url,headers={'User-Agent':'LocalRAG-ResearchDemo/0.3','Accept-Encoding':'identity'})
            temporary=target.with_suffix('.download')
            with opener.open(request,timeout=90) as response, temporary.open('wb') as stream:
                headers=dict(response.headers)
                while block:=response.read(1024*1024): stream.write(block)
            if temporary.stat().st_size!=size or hashlib.sha256(temporary.read_bytes()).hexdigest()!=expected:
                raise ValueError('Official archive checksum/length mismatch: '+name)
            temporary.replace(target)
        digest=hashlib.sha256(target.read_bytes()).hexdigest()
        if digest!=expected or target.stat().st_size!=size:raise ValueError('Existing archive differs from published identity')
        extracted=[]
        with tarfile.open(target,'r:gz') as archive:
            for member in archive.getmembers():
                basename=Path(member.name).name
                if member.isfile() and basename in {'qasper-train-v0.3.json','qasper-dev-v0.3.json','qasper-test-v0.3.json'}:
                    data=archive.extractfile(member).read()
                    json.loads(data)
                    (args.output/basename).write_bytes(data)
                    extracted.append({'file':basename,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
        records.append({'url':url,'file':name,'bytes':size,'sha256':digest,'extracted':extracted})
        print(name, 'verified', extracted,flush=True)
    manifest={'downloaded_at':datetime.now().astimezone().isoformat(),'dataset':'QASPER v0.3',
        'official_homepage':'https://allenai.org/data/qasper',
        'metadata_source':'https://huggingface.co/datasets/allenai/qasper/blob/2614dfd2cfc0da26351d38e2f193eda7791970df/dataset_infos.json',
        'license_metadata':'CC BY 4.0; source paper rights remain with their original rightsholders',
        'files':records}
    (args.output.parent/'download-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    for path in args.output.glob('qasper-*-v0.3.json'):
        data=json.loads(path.read_text(encoding='utf-8'))
        print(path.name,'papers',len(data),'questions',sum(len(p['qas']) for p in data.values()))
        first=next(iter(data.items()))
        print('first id',first[0], 'keys',list(first[1]),'first QA',json.dumps(first[1]['qas'][0],ensure_ascii=False)[:2300])


if __name__=='__main__':main()
