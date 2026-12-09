# 代码与面试导读

本页帮助读者从问题、实现和证据理解项目。个人贡献应按实际参与说明；下面描述的是仓库实现，不代替个人开发经历或工时记录。

## 五分钟阅读路线

1. **问题与约束**：文档版本可能冲突，回答需要位置可回查；模型只使用本地证据。先看 [README](../README.md) 的链路和失败结果。
2. **入库契约**：读 [ingest.py](../app/ingest.py) 和 [sources.py](../app/sources.py)。为什么文件内容摘要、PDF 物理页和字符跨度要一起保留？
3. **检索与预算**：读 [retrieve.py](../app/retrieve.py)、[context.py](../app/context.py)、[graph.py](../app/graph.py)。看文档范围过滤、RRF、整块裁剪和一次改写的边界。
4. **状态与故障**：读 [conversation.py](../app/conversation.py)、[webapi.py](../app/webapi.py)。来源追问重新校验引用；模型/索引故障与证据不足走不同状态。
5. **效果与代价**：看 [QASPER 实测](RELEASE_RESULTS.md) 的官方 200 题、全库检索与失败桶，再挑一条程序测试复现契约。

## 一次请求如何经过代码

| 阶段 | 入口 | 应能解释的行为 |
| --- | --- | --- |
| 命令与工作区 | `app/cli.py`、`app/paths.py` | CLI 选择 PDF 或结构化语料；`RAG_HOME` 把工作区与安装包位置分开 |
| PDF 导入 | `app/ingest.py` | 文本覆盖、页标签、章节线索、摘要、原文跨度；扫描页有缺口报告 |
| 运行时准备 | `app/library.py`、`app/corpus_runtime.py` | 文档变化检查、索引准备和旧会话失效 |
| 持久化 | `app/index.py`、`app/vector_store.py` | 模型/语料摘要决定快照；Qdrant payload 与本地审计快照一致性校验 |
| 检索 | `app/retrieve.py` | 文档/版本过滤；dense 与 BM25 候选由 RRF 融合；不是直接相加异尺度分数 |
| 问答图 | `app/graph.py` | 范围解析、证据判定、限次改写、选择原文和支持性判断，统一调用预算 |
| 引用与会话 | `app/sources.py`、`app/conversation.py` | 回读原文验证引用；纯来源追问不再次调用 LLM/embedding |
| 接口 | `app/webapi.py`、`app/static/` | FastAPI、中文 UI、请求校验、健康检查、会话记录 |
| 评测 | `evaluation/`、`scripts/evaluate_release.py` | 标签校验、来源/配置冻结、逐题记录、分桶指标和不可静默通过的门禁 |

## 如何准确描述实现边界

可以围绕真实代码说明：“在 LangGraph/Ollama 基线上实现了文档入库与来源映射、范围过滤、混合检索、有界补检、会话 API 和可复核评测。”其中 LangGraph、Qdrant 和模型本身是上游组件，来源见[第三方声明](../THIRD_PARTY_NOTICES.md)。

演示时建议从自带 PDF 开始：选择一版手册，问一个配置值，再追问页码；然后问文档没有提供的内容，观察明确终止。演示成功只能证明该条案例，不能替代外部评测。

## 常见技术追问

### 为什么不用一个向量 Top-K 直接生成？

配置键、参数名和版本号既有语义也有精确匹配需求，因此加入 BM25 并用 RRF 融合。文档/版本过滤防止把不同事实域混在一起。但这些设计是否有效仍取决于实验：全库 Recall@5 仅从 25.24% 到 27.85%，仍是明显短板。

### 有真实引用为什么还会答错？

程序校验的是引用确实来自当前文档与位置；相关性、完整性与问题意图是另一层判断。QASPER 官方 200 题中，引文原文/跨度有效率为 100%，gold 对齐引用 precision 仅为 49.17% / 52.14%。同一模型做证据判断和支持性检查还可能共同犯错。

### 改写一定值得吗？

这轮比较的是 dense 无改写与 hybrid + 一次改写的组合，未隔离改写单独作用。官方可答题误拒从 40.00% 降为 32.14%，同时无答案误答从 5.00% 升为 11.67%，P95 从 8.559 秒增为 14.515 秒。效果、错误风险和成本应一起看。

### 为什么来源追问不让模型再答一遍？

上一轮引用已经包含文档、跨度和位置。`ChatSession` 识别纯来源追问后重新读源文核验，直接给出处，可以避免模型猜位置并减少调用。若出现新主题名，会重新检索；文档变更会清空旧上下文。

### 六万多块意味着已经验证生产规模吗？

只验证了这次本地数据与模型实验。Qdrant local 采用精确检索，单路径单进程；未验证 server/HNSW、互联网吞吐、账号鉴权或多租户。语料规模也不是模型一次上下文长度。

### 测试通过和质量门禁通过有什么区别？

离线测试固定模型输出以验证程序契约；真实评测使用 Ollama/Qdrant 衡量模型行为。独立人审、数据权利与质量阈值缺失时，发布门禁保持 BLOCKED。开源研究代码可以保留这些失败，但不能写成已完成生产验收。

## 可以现场复现的验证

以下均在仓库根目录运行，Python 命令按系统替换。模型服务无需启动。

```powershell
# 图路由、引用与失败状态
.\.venv\Scripts\python.exe -m app.cli fixture recovery

# PDF 位置、持久化、会话和文档范围
.\.venv\Scripts\python.exe -m pytest -q tests/test_pdf_sources.py tests/test_conversation.py tests/test_webapi.py

# 自编标签的来源、跨度、主题划分校验
.\.venv\Scripts\python.exe -m evaluation.dataset --validate eval/v2/dataset.json
```

若讨论后续改进，应以“下一步实验”说明，例如先提高全库候选召回，再独立对照 hybrid 无改写与 hybrid 有改写，补独立语义人审。以上均不是当前已完成成绩。
