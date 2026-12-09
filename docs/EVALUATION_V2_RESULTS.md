> 公开范围：本页是历史实验报告；逐题数据与运行记录未公开。汇总数值见 `../eval/PUBLIC_RESULTS.json`，不能仅凭本页逐题复核历史实验。

# V2 实际运行结果（2026-12-07）


> 公开源码仅附可公开的汇总与选摘；本文标为“本地留存”的完整运行记录未随仓库分发。历史数值保持原结果，复现应生成新的记录。

> 历史冻结报告：本文真实 PDF 演示使用当时的中文样例。公开整理重新生成了不嵌入系统字体的英文 PDF，未用新样例重跑模型，也未改写本文成绩。区别见 [公开 PDF 说明](../examples/README.md) 与 [PUBLICATION.md](../PUBLICATION.md)。

本轮已经完成工程实现、真实数据库和模型运行、公开 PDF 的 HTTP 演示。**端到端质量门禁未通过**：误拒答较多、无答案测试中出现一次错误作答，且没有独立人工语义复核。本文保留失败，不用引用有效率代替答案准确率。

## 1. 实际环境与配置

Windows 10 Pro 22H2、Python 3.13.5、RTX 3090 24576 MiB；LangGraph 1.2.24、Qdrant client 1.20.0、FastAPI 0.165.2、PyMuPDF 1.26.7。依赖实装后执行 `pip check` 无冲突。模型均已下载到本机 `.runtime/models`，通过本地 Ollama 使用：

| 项目 | 实际值 |
|---|---|
| Qwen | `qwen2.5:7b-instruct-q4_K_M`，digest 前缀 `845dbda0ea48` |
| BGE-M3 | `bge-m3:567m-fp16`，digest 前缀 `790764642607`，1024 维 |
| Qwen 请求上下文 / 输出 | 8192 / 900，temperature=0，seed=42 |
| 实际驻留上下文 | Qwen 8192；BGE-M3 4096 |
| 检索 | 每路候选12、每个版本 top-5；Cosine + BM25 + RRF |
| 数据库 | Qdrant embedded local，持久化、精确检索，一个操作系统进程 |
| 有界问答 | 最多1次改写、7次结构化模型调用；单请求180秒、图预算300秒 |

三组测试于北京时间 14:45:48–14:52:10 执行。471次真实结构化调用的最大记录 `prompt_eval_count=1852`，`done_reason` 均为 `stop`。这确认本次短文档负载可运行，不证明8192上下文的极限性能或任意长问题都不会截断。

GPU 在评测中途 14:49:10–14:52:10 采样180次，间隔约1秒：整卡已用显存7586–7696 MiB，观测最高约7.52 GiB。包含桌面和其他进程，采样可能漏峰，不能称为Qwen单独显存或完整测试峰值。随后 `/api/ps` 报告 Qwen `size_vram=5148633988`、BGE-M3 `689187061` 字节；这是服务报告的当前驻留数值，与整卡采样口径不同。原始依据见 模型状态（`../eval/v2/verification/models.json`，本机生成或未随仓库发布） 和 GPU观测（`../eval/v2/verification/gpu.json`，本机生成或未随仓库发布）。

## 2. 数据、冻结与比较协议

- 公开语料：两版自编 AsterQueue 技术手册，共14 chunks；不是实际商业产品资料。
- 96题：dev48、test48，按主题组分开。全体86题可答、7题证据不足、3题需澄清；test为44可答、3无答案、1澄清，包含1条两轮来源追问案例。
- `python -m evaluation.dataset --validate eval/v2/dataset.json` 实际返回有效96题。校验源文跨度、摘要、事实表达与组隔离，不等于独立人工标注。
- 开发阶段先运行4题×3模式真实冒烟，再冻结测试输入、配置、阈值、模型digest与源码，跑完test48×3。正式结果是144次案例运行，其中会话案例各有两轮。
- B0 dense、B1 hybrid、B2 agent：三者都保留grade/select/verify。B0/B1禁用改写，B2最多一次；属于受控流程消融，并非与无约束基础RAG的完整比较。
- query embedding 在单次评测run内共享真实结果缓存；模型生成从不固定或缓存。按dense→hybrid→agent执行，延迟受预热和缓存顺序影响，不能当成独立冷启动性能对照。
- 题目同源自编、gold多为整节，部分主题在早期开发时已出现；test是本次声明的主题组保留划分，不是从未接触过的外部盲测。

