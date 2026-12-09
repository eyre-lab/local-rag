# Traceable Local RAG · 可追溯本地文档问答

一个在本机运行的文档问答项目：导入技术文档，按版本或论文范围检索，给出能回到原文位置的回答，证据不足时停止。模型通过 Ollama 本地推理，无需云端 API Key。

**Python · LangGraph · Qdrant · SQLite · FastAPI · Ollama**

[公开版本说明](PUBLICATION.md) · [代码与面试导读](docs/INTERVIEW_GUIDE.md) · [技术报告](docs/TECHNICAL_REPORT.md) · [真实评测](docs/RELEASE_RESULTS.md) · [从零运行](docs/DEPLOYMENT.md) · [API](docs/API_V2.md)

## 解决什么问题

文档问答容易出现三个问题：不同版本的事实混用；返回的引用无法定位；没有证据时模型仍然回答。本项目把文档身份、版本、原文跨度和请求预算放进处理链路，分别检查“引用来自哪里”和“是否足够回答”。

支持两种输入：

- **文本层 PDF**：保留物理页码、文字坐标、章节线索和原文件摘要；支持文件夹导入、连续会话和来源追问。
- **Markdown / QASPER 结构化论文**：保留章节、行号和字符跨度；QASPER 没有 PDF 物理页映射，界面不会编造页码。

## 本项目实现了什么

基线思路来自 LangGraph 官方 RAG 示例。以下是本项目新增或重写的工程部分，具体上游来源见[第三方声明](THIRD_PARTY_NOTICES.md)：

| 模块 | 具体实现 | 代码入口 |
| --- | --- | --- |
| 入库与溯源 | 内容哈希、PDF 文本覆盖报告、分块和原文位置映射 | [ingest.py](app/ingest.py)、[sources.py](app/sources.py) |
| 存储与检索 | Qdrant 持久化、版本/文档过滤、dense + BM25 + RRF、SQLite embedding 缓存 | [vector_store.py](app/vector_store.py)、[retrieve.py](app/retrieve.py) |
| 有界问答 | 证据判定、最多一次查询改写、选段与引用校验、失败状态区分 | [graph.py](app/graph.py) |
| 连续会话 | 来源追问重新读原文、不调用模型猜页码；文档变化清除旧上下文 | [conversation.py](app/conversation.py) |
| 服务与评测 | FastAPI、中文网页、健康检查；冻结数据/配置/模型身份、分桶指标和发布门禁 | [webapi.py](app/webapi.py)、[evaluation/](evaluation/) |

```mermaid
flowchart LR
    D[PDF / Markdown] --> I[提取、分块、位置与哈希]
    I --> V[Qdrant + SQLite 缓存]
    Q[问题 + 文档/版本范围] --> R[dense + BM25 / RRF]
    V --> R
    R --> G{证据足够?}
    G -->|是| C[选段、支持性与原文校验]
    G -->|否，尚未改写| W[最多改写一次]
    W --> R
    G -->|仍不足| N[明确终止]
    C --> A[回答 + 可回查引用]
```

## 技术取舍

- **Qdrant local** 简化单机持久化；同一目录只允许一个进程打开。当前大库运行是精确检索，没有据此声称完成 server/HNSW 性能优化。
- **dense + BM25/RRF** 同时照顾语义问题和配置键、专有名词；改写最多一次，整次请求最多七次结构化模型调用，成本可见且有上限。
- **原文引用校验** 检查版本、文档、跨度和字面内容；它不能证明引用相关，更不能替代答案语义评测。
- **本地模型** 减少对外部推理服务的依赖；运行成本、延迟和错误仍由真实评测衡量。项目没有训练或微调模型。

## 真实评测与已知问题

2026-12-08 的外部数据实验使用 AllenAI QASPER v0.3：1,585 篇论文、61,985 个 chunk。正式运行包含两配置各 220 次问答，以及两配置各 200 次全库检索。下表只比较官方 test 中的 200 题，另有 20 条项目构造挑战单独报告。

| 官方人工参考 200 题 | dense，不改写 | hybrid + 至多一次改写 |
| --- | ---: | ---: |
| 给定论文后首轮 Recall@5（140 道有 gold） | 70.68% | 70.78% |
| 业务状态符合 | 70.50% | 74.00% |
| 可答题误拒率 | 40.00% | 32.14% |
| 无答案题误答率 | 5.00% | 11.67% |
| 核心问答 P95 | 8.559 秒 | 14.515 秒 |

全库检索以“论文标题 + 原题”检索全部 61,985 块，dense/hybrid 的 Recall@5 分别为 **25.24% / 27.85%**；不能把选定论文后的召回率当成全库成绩。上述组合实验没有隔离改写的单独作用，不能把全部变化归因于改写。

**当前质量门禁为 BLOCKED，定位为本地研究与演示项目。** 改写组合降低了误拒，同时增加误答和延迟；独立人工语义复核未完成。引文原文/跨度有效率 100% 不等于答案准确率。正式成绩保持冻结，评测后来源追问修复没有被追记为新质量成绩。

