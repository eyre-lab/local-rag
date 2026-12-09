# QASPER 论文库：数据与启动

新论文库使用 AllenAI 发布的 QASPER v0.3。官方数据覆盖 **1,585 篇自然语言处理论文、5,049 道人工问题**，包含不同人员提供的回答和证据标注。原始数据是结构化正文，本项目没有下载对应的完整 PDF 集合。数据背景见 [AllenAI 数据集页](https://huggingface.co/datasets/allenai/qasper) 和 [QASPER 原论文](https://aclanthology.org/2021.naacl-main.365/)。

本仓库提供下载、正文转换和向量建库脚本，不附原始数据或预建索引。首次使用先完成第 4 节准备步骤；评测流程见 [发布评测协议](RELEASE_EVALUATION_PROTOCOL.md)，实际执行结果以 [发布评测结果](RELEASE_RESULTS.md) 为准。

## 1. 准备完成后如何启动

在 PowerShell 中逐行执行：

```powershell
# 在仓库根目录执行，Ollama 服务与模型需先准备好。
.\.venv\Scripts\python.exe -m app.cli --config config.qasper.json serve --corpus-dir datasets/qasper/corpus --index-dir data/qasper/index --port 8000
```

打开[中文问答首页](http://127.0.0.1:8000/)，右上角可展开内嵌使用教程；网页步骤见[使用说明](WEB_UI_GUIDE.md)。[接口调试页面](http://127.0.0.1:8000/docs)供开发者验证API。全局参数 `--config` 必须放在 `serve`、`chat`、`index` 等子命令之前。

API 使用顺序：

1. `GET /documents` 查看论文标题和 `doc_id`。
2. `POST /sessions`，请求体 `{}`，复制返回的 `session_id`。
3. `POST /sessions/{session_id}/messages`，选择论文后提问。

例如，论文 *From English To Foreign Languages: Transferring Pre-trained Language Models* 的文档 ID 为 `qasper-2002-07306`：

```json
{
  "question": "What languages are the model transferred to?",
  "doc_ids": ["qasper-2002-07306"]
}
```

同一会话下一轮可以发送：

```json
{
  "question": "对应哪个章节？"
}
```

省略 `doc_ids` 会沿用会话中已经选择的论文。显式切换论文会清除旧主题和旧引用；未知 ID 或空列表返回422。需要恢复全库范围时，调用 `POST /sessions/{id}/clear` 或创建新会话。来源追问重新核对原文，新的内容问题重新检索。

这里的引用是 **Markdown 章节、行号和原文跨度**。QASPER 结构化正文没有可靠的 PDF 物理页码，所以不能通过这个论文库回答原始 PDF 的第几页。原来的 `inbox` PDF 功能仍然保留，使用带页码的提取位置映射。

如果只使用终端对话，退出 API 后运行：

```powershell
.\.venv\Scripts\python.exe -m app.cli --config config.qasper.json chat --corpus-dir datasets/qasper/corpus --index-dir data/qasper/index
```

命令行当前没有选取 `doc_ids` 的参数。针对单篇论文的精确测试优先使用上面的 API；终端全库提问应写明论文标题和主题。支持 `/sources`、`/files`、`/clear`、`/reload`、`/quit`，但列出全部论文会产生较长输出。

本地 Qdrant 同一路径只能由一个操作系统进程打开，API 与 CLI 对话请选择一个运行。`Ctrl+C` 停止 API，`/quit` 退出终端对话。已有索引且正文和模型未变化时会直接加载；缺失、失效或主动刷新时才重新建库，文档 embedding 可复用缓存。常规启动不需要先调用会强制准备索引的 `/ingest`。

## 2. 实际数据规模与内容边界

下面是对本地转换结果的计数，详见 `datasets/qasper/profile.json`：

| 项目 | 实际值 |
|---|---:|
| 论文 | 1,585 篇 |
| 官方 train / dev / test 论文 | 888 / 281 / 416 |
| 正文字符 | 39,331,900 个 Python 字符 |
| 空白分词词数 | 6,011,159 |
| 段落 | 81,550 |
| 分块 | 61,985 |
| 块长度上限 / 中位数 | 1,000 / 696 字符 |
| 向量维数 | 1,024 |
| 原始 PDF 总页数 | 未测；本次数据没有物理页码映射 |

本次采用“其他合适大小”的结构化论文语料方案，以实际论文、词数和块数报告规模，不能把它写成“已处理不少于1000页PDF”。

检索正文仅包含论文 `title`、`abstract`、`full_text`。`qas`、标准答案、人工 evidence/highlight 和图表字段不会被写进检索文档；图表 caption 也未索引。评测标签独立保存在 `eval/release/`，不会在推理时提供给模型。

train 论文只作为库中资料和全库检索的干扰文档，不用于训练、微调或本轮问答抽题。dev 与 test 沿用官方论文划分。将测试论文正文放入检索库是文档问答的输入设定；把测试问答答案写入检索库则会泄漏，本项目通过转换字段限制与回归用例防止后者。

## 3. 目录和配置

| 路径 | 职责 |
|---|---|
| `datasets/qasper/raw/` | 官方压缩包和原始 JSON |
| `datasets/qasper/download-manifest.json` | 下载 URL、字节数、SHA-256、下载时间 |
| `datasets/qasper/corpus/manifest.json` | 论文清单、稳定 ID、原始 arXiv ID、来源和摘要 |
| `datasets/qasper/corpus/papers/` | 只含正文的 Markdown |
| `datasets/qasper/profile.json` | 全量语料实际计数 |
| `data/qasper/index/` | 应用使用的向量审计文件与元数据 |
| `data/qasper/qdrant/` | 应用使用的持久化 Qdrant 数据库 |
| `data/qasper/embedding_cache.sqlite3` | 以模型 digest 和文本摘要为键的文档向量缓存 |
| `eval/release/dataset.json` | 来源标注、问答和挑战集 |
| `eval/release/data-profile.json` | 抽样、排除和分桶统计 |
| `config.qasper.json` | 应用模型、上下文与独立存储配置 |
| `config.qasper-eval.json` | 本轮独立评测快照的连接配置 |

QASPER 配置使用 Qwen2.5 7B Q4_K_M、BGE-M3 FP16，生成 `num_ctx=8192`、`num_predict=1200`、`temperature=0`、`seed=42`，每路候选12、每版本返回5，最多改写一次。实际权重 digest 随运行记录冻结。字符和 UTF-8 字节证据预算并非完整请求的精确 tokenizer 预算。

当前 Qdrant 是嵌入式 local 精确检索。约6.2万点已超过客户端建议优先采用服务器的规模，客户端可能显示相关警告。它能用于本次单机验证，但服务器模式、HNSW 和多进程扩展需要单独部署并测量；不能将本次结果写成已完成这些生产能力。

本轮评测另用 `data/qasper/evaluation-index/` 与 `data/qasper/evaluation-qdrant/` 的冻结快照，避免占用用户应用的数据库路径。两者仍共享本地模型服务，不能据此宣称物理 GPU 隔离。

## 4. 首次下载与建库

首次克隆后先按 [运行说明](DEPLOYMENT.md) 建立依赖和模型，再在项目根目录运行以下步骤。已有且未失效的索引可以复用，无需每次启动重新建库：

```powershell
# 下载官方包，核对发布方的长度与SHA-256
.\.venv\Scripts\python.exe scripts/download_qasper.py

# 生成全量正文、manifest、开发题与测试题
.\.venv\Scripts\python.exe scripts/prepare_qasper.py

# 校验来源、gold跨度与开发/测试隔离
.\.venv\Scripts\python.exe -m evaluation.release_dataset --dataset eval/release/dataset.json --corpus-dir datasets/qasper/corpus

# 生成真实向量并持久化；首次大库构建需要等待进度完成
.\.venv\Scripts\python.exe -m app.cli --config config.qasper.json index --corpus-dir datasets/qasper/corpus --index-dir data/qasper/index
```

`prepare_qasper.py --corpus-only` 只准备正文；`--dataset-only` 复用现有正文并重建标签。这些选项用于显式维护，正式测试冻结后不要重写原始评测输入。生成相同内容时脚本不覆写同字节文件。

下载源与固定发布身份见 [官方发布元数据](https://huggingface.co/datasets/allenai/qasper/blob/2614dfd2cfc0da26351d38e2f193eda7791970df/dataset_infos.json)：

| 压缩包 | 字节 | SHA-256 |
|---|---:|---|
| `qasper-train-dev-v0.3.tgz` | 10,835,856 | `a28fdf966db827bcee3d873107d6b6669864fb7ca8fbf73a192f5e39191bdb5a` |
| `qasper-test-and-evaluator-v0.3.tgz` | 3,865,061 | `72a52a41193e2838b8074f80ac074b94f956b84886c36a61c58a7df4171bdd72` |

下载器只提取指定的普通 JSON 成员，不按压缩包中的任意路径解包。它会拒绝长度或摘要不符的文件。只计算本地摘要不足以确认来源，因此这里同时核对发布方给出的值。

## 5. 数据使用与结果解释

官方数据集页标示 CC BY 4.0；底层论文仍有各自的权利归属，不能据此认定全部原始 PDF 均可商业再分发。本项目保留来源与研究评测用途，数据下载目录、数据库和完整运行快照不随源码分发。公开评测选摘按数据卡标示的 CC BY 4.0 保留来源和变更说明，见 [数据归属](../eval/release/ATTRIBUTION.md)。本地发布门禁中的 `dataset_rights_review_pass` 未完成审查时为 `null`。

QASPER 有人工参考答案，不代表本系统的输出已经过人工审阅。自动 token F1、引用匹配和状态符合各自只说明一层效果；真实可上线结论仍须结合 [发布评测协议](RELEASE_EVALUATION_PROTOCOL.md) 的人工、运维和数据权利门禁。


公开基准的额外限制：本项目没有训练或微调模型，论文级隔离只约束本次开发/测试划分；无法核实Qwen等基座模型的预训练语料是否已经包含这些公开论文或QASPER问题。因此可以称外部人工参考评测，不能称模型从未见过的秘密业务盲测。真正发布前仍需要来自目标用户、经授权且独立冻结的新问题与人工验收。
