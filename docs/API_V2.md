# FastAPI 服务接口

本服务是向量数据库、文档入库和有证据约束的 RAG 链路的 HTTP 边界。核心实现仍在 `LibraryRuntime`、`Index`、`Agent` 和 `ChatSession`；接口层负责请求校验、会话生命周期、刷新失效、错误映射与可观察性。

旧标准库服务 `app/api.py` 保留兼容。V2 服务由 `app/webapi.py` 提供，支持 OpenAPI、Swagger UI 和类型化请求/响应。应用工厂为 `create_app(runtime=None, session_dir=...)`；导出的 `app` 可直接交给 Uvicorn。

## 启动与部署模式

在项目根目录 PowerShell 中执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/start_ollama.ps1
.\.venv\Scripts\python.exe -m uvicorn app.webapi:app --host 127.0.0.1 --port 8000 --workers 1
```

- 中文问答网页：<http://127.0.0.1:8000/>，包含内嵌使用教程。
- 开发者接口调试：<http://127.0.0.1:8000/docs>
- `GET /ui/config`：返回当前是结构化正文库还是PDF库、位置能力说明和PDF输入目录；不加载索引或调用模型。
- OpenAPI JSON：<http://127.0.0.1:8000/openapi.json>
- 默认输入目录：`inbox/`；转换结果：`library/`；索引路径由项目配置和运行时确定。
- HTTP 请求不能选择任意本地路径，也没有 URL 抓取或上传接口。先将 PDF 放进固定输入目录，再触发 `/ingest` 或创建会话。
- 嵌入式 Qdrant 使用**一个操作系统进程、一个 Uvicorn worker**。同一路径不要由另一个 CLI/评测进程同时打开；多进程访问应使用独立测试数据库路径或 Qdrant 服务端模式。服务端模式的部署能力与实测范围应分别记录。
- 当前提供本机服务，没有账号系统、鉴权、租户隔离或互联网部署运维；启动时绑定 `127.0.0.1`。

## 路径与响应

| 方法 | 路径 | 请求 | 行为 |
|---|---|---|---|
| GET | `/health/liveness` | 无 | HTTP 进程存活；不等待模型锁 |
| GET | `/health/readiness` | 无 | 检查文档发布、索引已加载、本地模型安装；不做生成或 embedding |
| GET | `/documents` | 无 | 只读清单、覆盖报告及发布快照 |
| POST | `/ingest` | `{}` 或不传 body | 强制预处理并准备索引，清空所有会话旧上下文 |
| POST | `/sessions` | `{}` 或不传 body | HTTP 201，返回 `session_id` |
| POST | `/sessions/{id}/messages` | `question`，可选 `version`、`doc_ids` | 连续提问及来源追问，保留原始 trace、引用和文档范围 |
| GET | `/sessions/{id}` | 无 | 当前内存会话历史 |
| POST | `/sessions/{id}/clear` | `{}` 或不传 body | 清空当前会话上下文与内存历史，保留审计文件 |
| POST | `/search` | `query`、可选 `version`、`k`、`mode`、`doc_ids` | 只检索，返回候选与分数，不做问答生成 |
| GET | `/collections` | 无 | 读取当前已加载 store 的集合清单，不新开一个 Qdrant 客户端 |
| GET | `/metrics` | 无 | 进程内请求、错误、模型调用计数和分位延迟 |

旧路径 `/health`、`/import` 分别作为 liveness、ingest 别名保留，不作为 V2 推荐路径。

`readiness` 在首次入库/索引准备前返回 HTTP 503，并列明 `index_loaded=false`。文档和模型可用且索引已加载后返回 200。`liveness=ok` 不能代替模型、文档或数据库就绪检查。

重型入库、检索和模型操作共用服务级 `RLock`，符合单卡单并发配置；health、metrics 不等待这个锁。这里没有吞吐扩展、多 GPU 或分布式任务队列的声明。

## 请求示例

### 导入、创建会话与连续提问

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/health/liveness"
Invoke-RestMethod "$base/documents"
Invoke-RestMethod "$base/ingest" -Method Post -ContentType 'application/json' -Body '{}'
$session = Invoke-RestMethod "$base/sessions" -Method Post -ContentType 'application/json' -Body '{}'
$sid = $session.session_id

foreach ($question in @('这里有没有介绍向量检索的内容？', '在哪一页？', '对应哪个章节？')) {
    $body = @{question=$question} | ConvertTo-Json
    Invoke-RestMethod "$base/sessions/$sid/messages" -Method Post `
        -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
}
Invoke-RestMethod "$base/sessions/$sid"
Invoke-RestMethod "$base/sessions/$sid/clear" -Method Post -ContentType 'application/json' -Body '{}'
```

消息响应保留 `status`：`answered`、`need_clarification`、`insufficient_evidence`、`unavailable`。前三者属于业务结果，返回 HTTP 200；工具故障返回 503。证据不足不能直接等同于整份 PDF 没有该内容，尤其在扫描页或导入失败时。

来源追问被识别为 `response_mode=citation_followup` 时，仅重新校验上轮的原文与位置，LLM 和向量调用均为 0。带有新主题的问题仍走检索；缺少前文或上一题失败时会要求澄清。模型输出中的 PDF 页码、章节不被直接接受，位置由源片段的元数据产生。

### 选择文档与连续会话范围

先用 `/documents` 获取实际 `doc_id`。消息可加 `doc_ids` 数组，将问答限制在所选文档；它与版本范围同时生效，检索、查询改写后的补检、生成和来源回查均不能越出该范围。未知ID、空数组或空ID在HTTP层返回422；检索器不支持过滤或错误返回其他文档时，问答停止而不会退回全库。

```powershell
$docId = (Invoke-RestMethod "$base/documents").documents[0].doc_id
$body = @{question='请查找这份文档介绍的实验设置。'; doc_ids=@($docId)} | ConvertTo-Json
Invoke-RestMethod "$base/sessions/$sid/messages" -Method Post `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
# 同一会话省略doc_ids会沿用选择，来源追问无需重复传ID。
$body = @{question='对应哪个章节？'} | ConvertTo-Json
Invoke-RestMethod "$base/sessions/$sid/messages" -Method Post `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

