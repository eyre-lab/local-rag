"""Actual loopback HTTP + Ollama examples, distinct from fixed API unit tests."""
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
rows = []


def call(method, path, body=None):
    started = time.monotonic()
    request = urllib.request.Request('http://127.0.0.1:8000' + path,
        data=None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8'),
        method=method, headers={'Content-Type':'application/json'})
    try:
        response = opener.open(request, timeout=300)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        data = json.load(response)
        rows.append({'method':method,'path':path,'request':body,'http_status':response.status,
                     'seconds':round(time.monotonic()-started,3),'response':data})
    (ROOT/'eval/pdf_http_results.json').write_text(json.dumps({'mode':'real_http_and_ollama','requests':rows},ensure_ascii=False,indent=2),encoding='utf-8')
    print(method,path,response.status,data.get('status',''),flush=True)
    return response.status, data


def main():
    assert call('GET','/health')[0] == 200
    assert call('GET','/documents')[0] == 200
    assert call('POST','/import',{})[0] == 200
    code, session = call('POST','/sessions',{})
    assert code == 201
    path = '/sessions/' + session['session_id']
    _, answer = call('POST',path+'/messages',{'question':'本地技术文档问答项目规定最多改写几次，LLM最多调用几次？'})
    assert answer['status'] == 'answered'
    assert any(c['page_number']==5 for c in answer['citations'])
    _, location = call('POST',path+'/messages',{'question':'在哪一页？'})
    assert location['status']=='answered' and location['llm_calls']==0 and location['embedding_calls']==0
    _, chapter = call('POST',path+'/messages',{'question':'对应哪个章节？'})
    assert chapter['status']=='answered' and chapter['llm_calls']==0
    assert call('GET',path)[0] == 200
    _, absent = call('POST',path+'/messages',{'question':'这里有没有 Kubernetes HPA 自动扩缩容的配置步骤？'})
    assert absent['status']=='insufficient_evidence'
    _, after_failure = call('POST',path+'/messages',{'question':'在哪一页？'})
    assert after_failure['status']=='need_clarification' and not after_failure['citations']
    assert call('POST',path+'/clear',{})[0] == 200
    _, cleared = call('GET',path)
    assert cleared['history']==[]
    assert call('POST',path+'/messages',{})[0] == 400
    assert call('GET','/sessions/nonexistent')[0] == 404
    print('All real HTTP checks passed',flush=True)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
