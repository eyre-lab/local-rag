> 本文保留历史标准库HTTP接口；V2默认serve使用FastAPI，当前契约见 [API_V2.md](API_V2.md)。

# 本地文档问答 HTTP API

默认服务地址为 `http://127.0.0.1:8000`，仅绑定本机环回地址。使用标准库 `ThreadingHTTPServer`，无需另装 FastAPI。服务端从启动时固定的 `inbox/` 读取 PDF；HTTP 请求不能指定任意本地路径，也没有上传接口。先把 PDF 复制到输入目录，再调用导入或创建会话。

## 启动

在项目目录的 PowerShell 中先启动 Ollama，再启动 API：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/start_ollama.ps1
.\.venv\Scripts\python.exe -m app.cli serve --port 8000
```

`/health` 只表示 HTTP 服务在运行，不表示 Ollama 或语料已经可用。首次创建会话或导入时才准备语料和模型。所有预处理、向量化、生成操作用一个服务级锁串行执行；健康检查不等待模型锁。

## 接口

| 方法 | 路径 | 请求 JSON | 成功响应 |
|---|---|---|---|
| GET | `/health` | 无 | `service`, `status`, `runtime_ready` |
| GET | `/documents` | 无 | 已发布 `documents`, `import_report`；不触发导入或模型 |
| POST | `/import` | `{}` 或空 body | 强制预处理和建索引，返回 `import_report`, `documents`, `corpus_refreshed` |
| POST | `/sessions` | `{}` 或空 body | HTTP 201，返回 `session_id`, `corpus_refreshed` |
| POST | `/sessions/{id}/messages` | `{"question":"...","version":null}` | 完整问答与引用、`response_mode`, `corpus_refreshed` |
| GET | `/sessions/{id}` | 无 | `session_id`, `history` |
| POST | `/sessions/{id}/clear` | `{}` 或空 body | `status=cleared`，清空上下文及当前内存历史 |

消息响应保留 `status`：`answered`、`need_clarification`、`insufficient_evidence` 或 `unavailable`。问答条件不足或证据不足时仍返回 HTTP 200，通过 JSON 的 `status` 区分；本地工具故障返回 HTTP 503。PDF 引用中的 `page_number` 是从 1 开始的物理页码，`page_label` 为 PDF 内的页标签；字体推断章节会标注识别方式，不能视为可靠书签。

每次消息会检查输入文件是否变化。发现变化时自动重新导入和建索引，清空**所有现存会话**的上下文，更新各会话 agent，并在本次响应注明 `corpus_refreshed=true`。因此变更语料后直接追问“在哪一页”会要求重新说明主题，避免沿用旧位置。显式 `/import` 也清空所有会话。会话只存于当前服务进程内，重启后需要重新创建；逐轮审计文件仍保存在 `runs/chat/`。

## 完整调用例子

以下 `Invoke-RestMethod` 请求只访问本机；首次导入可能需要等待预处理和向量化。

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/documents"
Invoke-RestMethod "$base/import" -Method Post -ContentType 'application/json' -Body '{}'

$session = Invoke-RestMethod "$base/sessions" -Method Post -ContentType 'application/json' -Body '{}'
$sid = $session.session_id

$question = @{question='这里有没有介绍本地技术文档问答 Agent 的内容？'} | ConvertTo-Json
Invoke-RestMethod "$base/sessions/$sid/messages" -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($question))

$followup = @{question='在哪一页？'} | ConvertTo-Json
Invoke-RestMethod "$base/sessions/$sid/messages" -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($followup))

Invoke-RestMethod "$base/sessions/$sid"
Invoke-RestMethod "$base/sessions/$sid/clear" -Method Post -ContentType 'application/json' -Body '{}'
```

成功答案中已有原文引用。简短来源追问在识别为 `citation_followup` 时重新校验已有引用，不调用模型或 embedding；新主题仍走检索。若一句话包含新的内容主题，则不会直接复用前一次来源。

## 错误与边界

- HTTP 400：无效 UTF-8 JSON、JSON 不是 object、缺少 question、字段类型错误或出现不支持字段。
- HTTP 404：接口不存在或会话 ID 不存在。
- HTTP 413：body 超过 1 MiB。
- HTTP 503：没有可检索 PDF 文本、Ollama/索引/来源不可用；包含诊断信息及可用的导入报告。
- 扫描页的 OCR 状态和未索引页见 `import_report`；不能把未识别页当作已检索全文。

这是只供本机演示的 HTTP 服务，没有账户、鉴权或跨机器会话存储。不要把它直接改为监听 `0.0.0.0` 公开使用。
