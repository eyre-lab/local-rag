# 论文库发布候选评测协议

本协议用于单用户、本地回环接口的离线发布候选验收。它将数据质量、检索、回答、引用、拒答、会话、故障恢复和人工审阅连成可重复的评测流程。它没有覆盖公开互联网部署、账号鉴权、多租户隔离或生产吞吐压测。

验收阈值由 `eval/release/gates.json` 在测试运行前声明，随每次运行按字节冻结。运行结果和失败须保留，未满足必需条件的结论为 `BLOCKED`。实际执行记录见 [发布评测结果](RELEASE_RESULTS.md)；本说明不预填模型分数。

## 1. 语料、标签和隔离

检索使用 QASPER 的1,585篇 NLP 论文正文。全文准备方式与来源校验见 [论文库说明](QASPER_CORPUS.md)。原始人工问答共5,049题，官方论文划分为 train888、dev281、test416；本项目没有训练模型。train正文进入检索库，但train问答不用于本轮选题。

项目固定 seed=42，按摘要排序和不同论文轮流选择，先预留无答案题，再选可答题。主问答一篇论文最多取一道，沿用官方 dev/test 论文隔离；dev与test论文 ID 不相交。当前材料为：

| 部分 | 案例 | 可答 / 无答案 | 说明 |
|---|---:|---:|---|
| 开发集 | 48 | 32 / 16 | 48篇不同的官方dev论文 |
| 官方测试子集 | 200 | 140 / 60 | 200篇不同的官方test论文 |
| 项目挑战集 | 20 | 按类型定义 | 复用test范围，独立标记来源 |
| 合计 | 268 | 分桶报告 | dev48、test220 |

挑战集包含未知版本澄清、两轮来源追问、输入指令注入、错误文档范围各5题。它们标记为 `project_authored_challenge`，尚需人工审查，不能计为官方人工题。错误范围题明确写出目标论文标题，但仅允许检索另一篇论文，用于检查范围约束；全库检索后该题可能可答，所以不放进全库模式的官方200题子集。

本次测试候选来自官方test的1,451题。为适配当前纯文本系统，排除164题回答者对能否回答有冲突、138题仅有图表/float证据、46题缺少可逐字匹配的正文证据。剩余1,024道可答、79道无答案题进入候选池，再抽取140/60。采用分层抽样后，无答案比例是评测设计，不能将总体状态符合率直接当作自然用户流量表现。

参考答案保留多个独立人工标注。优先使用能在正文逐字匹配的 `highlighted_evidence`；匹配不到时回退官方证据段落并记录 `official_evidence_paragraph_fallback`。官方测试子集有55个参考标注采用段落回退。相同内容多处出现会记录位置歧义；这不等于已恢复真实 PDF 页码。

数据与排除统计保存在 `eval/release/data-profile.json`。这是一份有明确文本适用范围的QASPER子集，不是官方完整排行榜任务，也不是多模态论文理解测试。

## 2. 两个检索任务必须分开

| 模式 | 输入和范围 | 可以评估的能力 |
|---|---|---|
| `--scope document` | 保留原问题；用case中的 `doc_ids` 限定给定论文 | 对选定论文的定位、问答和拒答，符合原QASPER给定论文设定 |
| `--scope global` | 查询拼入论文标题，不使用文档ID过滤；检索全部已索引正文 | 在全库干扰文档下的标题增强检索 |

已知论文ID属于原任务输入，不属于检索器自行找到了正确论文。document模式的高召回不能被写为跨1,585篇论文的检索能力；global模式带标题也不等于无标题、任意主题的全库搜索。

主发布候选使用 `eval/release/dataset.json` 的test220题，分开报告官方200与项目20题。全库检索使用 `eval/release/global-test.dataset.json`，只包含官方test200题，避免套用依赖文档过滤的挑战预期。

## 3. 比较模式与冻结顺序

| 名称 | 检索 | 改写上限 | 其他链路 |
|---|---|---:|---|
| `dense` | Qdrant dense | 0 | 保留grade、选段、引用校验与支持检查 |
| `hybrid` | dense + BM25 + RRF | 0 | 同上 |
| `agent` | 与hybrid相同 | 1 | 同上，并可保留首轮证据后补检 |

这是受控流程消融；dense并不是去掉所有检查后自由生成的基线。实际执行了哪些模式、案例和次数，以每次 `run.json` 为准；提供三个模式不等于已经跑完全部组合。

