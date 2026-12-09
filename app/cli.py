import argparse
import json
import sys
from pathlib import Path

from .conversation import ChatSession, format_citation
from .graph import Agent
from .index import ROOT, build_index
from .library import LibraryRuntime
from .ollama_client import OllamaClient, ToolFailure
from .retrieve import Index


def print_result(result, as_json=False):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"状态: {result['status']} | 范围: {','.join(result.get('versions') or [])}")
    print(result['answer'])
    if result.get('response_mode') != 'citation_followup':
        for i, c in enumerate(result.get('citations') or [], 1):
            print(format_citation(c, i))
    if result.get('response_mode') == 'citation_followup':
        print('来源回查：已重新核对原文；模型调用 0 次，向量调用 0 次。')
    elif result.get('trace_id'):
        nodes = [e['node'] for e in result.get('trace', []) if 'seconds' in e and e['node'] != 'llm']
        print('轨迹: ' + ' → '.join(nodes))
        print(f"改写 {result.get('rewrites', 0)} 次 | LLM {result.get('llm_calls', 0)} 次 | {result.get('elapsed_seconds', 0)} 秒")
    if result.get('session_id'):
        print(f"会话记录: runs/chat/{result['session_id']}/turn-{result['turn']:04}.json")
    elif result.get('trace_id'):
        print(f"完整记录: runs/{result['trace_id']}.json")
    elif result.get('reason'):
        print(result['reason'])


def print_import_report(report):
    if report is None:
        print('已加载预处理的 Markdown 文档库。')
        return
    print(f"PDF导入：成功 {report['imported_count']}，失败 {report['failed_count']}，需OCR {report['requires_ocr_count']}，跳过 {report['skipped_count']}。")
    for entry in report['files']:
        print(f"  {entry['input_path']}: {entry['status']}；可检索页 {entry.get('indexed_pages', [])}")
        for warning in entry.get('warnings', []):
            print('    ' + warning)
        if entry.get('error'):
            print('    ' + entry['error'])


def library_args(parser, default_input=None):
    parser.add_argument('--input', type=Path, default=default_input, help='自动识别和导入此文件夹的PDF')
    parser.add_argument('--library-dir', type=Path, default=ROOT/'library')
    parser.add_argument('--index-dir', type=Path, default=ROOT/'data/library')
    parser.add_argument('--corpus-dir', type=Path, help='直接读取已准备的Markdown manifest文档库，不做PDF导入')


def make_runtime(args, client):
    if args.corpus_dir:
        from .corpus_runtime import CorpusRuntime
        return CorpusRuntime(client,args.corpus_dir,args.index_dir)
    return LibraryRuntime(client,args.input,args.library_dir,args.index_dir)