完整冻结材料与结果：test全量（`../eval/v2/runs/test-full-20261207/run.json`，本地留存）、逐题指标（`../eval/v2/runs/test-full-20261207/results.json`，本地留存）、失败集合（`../eval/v2/runs/test-full-20261207/failures.json`，本地留存）、待复核队列（`../eval/v2/runs/test-full-20261207/review_queue.json`，本地留存）。源码、corpus、dataset和gate在同一run目录保留按字节快照。最终缓存校验等维护改动以当前源码和回归记录为准，原测试结果不因维护而覆写。

## 3. 检索专项：96题×3模式

真实调用BGE-M3并查询Qdrant。86道有gold的案例进入检索指标分母；无答案及澄清不用于召回分数。多版本问题按版本分别计算，再对案例宏平均。

| 模式 | 总案例 / 有gold | Recall@5 | MRR | nDCG@5 |
|---|---:|---:|---:|---:|
| dense | 96 / 86 | 1.0000 | 0.6000 | 0.7024 |
| hybrid | 96 / 86 | 1.0000 | 0.9428 | 0.9577 |
| agent首轮 | 96 / 86 | 1.0000 | 0.9428 | 0.9577 |

在小库中，dense top-5本就能取到正确章节，混合检索主要改善首位排序。语料每版本只有7个块、gold跨度较宽，Recall@5容易饱和；不能外推大规模召回。检索专项没有执行改写，agent与hybrid相同是协议预期。

来源：检索专项真实记录（`../eval/v2/runs/retrieval-20261207/results.json`，本地留存）。

## 4. 测试集端到端：48题×3模式

| 指标 | B0 dense | B1 hybrid | B2 agent |
|---|---:|---:|---:|
| 首轮 Recall@5（44有gold案例） | 100% | 100% | 100% |
| 首轮 MRR | 0.6473 | 0.9773 | 0.9773 |
| 首轮 nDCG@5 | 0.7381 | 0.9832 | 0.9832 |
| 预期状态符合 | 37/48（77.08%） | 36/48（75.00%） | 37/48（77.08%） |
| 必要事实字面覆盖 | 76.74% | 74.42% | 76.74% |
| 可答题误拒答 | 10/44（22.73%） | 11/44（25.00%） | 10/44（22.73%） |
| 无答案题正确拒答 | 2/3 | 2/3 | 2/3 |
| 无答案题却作答（自动代理） | 1 | 1 | 1 |
| 引用来源/跨度校验 | 36/36 | 35/35 | 36/36 |
| 已回答却没有引用 | 0 | 0 | 0 |
| 延迟P50 / P95，秒 | 2.385 / 3.244 | 2.559 / 3.224 | 2.740 / 5.965 |
| 结构化模型调用总数 | 141 | 141 | 189 |
| 改写总数 | 0 | 0 | 13 |
| 完成独立人工语义复核 | 0 | 0 | 0 |

“状态符合”只判断answered/insufficient/clarification；字面事实覆盖在43道适用的直接可答题上按题平均，会话来源回查不算事实生成。引用校验验证真实原文和位置，不证明回答了问题。人工语义正确率未测，`unsupported_answers=null`；不能据此声称“准确率100%”或“零幻觉”。

本次混合排序改善没有直接转化为整体答题状态改善。B2相对B1恢复了 `idempotency-06`，但与B0整体状态数相同，并增加48次模型调用和P95延迟。只能主张观察到这一案例的恢复，不能称Agent全面优于dense。

三组门禁均FAIL：状态符合率低于预设80%，以及人工复核完成率0、unsupported指标未测。其余已测工程门禁通过。实际用未填写的review队列执行 `evaluation.review --enforce-gates`，退出码为3；见 门禁执行记录（`../eval/v2/verification/gates.json`，本机生成或未随仓库发布）。没有降低阈值来制造通过。

## 5. 一条成功、一条失败和一次补检

**成功 `timeout-01`**：问“AsterQueue v1的单次任务超时默认是多少秒？”；范围v1，混合召回超时章，Grade充分，Selections选择30秒原句，程序验证第16行跨度，Support通过。`resolve → retrieve → grade → generate → verify`，3次调用、0改写、1.781秒。原文与回答一致，引用对应v1，避免读到v2的20秒。

成功原始轨迹（`../eval/v2/runs/test-full-20261207/records/agent/timeout-01.json`，本地留存）

**误拒答 `idempotency-02`**：问“v1默认去重窗口为多少小时？”；原文确有24小时且首位召回，Grade充分、Selections已摘出24小时，但Support误判“没有具体小时数”。改写补检后再次被拒，最终insufficient。`resolve → retrieve → grade → generate → verify → rewrite → retrieve → grade → generate → verify → stop`，7次调用、1改写、5.671秒。自动归因为semantic_checker_reject；Codex对原文辅助核对确认是验证器过严，不应称为正确的保守拒答。