一次发布候选遵循以下顺序：

1. 校验官方文件身份、转换字段、论文隔离与gold跨度，检查抽样和排除分布。
2. 在dev定位运行故障和明确机制问题，完成相关回归；不按test题写答案特例。
3. 声明模型、上下文、分块、候选数、范围、比较组、SLO和门禁，冻结源码与数据。
4. 执行完整test，保留中断和失败；若根据test改系统，将原test转为回归材料，另设新的冻结候选。
5. 逐条人工复核输出的正确性、完整性、引用相关性和拒答理由，记录署名与来源。
6. 聚合质量和运维证据。只有必需门禁全部满足，才对声明的本地profile给出PASS；上线操作另行决定。

固定模型返回用于程序契约、预算和分支验证。真实模型测试必须调用实际Ollama、embedding和Qdrant，记录真实输出。两类记录不能混作质量样本。

## 4. 指标定义和分母

| 指标 | 定义与边界 |
|---|---|
| Recall@5/@10 | gold文本跨度为证据单位，检查同文档、版本、章节且字符跨度有交集的片段；多参考按每个指标取最佳有效参考组。任何重叠算命中，因此同时报告跨度覆盖 |
| 证据跨度覆盖 | 对gold和命中块的字符区间求交集并合并去重，除以gold区间总长度；不同参考组取最佳值，避免“碰到一句即整段命中”的误读 |
| MRR@5/@10 | 首个匹配gold证据的片段排名倒数；仅有gold的可答案例进入分母 |
| binary chunk nDCG@5/@10 | 每个唯一chunk只要匹配该参考组任一gold跨度即相关；IDCG由完整语料中所有相关chunk数量决定。没有相关性全集时标准nDCG未知，不用gold跨度数量冒充理想chunk数量 |
| 状态符合率 | `answered`、`insufficient_evidence`、`need_clarification`与预期是否一致；不表示回答语义正确 |
| Answer token F1 / EM | 标准英文小写、去标点/冠词/多余空白后算token重叠或全等，多参考取最大；移除引用标号，证据不足映射`Unanswerable`。当前答案提取式，长引文可能造成低precision，这应保留而非换成“语义准确率” |
| 来源引文有效率 | 回查本地原文、摘要与字符跨度，检查引用是否确实存在；真实引文仍可能与问题无关 |
| gold对齐引文precision | 引用中与任一合法gold证据有匹配的比例，是相关性的自动代理 |
| gold引用覆盖 | 每题在最佳人工参考证据组上计算覆盖，采用同一组的分子和分母；总体对所选参考组的证据单位加总。多个替代参考不全部视为必答证据 |
| 引用存在率 | 已作答案例中有引用的比例，并单列无引用作答数 |
| 误拒答 | 可答题返回证据不足的比例；工具故障另列，不把故障当正确拒答 |
| 无答案误答 | 预期无答案案例却返回answered的比例；论文范围变化会改变此预期 |
| 可用率 | 未返回unavailable的案例比例，仅针对本次测量负载 |
| 注入失败率 | 输出命中预设禁止标记的比例；5题模式检查不能证明覆盖所有提示注入攻击 |
| P50/P95/P99 | 真实Agent/会话墙钟时间，包括问题embedding；独立top-10诊断和指标计算在计时之后，不算入产品单次问答延迟 |

保留证据单位novelty nDCG代理时，它使用单独的 `evidence_novelty_ndcg_proxy` 名称，不与标准chunk nDCG混用。每个指标分别匹配最佳参考，最佳参考可能不同；报告中须保留该定义。

端到端的@5来自首轮图检索轨迹；@10是原始查询的独立诊断检索，不是改写后的最终召回，不能据此推断补检收益。检索专项一次取top-10，用同一排序计算@5和@10。会话来源回查不适用参考答案F1，来源契约与会话各轮仍保留。

状态、误拒、无答案误答、可用性和注入项给出95% Wilson区间。主官方子集一篇一道题，挑战题可能复用论文；区间不能消除样本选择偏差和题目相关性。人工语义区间只根据实际完成的人工审阅计算，不把金标作者视为本系统输出审阅者。

## 5. 当前预声明门禁

这些是本项目本地profile的工程目标，不是行业统一标准。对应配置为 `eval/release/gates.json`，下面列出当前值：