def run_chat(args, client):
    runtime = make_runtime(args, client)
    index, _ = runtime.prepare()
    print_import_report(runtime.report)
    session = ChatSession(Agent(index, client))
    print(f'连续会话已就绪。文档目录：{runtime.input_dir}')
    print('命令：/sources 查看上一答案出处，/files 查看文档，/reload 刷新文档，/clear 清空上下文，/quit 退出。')
    scripted = args.script.read_text(encoding='utf-8-sig').splitlines() if args.script else None
    iterator = iter(scripted) if scripted is not None else None
    while True:
        try:
            question = next(iterator).strip() if iterator is not None else input('\n你 > ').strip()
        except (StopIteration, EOFError, KeyboardInterrupt):
            print('\n会话结束。')
            break
        if not question or question.startswith('#'):
            continue
        if iterator is not None:
            print('\n你 > ' + question)
        if question.lower() in ('/quit', '/exit'):
            break
        if question == '/clear':
            session.clear()
            print('已清空会话上下文。')
            continue
        try:
            refreshed, changed = runtime.prepare(force_import=question == '/reload')
            if changed:
                session.clear()
                session.agent = Agent(refreshed, client)
                print('检测到语料变化或刷新请求，已重新预处理并建立索引，旧会话上下文已清空。')
                print_import_report(runtime.report)
            if question == '/reload':
                continue
            if question == '/files':
                for d in session.agent.manifest['documents']:
                    print(f"{d.get('original_path', d['path'])}: {d.get('page_count', '?')} 页；{d.get('coverage','unknown')}")
                continue
            if question.startswith('/') and question != '/sources':
                print('未知命令。支持 /sources /files /reload /clear /quit。')
                continue
            result = session.ask('来源呢？' if question == '/sources' else question, args.version)
            print_result(result)
        except (ToolFailure, ValueError, OSError) as exc:
            session.clear()
            print('文档或模型不可用：' + str(exc))
            print('已清空旧引用；修复后可输入 /reload 重试。')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='本地技术文档问答：PDF导入、连续会话、页码与章节引用')
    parser.add_argument('--config',type=Path,help='独立模型、向量库和缓存配置文件')
    sub = parser.add_subparsers(dest='command', required=True)
    ingestion = sub.add_parser('import', help='只预处理PDF并保存位置映射，无需模型')
    library_args(ingestion, ROOT/'inbox')
    indexing = sub.add_parser('index', help='建立向量索引；指定--input导入PDF，否则使用原Markdown演示语料')
    library_args(indexing)
    ask = sub.add_parser('ask')
    ask.add_argument('question')
    ask.add_argument('--version')
    ask.add_argument('--json', action='store_true')
    library_args(ask)
    chat = sub.add_parser('chat', help='连续提问；默认从inbox自动预处理PDF')
    library_args(chat, ROOT/'inbox')
    chat.add_argument('--version', help='库版本范围，默认local；PDF正文的v1/v2仍作为主题词')
    chat.add_argument('--script', type=Path, help='逐行回放真实会话，便于复现实测')
    server = sub.add_parser('serve', help='本机HTTP接口，默认127.0.0.1:8000')
    library_args(server, ROOT/'inbox')
    server.add_argument('--port', type=int, default=8000)
    server.add_argument('--legacy', action='store_true', help='使用历史标准库HTTP服务；默认FastAPI/OpenAPI')
    fixture = sub.add_parser('fixture', help='固定返回，仅验证路由，不能当作模型效果')
    fixture.add_argument('name', choices=['recovery', 'no_answer', 'bad_quote', 'unsupported', 'tool_failure'])
    args = parser.parse_args()
    if args.config:
        import os
        os.environ['RAG_CONFIG']=str(args.config.resolve())
    try:
        if args.command == 'serve':
            if args.legacy:
                from .api import serve
                serve(port=args.port, input_dir=args.input, library_dir=args.library_dir, data_dir=args.index_dir)
            else:
                import uvicorn
                from .webapi import create_app
                runtime = make_runtime(args, OllamaClient())
                uvicorn.run(create_app(runtime), host='127.0.0.1', port=args.port, workers=1)
            return
        if args.command == 'import':
            from .ingest import import_documents
            args.input.mkdir(parents=True, exist_ok=True)
            report = import_documents(args.input, args.library_dir)
            print_import_report(report)
            print('报告：' + str(args.library_dir/'import_report.json'))
            return
        if args.command == 'fixture':
            from .fixtures import run_fixture
            result = run_fixture(args.name, log_dir=ROOT/'runs/fixtures')
            print_result(result, True)
            return
        client = OllamaClient()
        if args.command == 'chat':
            run_chat(args, client)
            return
        if args.input is not None or args.corpus_dir:
            runtime = make_runtime(args, client)
            index, _ = runtime.prepare()
            if args.command == 'index':
                print_import_report(runtime.report)
                print(json.dumps(index.meta, ensure_ascii=False, indent=2))
                return
        else:
            if args.command == 'index':
                print(json.dumps(build_index(client), ensure_ascii=False, indent=2))
                return
            index = Index(client)
        result = Agent(index, client).ask(args.question, args.version)
        result['model_identities'] = client.identities()
        (ROOT/'runs'/f"{result['trace_id']}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print_result(result, args.json)
        if result['status'] == 'unavailable':
            raise SystemExit(2)
    except (ToolFailure, ValueError, OSError) as exc:
        print_result({'status': 'unavailable', 'answer': '运行失败，请检查PDF导入、模型服务或索引。', 'reason': str(exc)})
        raise SystemExit(2)


if __name__ == '__main__':
    main()