新会话尚未选择文档时，省略或传 `null` 表示全库；选择之后，省略或传 `null` 继续沿用当前范围。选择不同ID集合会清空上一轮主题与引用，保留审计历史；此时只问“来源呢”会要求说明新主题。ID顺序或重复不视为范围变化。要恢复全库，调用 `/sessions/{id}/clear` 或创建新会话。响应的 `doc_ids` 与 `context.effective_doc_ids` 标明实际范围，`context.document_scope_changed` 标明变化。

直接 `Agent.ask(..., doc_ids=None)` 是无状态全库调用，不继承上次范围；`ChatSession.ask(..., doc_ids=None)` 才执行上述粘性会话规则。无状态 `/search` 每次独立应用输入过滤，省略 `doc_ids` 查询全库，响应也返回有效范围。使用已知paper_id过滤的QASPER测试属于“给定论文的问答”，不能称为不指定论文的全库检索评测。

### 单独检索与过滤

```powershell
$body = @{
    query = 'retry.max_attempts 默认值'
    version = 'local'
    k = 5
    mode = 'hybrid'
} | ConvertTo-Json
Invoke-RestMethod "$base/search" -Method Post -ContentType 'application/json; charset=utf-8' `
    -Body ([Text.Encoding]::UTF8.GetBytes($body))
Invoke-RestMethod "$base/collections"
```

`k` 为 1–20 的整数，`mode` 可取 `dense`、`hybrid`；`doc_ids` 可传文档 ID 数组进行过滤。`version` 是库中的版本范围，多个版本用逗号分隔。自动导入 PDF 的默认库版本为 `local`，PDF 正文中的产品 v1/v2 是主题词，不应自动当作库版本。

检索响应含 `hits`、`snapshot`、`versions`、`corpus_refreshed`，每个 hit 保留分数与原始来源信息。候选命中只是检索结果，不是“证据充分”的结论；需要回答时调用消息接口。

## 一致性和错误约定

每次写会话消息或检索前检查语料变化。发布快照变化时重新准备运行时，清空所有现存会话上下文，并在本次响应设置 `corpus_refreshed=true`。导入失败也会清除旧上下文，避免继续沿用失效引用。进程重启后不会自动恢复内存会话；逐轮 JSON 审计文件仍在 `runs/chat/`。

请求、响应均有 `request_id`，响应头为 `X-Request-ID`。可传仅含字母、数字、点、下划线、冒号或连字符且不超过 80 字符的请求 ID；否则服务生成 UUID。它用于 HTTP 关联，问答响应中的 `trace_id` 仍对应 RAG 轨迹。

| HTTP 状态 | 含义 |
|---|---|
| 200 / 201 | 正常查询、业务结果 / 创建会话 |
| 404 | 会话或路径不存在 |
| 413 | JSON body 超过 1 MiB |
| 422 | 字段缺失、类型/长度错误、未知字段、错误检索模式或版本范围 |
| 503 | 模型、导入、来源或向量数据库不可用；readiness 未就绪 |

入库和创建/清空会话请求不接收额外字段；消息的 `question` 最长 4000 字符，检索 `query` 最长 2000 字符。请求错误不回显完整问题正文。

## 指标及验证边界

`GET /metrics` 返回完成请求数、in-flight 数、HTTP 错误与状态分布；每条模板路由最多保留最近 512 个耗时样本并计算 P50/P95、固定桶分布。模型调用计数取自应用结果中的 `llm_calls`，不是对 Ollama 服务的独立审计；缺少计数的结果另行统计。来源追问单独计数。

测试文件 `tests/test_webapi.py` 使用固定 Runtime、Agent 和检索返回，验证 schema、刷新失效、错误码、来源追问零生成、模型阻塞时健康检查不被锁住，以及 shutdown 关闭持有的运行时。这些不代表模型效果或数据库性能；真实 Qdrant 与 Ollama 联调由项目端到端记录报告。

实现依据：[FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/)、[响应模型](https://fastapi.tiangolo.com/tutorial/response-model/)、[TestClient](https://fastapi.tiangolo.com/tutorial/testing/)。
