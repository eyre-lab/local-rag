# 从零运行与工作区

先按本页安装依赖和模型，再使用仓库自带的合成文档。所有命令都在仓库根目录执行；仓库不预装虚拟环境、模型、论文正文或向量库。当前是单用户本地服务。

## Python 环境

支持范围为 Python 3.11–3.13。Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Linux/macOS：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

下文以 Windows 命令为例，其他系统将 `.\.venv\Scripts\python.exe` 替换为 `.venv/bin/python`。`requirements.lock.txt` 是历史 Windows/Python 3.13 验证环境的精确清单；其他环境按 `pyproject.toml` 兼容范围安装并单独验证。

## Ollama：选择一种启动方式

### 使用系统安装的 Ollama

从 [Ollama 官网](https://ollama.com/download) 安装并启动服务。若后台尚未运行，可在另一终端执行 `ollama serve`。不要再运行项目的 `start_ollama.ps1`，它只管理下文的独立程序。

```powershell
ollama pull qwen2.5:7b-instruct-q4_K_M
ollama pull bge-m3:567m-fp16
Invoke-RestMethod 'http://127.0.0.1:11434/api/version'
ollama list
```

程序默认访问上述回环地址。首次下载需要网络；本地问答不要求云端 API Key。历史质量实验使用 Qwen2.5 7B Q4_K_M + BGE-M3 FP16；标签可以变化，重现实验还须核对模型 digest。换用其他模型时需要独立验证，并重新建 embedding 索引。

### Windows 项目独立程序（可选）

若希望将模型和程序保存在工作区，可使用固定版本下载器。不要与已占用 11434 端口的系统 Ollama 同时启动。

```powershell
.\.venv\Scripts\python.exe scripts/download_parallel.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_ollama.ps1
.\.venv\Scripts\python.exe scripts/pull_models.py
```

下载器将程序写入 `.runtime/ollama/`，并拒绝覆盖已有目录；启动脚本设置 `OLLAMA_MODELS=<仓库>/.runtime/models`、并发 1、最多驻留两个模型，等待服务就绪后返回。模型请求的 Qwen `num_ctx=8192` 来自 JSON；脚本设置的默认上下文 4096 供 embedding 使用。实际驻留以服务和请求记录为准。

`开始PDF对话.cmd`、`启动论文库API.cmd` 与 `start_chat.ps1` / `start_qasper.ps1` 使用这种独立程序和 Windows `.venv` 约定。它们不是首次安装器；使用系统 Ollama 的读者应直接运行下面的 Python 命令。

## 先运行自带样例

### 网页模式

```powershell
.\.venv\Scripts\python.exe -m app.cli serve --input examples/pdf --library-dir library/examples --index-dir data/examples --port 8000
```

打开 http://127.0.0.1:8000/ 。首次创建会话或检索时准备索引；等待模型和向量生成后，选择文档、提问并展开原文引用。开发调试页为 http://127.0.0.1:8000/docs ，接口约定见 [API_V2.md](API_V2.md)。

### 终端模式

先停止网页服务，再运行：

```powershell
.\.venv\Scripts\python.exe -m app.cli chat --input examples/pdf --library-dir library/examples --index-dir data/examples
```

可以问“worker.timeout_seconds 默认是多少秒？”，再追问“在哪一页？”；`/sources` 查来源，`/files` 列文档，`/clear` 清上下文，`/quit` 退出。使用示例不代表模型每次都能正确作答。

### 自编 Markdown

```powershell
.\.venv\Scripts\python.exe -m app.cli index
.\.venv\Scripts\python.exe -m app.cli ask 'worker.timeout_seconds 默认是多少秒？' --version v2
```

不带 `--input` 的 `index/ask` 使用 `corpus/`；`chat/serve` 默认读取 `inbox/`。不要把两个入口的默认行为混淆。

## 使用自己的 PDF 或 QASPER

创建 `inbox/` 并放入已获使用授权、有文本层的 PDF，再运行：

```powershell
.\.venv\Scripts\python.exe -m app.cli serve --port 8000
```

新增、删除或修改文件后，下次消息/检索会检查目录并刷新；旧会话上下文清空。导入错误和未覆盖页见 `library/import_report.json`。扫描件没有 OCR，位置和章节能力见 [PDF 说明](PDF_CHAT.md)。

QASPER 需要另行下载、转换和生成 embedding，步骤见 [QASPER_CORPUS.md](QASPER_CORPUS.md)。其结构化正文没有 PDF 物理页码，且与 `inbox` 不自动混用。

## 配置与进程隔离

默认读取工作区 `config.json`，也可用全局 CLI 选项 `--config`（置于子命令前）或 `RAG_CONFIG` 指向完整 JSON。JSON 随后由显式支持的环境变量覆盖，见 [.env.example](../.env.example)。程序不会自动加载 `.env` 文件。

```powershell
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434'
$env:RAG_CHAT_MODEL = 'qwen2.5:7b-instruct-q4_K_M'
$env:RAG_EMBEDDING_MODEL = 'bge-m3:567m-fp16'
```

Qdrant local 同一路径只能由一个操作系统进程持有，API 保持一个 worker。并行实验需要同时隔离向量路径、提取目录和索引元数据目录，例如：

```powershell
$env:QDRANT_PATH = 'data/qdrant-experiment'
.\.venv\Scripts\python.exe -m app.cli chat --input examples/pdf --library-dir library/experiment --index-dir data/experiment
```

以上仍共享 Ollama 推理资源。若使用 Qdrant server，需要配置 `QDRANT_URL`；当前公开结果没有完成 server/HNSW 部署验收，不能直接用本地实验替代。

## 离线验证与源码归档

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evaluation.dataset --validate eval/v2/dataset.json
.\.venv\Scripts\python.exe scripts/package_source.py
```

单元与契约测试不访问模型服务。归档脚本只选择明确允许的源码、公开样例、文档及评测摘要，并产生逐文件 SHA-256 清单；完整运行快照、个人 PDF、模型、虚拟环境、数据库和运行日志始终排除。Git 与 ZIP 的公开范围说明见 [PUBLIC_RELEASE.md](PUBLIC_RELEASE.md)。

## 常见错误

| 现象 | 检查方式 |
| --- | --- |
| 连接模型失败 / 缺少模型 | 检查 Ollama 地址、`ollama list`、模型名称和启动日志 |
| Qdrant 文件锁冲突 | 退出占用同目录的 API、CLI 或评测；一个路径只开一个进程 |
| readiness 503 | 首次索引未准备、无可检索文档或模型故障；liveness 200 只代表进程存活 |
| 引用失效 / 源文摘要变化 | 确认文件保存完成，刷新导入与索引，不复用旧会话 |
| wheel 找不到配置 | 在源码工作区运行，或启动前设置 `RAG_HOME` 为包含 `config.json` 的绝对目录 |

wheel 只包含 Python 包与静态页面，不包含配置、样例、模型或数据。建议首次直接克隆源码运行。Dockerfile/Compose 是部署示例，历史实验未完成 Docker 构建、容器运行或互联网负载验证；容器还需单独配置可达的模型地址。涉及 PyMuPDF/MuPDF 的使用、部署与分发，请遵守[第三方许可](../THIRD_PARTY_NOTICES.md)。