失败原始轨迹（`../eval/v2/runs/test-full-20261207/records/agent/idempotency-02.json`，本地留存）

**真实补检恢复 `idempotency-06`**：问v1投递语义。B1被Support拒绝；B2首次同样拒绝，改写后选择更完整原文，Support通过，返回“至少一次投递”，7次调用、1改写、5.562秒。正确证据首轮已被召回，因此恢复不应被描述成解决了真实漏召回。

补检原始轨迹（`../eval/v2/runs/test-full-20261207/records/agent/idempotency-06.json`，本地留存）

**必须保留的错误作答 `missing_features-02`**：问Kafka消息桥接参数，手册没有Kafka桥接内容；三组却摘出退避参数并通过Support。引文本身完全真实，但语义无关。它直接说明同一模型的grade和verify可能共同误判，原文摘录只能约束内容出处，不能保证问题相关性。后续应在dev中扩展跨主题难负例和独立复核，再建立新的冻结测试集；本轮没有按该test题写特殊规则。

错误作答轨迹（`../eval/v2/runs/test-full-20261207/records/agent/missing_features-02.json`，本地留存）

以上说明属于Codex辅助分析，未计入独立人工语义准确率。

## 6. PDF、API与回归

两份公开PDF均由自编Markdown生成，每份7页，带目录和可提取中文文本；已用Poppler渲染全部14页，检查版式，并核对提取文字。

真实启动 `app.cli serve --port 8001 --input examples/pdf --library-dir library/examples --index-dir data/examples`，通过HTTP访问真实Qdrant和Ollama，执行 `scripts/verify_v2_http.py`：**59项检查全部通过**。包括：

- 两份PDF导入、模型/库就绪、文档清单、OpenAPI、集合清单。
- dense/hybrid文档ID过滤和位置payload。
- 询问v2超时，真实返回20秒，定位`asterqueue-v2.pdf`物理第4页、`03 超时设置`。
- 连续追问“在哪一页”“对应哪个章节”，引用不变，LLM调用0；幂等主题定位第6页。
- 询问云厂商托管服务，明确证据不足；无联网补答。
- 会话清空、非法k返回422、未知会话404、request-id及metrics。

这59项是同一次演示的接口/行为断言，不是59道独立质量题。完整回应与检查见 HTTP实测（`../eval/v2/verification/http.json`，本机生成或未随仓库发布）。临时8001服务已停止，避免占用本地Qdrant；用户按README启动8000即可验证。

历史开发环境另有本地功能联调，未计入正式独立问答样本数；个人资料与问答日志不随仓库分发。

全套 `pytest -q`：**123 passed、1 skipped，9.92秒**。跳过项为环境不允许创建Windows符号链接；其他路径限制用例仍执行。测试覆盖原文位置、版本、会话、模型分支、Qdrant真实本地读写、缓存失效/损坏向量、删除最后PDF释放库、配置、API和评测门禁。大部分生成输出为固定返回，不能计为真实模型质量成绩。见 回归输出（`../eval/v2/verification/tests.txt`，本机生成或未随仓库发布）。

另单独跑5种固定分支：补检成功answered；无结果/bad quote/不支持均insufficient；工具失败unavailable。它们是路由验证，不计入真实模型题数，见 固定分支记录（`../eval/v2/verification/fixed-branches.json`，本机生成或未随仓库发布）。

## 7. 工程验收与当前限制

本机完成editable安装、CLI入口运行、wheel/sdist构建，源码归档按白名单排除私人文档、权重、虚拟环境、数据库和私人日志。提供CI、Dockerfile和Qdrant Compose配置；**GitHub云端CI、Docker、Qdrant server、HNSW、Linux和其他Python版本没有执行实测**。也没有OCR、持久会话恢复、鉴权、多租户或并发吞吐结论。

源码归档已解压到另一个目录，确认导入的是解压副本的app而非原源码，重跑数据集校验和全套测试，结果仍为123通过、1跳过（10.43秒）。该检查复用本机已安装依赖，不等于新电脑或干净环境安装验收。移位回归输出见 归档验证（`../eval/v2/verification/relocated-tests.txt`，本机生成或未随仓库发布）。归档内有逐文件SHA清单，ZIP校验通过；本地交付文件为 `dist/traceable-local-rag-source-0.2.0.zip`，由 `scripts/package_source.py` 可重建。

可运行工程与可复查评测闭环已交付；当前模型回答质量应作为迭代起点，不能将门禁FAIL的版本描述成生产验收通过。最优先改进是标注更细的gold跨度、增加独立文档与难负例、人工审查相关性/完整性，随后再比较替代verifier或受约束摘要，保留现有测试作为回归集。