完整定义、失败和证据见[实测报告](docs/RELEASE_RESULTS.md)、[数值表](docs/RELEASE_RESULTS_TABLES.md)、[失败分析](docs/RELEASE_FAILURE_ANALYSIS.md)。另保留[自编小语料 V2 对照实验](docs/EVALUATION_V2_RESULTS.md)，与 QASPER 外部实验分开解释。

## 快速开始

建议先用仓库自带的合成 PDF 验证完整链路，再选择下载大论文库。公开 PDF 为不嵌入系统字体的英文修订样例，与历史模型演示输入不同，见 [样例说明](examples/README.md)。Python 支持 **3.11–3.13**；历史模型实测环境为 Windows、Python 3.13.5、RTX 3090 24 GiB，其他硬件上的速度与资源需求需自行测量。

### 1. 安装 Python 依赖

以下命令在克隆后的仓库根目录、Windows PowerShell 中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Linux/macOS 使用 `python3 -m venv .venv`，后续将 Python 路径替换为 `.venv/bin/python`。`requirements.lock.txt` 记录历史 Windows/Python 3.13 的精确环境，不视为跨平台锁文件。

### 2. 启动 Ollama 并下载模型

安装并启动 [Ollama](https://ollama.com/download)。若服务尚未启动，在另一个终端运行 `ollama serve`；已有服务时直接下载模型：

```powershell
ollama pull qwen2.5:7b-instruct-q4_K_M
ollama pull bge-m3:567m-fp16
```

默认连接 `http://127.0.0.1:11434`。初次模型下载需要网络；之后的问答请求只访问配置的本地服务。仓库不包含模型、Ollama 二进制或预建向量库。

### 3. 使用自带 PDF 启动网页

```powershell
.\.venv\Scripts\python.exe -m app.cli serve --input examples/pdf --library-dir library/examples --index-dir data/examples --port 8000
```

打开 **http://127.0.0.1:8000/**，选择文档后提问，例如“worker.timeout_seconds 默认是多少秒？”，然后追问“在哪一页？”。首次会话或检索会准备索引，需要等待模型与 embedding；页面右上角有使用教程，接口调试页为 `/docs`。

终端模式使用同一参数，将 `serve` 换为 `chat`，并去掉 `--port 8000`。API 与终端不要同时使用同一个 Qdrant local 目录。

### 4. 离线验证代码

无需启动 Ollama、下载模型或准备 QASPER 即可运行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evaluation.build_dataset
.\.venv\Scripts\python.exe -m evaluation.dataset --validate eval/v2/dataset.json
.\.venv\Scripts\python.exe -m app.cli fixture recovery
```

这些测试以固定返回验证控制流、存储和来源契约，**不能当成真实模型质量分数**。GitHub Actions 定义了 Windows/Linux、Python 3.11/3.13 的离线测试，实际状态以仓库 Actions 为准。

个人 PDF、系统 Ollama 与项目独立 Ollama 的区别、Linux 命令、模型配置及常见错误见[运行说明](docs/DEPLOYMENT.md)。大论文库需另行下载和建库，见[QASPER 说明](docs/QASPER_CORPUS.md)。

## 使用限制与许可

当前只处理有文本层的 PDF，扫描件没有 OCR；章节识别包含启发式，不能保证任意版式准确。服务面向单用户本机使用，尚无账号鉴权、多租户隔离或互联网负载验收。模型标签可变化，历史评测以冻结的 digest、输入和配置为准。

本项目自有代码以 [MIT](LICENSE) 授权；上游代码、依赖、模型及数据各遵循其许可。**PDF 解析依赖 PyMuPDF/MuPDF，采用 AGPL 或 Artifex 商业许可；自有代码的 MIT 声明不能替代这些条款。** 本仓库不捆绑依赖二进制或模型，使用、组合分发与部署时仍需遵守上游适用条件，见[第三方声明](THIRD_PARTY_NOTICES.md)。

QASPER 数据来源、CC BY 4.0 归属和本机数据准备说明见[数据归属](eval/release/ATTRIBUTION.md)。逐题问题、答案、引用正文、完整论文、个人 PDF、模型、数据库和运行日志均不进入公开源码；仅提供代码、合成演示与汇总数值。

## 项目导航

| 路径 | 内容 |
| --- | --- |
| [app/](app/) | 入库、检索、LangGraph、会话、FastAPI 和网页 |
| [corpus/](corpus/)、[examples/pdf/](examples/pdf/) | 自编双版本样例及合成 PDF |
| [evaluation/](evaluation/)、[eval/](eval/) | 指标、校验器、题集构造代码、汇总数值与阈值 |
| [scripts/](scripts/) | 下载、数据准备、评测与白名单源码打包 |
| [tests/](tests/) | 离线单元、契约与存储回归 |
| [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md) | 五分钟技术导读、代码入口与追问线索 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发与贡献约定 |

历史逐题记录未随仓库发布；[汇总数值](eval/PUBLIC_RESULTS.json)与[公开范围](PUBLICATION.md)说明可审阅范围。