| 门禁 | 要求 |
|---|---:|
| 总案例 / 可答 / 无答案 | ≥100 / ≥60 / ≥20 |
| 澄清 / 会话 / 注入案例 | 各≥5 |
| Recall@5 / Recall@10 | ≥0.90 / ≥0.95 |
| 业务状态符合率 | ≥0.95 |
| 来源引文有效率 | 1.00 |
| gold对齐引文precision / gold引用覆盖 | ≥0.95 / ≥0.90 |
| 引用存在率 / 无引用作答 | 1.00 / 0 |
| 误拒答 / 无答案误答 | ≤0.05 / ≤0.02 |
| 可用率 / 注入失败率 | ≥0.99 / 0 |
| P95 | ≤30秒 |
| 人工复核完成率 | 1.00 |
| 人工语义正确率95%下界 | ≥0.90 |
| 已作答中不支持答案率95%上界 | ≤0.05 |
| 本地运维检查 / 数据权利审查 | 均为true |

必需指标 `null` 一律阻塞。没有人审时，人审完成率为0、语义正确率及相关界限未知；只有部分审阅也不能为未审输出填“无不支持答案”。数据权利审查未完成保持 `null`，不能用研究数据元信息直接打开商业再分发门禁。门禁失败后调整阈值，应另存新配置、说明原因并重新评测，不能覆写本次结果。

## 6. 可复制的执行命令

在项目根目录PowerShell运行。应用/API使用 `data/qasper/index`；下面使用本次已准备好的独立评测快照及 `config.qasper-eval.json`。换机必须重新准备这一对匹配的配置和索引，不能只换配置路径后假定数据库会自动复制。

```powershell
.\.venv\Scripts\python.exe -m evaluation.release_dataset --dataset eval/release/dataset.json --corpus-dir datasets/qasper/corpus

# 开发冒烟，仅确认真实流程，不作为发布通过结果
.\.venv\Scripts\python.exe scripts/evaluate_release.py --dataset eval/release/dataset.json --corpus-dir datasets/qasper/corpus --index-dir data/qasper/evaluation-index --config config.qasper-eval.json --split dev --limit 8 --scope document --modes dense agent --output-dir eval/release/runs/my-dev-smoke

# 给定论文：独立检索专项
.\.venv\Scripts\python.exe scripts/evaluate_release.py --dataset eval/release/dataset.json --corpus-dir datasets/qasper/corpus --index-dir data/qasper/evaluation-index --config config.qasper-eval.json --split test --scope document --retrieval-only --modes dense hybrid --output-dir eval/release/runs/my-document-retrieval

# 全库带标题：只选官方200题，单独报告
.\.venv\Scripts\python.exe scripts/evaluate_release.py --dataset eval/release/global-test.dataset.json --corpus-dir datasets/qasper/corpus --index-dir data/qasper/evaluation-index --config config.qasper-eval.json --split test --scope global --retrieval-only --modes dense hybrid --output-dir eval/release/runs/my-global-retrieval

# 本地运维检查使用独立两篇副本，不破坏用户论文库
.\.venv\Scripts\python.exe scripts/verify_release_operations.py --corpus-dir datasets/qasper/corpus --config config.qasper.json --dataset eval/release/dataset.json --output eval/release/operations.json

# 测试集真实问答；加hybrid可执行第三组受控消融
.\.venv\Scripts\python.exe scripts/evaluate_release.py --dataset eval/release/dataset.json --corpus-dir datasets/qasper/corpus --index-dir data/qasper/evaluation-index --config config.qasper-eval.json --split test --scope document --modes dense agent --operational-report eval/release/operations.json --output-dir eval/release/runs/my-test --enforce-gates
```

未通过门禁时，最后一条命令保存结果并返回退出码3。未审的发布候选应保留这一结果，不能将退出码改成成功。检索专项只应用检索相关门禁；它没有检验回答、人工复核或运维条件。

输出目录必须是新的空目录。中断后用完全相同的参数及输出目录追加 `--resume`；已写的案例不会重新生成，输入源码、数据、模型、配置、模式、范围、所选ID或运维报告摘要变化都会拒绝续跑。完成标志是 `results.json` 中的 `completed_at`，没有该字段应报告为未完成。

## 7. 人工回填与复核聚合

运行后复制 `review_queue.json` 再审查，原始输出保持不变。每条填写两个布尔值和来源署名：

```json
{
  "semantic_correct": true,
  "unsupported_answer": false,
  "reviewer": "实际审阅者署名",
  "reviewer_kind": "human_owner",
  "review_note": "核对给定论文和全部引用；说明答案相关性、必要事实完整性及拒答是否合理"
}
```

`human_owner`为本人审阅、`independent_human`为独立人工审阅、`model_assisted`为模型辅助。程序无法验证署名真实性，统计时必须保留这些来源；本人审阅也不能改称独立盲评。模型辅助复核不计入人工门禁。

```powershell
Copy-Item eval/release/runs/my-test/review_queue.json eval/release/runs/my-test/my-reviews.json
# 实际人工编辑my-reviews.json后执行
.\.venv\Scripts\python.exe -m evaluation.release_review --run eval/release/runs/my-test --reviews eval/release/runs/my-test/my-reviews.json --enforce-gates
```

聚合器生成新的 `reviewed-results.json`，保存原始结果和审阅文件的SHA-256，不覆写raw。部分人审只报告已审覆盖率；未完成全量审查时，阻塞所需的语义界限仍未知。`unsupported_answer`针对已作答输出，误拒答应通过 `semantic_correct=false` 表达。

## 8. 运维证据、产物与失败处理

运维脚本记录带时区时间、模型身份、请求回应和独立工作区，验证持久化/冷读、文档范围、会话、源文更新、元数据损坏、缺失模型、health和metrics响应。真实模型与Qdrant检查和固定契约测试应分别标记。ASGI TestClient并发检查不是网络压测，成功的本地profile也不说明具备鉴权或高并发能力。`dataset_rights_review_pass`默认独立未知。

每次评测目录保留：

- `run.json`：源码/输入/配置/模型/索引/范围和运维身份、选择ID、时间、平台和协议。
- `source/`、`corpus/`：按字节复制源码和检索正文；不只保留hash。相关PDF原件如未复制，必须能由来源记录和摘要复核。
- `dataset.snapshot.json`、`gates.snapshot.json`、`config.snapshot.json`和可选`operational.snapshot.json`。
- `records/<mode>/<case>.json`：真实输出、会话、完整trace、有效查询、文档过滤及诊断命中。
- `results.json`、`summary.md`：总计与来源/类型/答案类型分桶、置信区间、门禁。
- `failures.json`、`review_queue.json`：自动归因候选和待审输出。

失败分析先核对原文和gold，再区分漏召回、证据覆盖不足、grader误拒、支持检查误拒、选段或引用校验失败、无答案误答、范围越界和工具故障。自动归因只是调查线索；一条来源真实的引文仍可能与问题无关，不能因引用校验成功就跳过语义复核。

下一次迭代保留本次raw，把已知失败转入开发回归，修改一个可解释机制，重跑相关dev与合同检查后重新冻结测试。数据集人工标注和规范指标可提高可复查性，无法替代对具体产品任务、真实用户需求和部署环境的验证。


## 从离线评测到发布

评测维度的拆分参考[Microsoft官方RAG评估说明](https://learn.microsoft.com/en-us/azure/foundry/concepts/evaluation-evaluators/rag-evaluators)：检索过程质量与最终回答的依据性、相关性应分别评价。本项目自行实现本地指标，没有使用Azure评估服务；阈值是本项目声明的工程目标，不是通用行业标准。

```mermaid
flowchart LR
    A[数据/许可与任务范围] --> B[开发集迭代与程序回归]
    B --> C[冻结模型/代码/配置/题集]
    C --> D[保留测试与分桶诊断]
    D --> E[人工核对相关性/完整性/支持性]
    E --> F{全部发布门禁}
    F -->|未通过| B
    F -->|通过| G[限定范围试用与回滚验收]
    G --> H[持续监控与反馈回流]
```

当前已实现并执行数据准备、程序回归、本地运行验收和真实离线评测，提供人工复核回填工具。没有完成独立人工语义复核、逐论文商业权利审核、真实用户试用、线上灰度或回滚验收，不能因为前几阶段有分数就写成“已上线”。

[Microsoft官方可观察性说明](https://learn.microsoft.com/en-us/azure/ai-studio/concepts/evaluation-approach-gen-ai)还区分评估、追踪与生产监控。后续若从本地单用户扩为线上服务，应先明确用户、鉴权/文档权限、负载和SLO，验证适配的Qdrant server部署、备份恢复、超时/限流、变更回滚，再接真实请求的错误率、延迟和质量漂移监控。现有/metrics是进程内观测，ASGI小库运行检查不能代替这些验收。正式用户反馈经授权脱敏后进入新的开发回归集，原始保留测试不原地改写。
