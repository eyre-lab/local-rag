# 可复查的评测协议 v2

本项目把评测分成检索质量、工作流行为、证据可追溯性和待人工审阅的答案语义。它们各自有分母和限制。`rubric_fact_coverage=1` 只表示预先列出的字符串要点出现了；额外捏造一句话仍可能通过这个指标。因此运行结束时 `unsupported_answers=null`、`semantic_accuracy=null`，不能把“自动检查没发现”写成“没有幻觉”。

## 数据来源与标注

- `corpus/v1.md`、`corpus/v2.md` 是自编 AsterQueue 技术手册，内容是虚构软件的确定配置约定，不是真实业务资料。
- `eval/v2/dataset.json` 有 96 条公开、可复查的案例，dev 48 条、test 48 条。案例和标注由代码生成并校验原文 span；没有经过独立人工盲标。
- `source_kind=self_authored_synthetic_technical_manual`、`annotation_status=machine_authored_source_verified_owner_review_pending` 明确保留这一来源，不能改称真实用户标注或生产基准。
- 两个划分共用被检索的手册，按 `group` 划分问题主题：dev 包括重试和迁移、退避、商业信息缺失、版本澄清；test 包括超时、幂等、部署、诊断、未覆盖功能、未知版本澄清。同一事实的同义问法、相关的重试与迁移放在同一组。
- 这验证了声明的主题组互斥，没有做到知识层面的绝对语义隔离；也不是按全新文档划分的域外测试。测试集公开可读，不能宣称独立隐藏测试。
- 未进行微调或模型训练。dev 用于运行调试；冻结配置后才运行 test；若根据 test 修改系统，下一轮必须标注为受测试反馈影响，并新增冻结案例，不能继续称原结果为首次测试。

每条标注字段：

| 字段 | 含义 |
|---|---|
| `id/group/split/type` | 稳定 ID、主题组、dev/test、案例类型 |
| `question/version` | 输入及显式版本；没有版本时测试澄清行为 |
| `answerable/expected_status` | 预期能否由给定语料回答，及 answered / insufficient_evidence / need_clarification |
| `required_facts` | 要点名和允许的原文字符串替代项，大小写/空白/反引号归一后做包含判断 |
| `gold_evidence` | doc_id、version、section、quote、字符 start/end、source_sha；quote 必须等于原文 `[start:end]` |
| `conversation` | 两轮输入。先问事实，再问“对应原文在哪一章节”，评测最终溯源回复并保留两轮记录 |
| `conversation_assertions` | citation_followup、零新增 LLM/embedding 调用的行为约束 |
| `source_kind/annotation_method` | 自编来源、自动校验且待人工复核的标记 |

覆盖配置键与术语、版本特定值、跨版本对比、无答案、版本澄清、两轮出处追问。96 个案例来自很小的语料，多个问题共享章节；样本并不独立，不能只根据案例总数推断统计可信度。章节粒度的金标易于人工检查，也会使检索任务偏容易。

当前主评测只使用公开自编语料，不包含个人资料。PDF 的页码/章节链路由项目的 PDF 合成样本与服务测试覆盖；此 v2 主数据的 Markdown 金标不提供 PDF 页码。因此主数据的版本检查不能证明真实 PDF 页码整体准确率。若补充真实公开技术 PDF，先做来源许可/文档 SHA/page/quote 清单，再单独记录数据来源和标注审阅情况。

## 数据校验

在项目根目录用 PowerShell：

```powershell
.\.venv\Scripts\python.exe -m evaluation.dataset --validate eval/v2/dataset.json
.\.venv\Scripts\python.exe -m pytest tests/test_evaluation_v2.py -q
```

校验 ID 唯一、安全 ID、字段、答案状态一致、组间划分、原文 span 和 SHA、章节和版本存在、字符串要点确实得到金标支持。任何错误使 CLI 退出码为 1；成功打印总数与划分。若真正修改手册，必须先检查标注，再显式重新生成，不能在每次评测前静默适配金标：

```powershell
.\.venv\Scripts\python.exe -m evaluation.build_dataset
```

## 对照实验设计

| 参数名 | 含义 | 检索 | 最大查询改写 |
|---|---|---|---:|
| dense / B0 | 单次检索工作流对照 | 纯 dense | 0 |
| hybrid / B1 | 单次混合检索工作流对照 | dense + 词项融合 | 0 |
| agent / B2 | 完整工作流 | 同一 hybrid | 1 |

三种方式均保留相同的证据判定、证据选择、引用验证和支持性校验；版本范围、模型、每个版本的 top_k、分块和证据预算相同。它们是**受控工作流消融**，不是“不做任何判别直接生成”的朴素 RAG。B0→B1 主要比较检索；B1→B2 比较一次受限改写。不能把所有变化笼统归因于 Agent。

`--retrieval-only` 只执行真实 embedding 与检索；此时 agent 等于初次 hybrid 检索，没有改写收益可供比较。跨版本问题每个版本最多取 k 条，全部方式采用相同规则。

评测使用实际 Ollama 模型返回。仅实际计算过的查询向量在同一运行的内存中缓存并跨方式共享，缓存键含 embedding 模型与文本；生成结果不缓存、不固定、不替换。记录真实请求数和 cache hit。由于方式按顺序运行，共享 embedding 缓存可能降低后面方式延时；P50/P95 是这个缓存协议下的本机观测值，不是无缓存公平吞吐基准。需要严谨时延比较时，可分别以单 mode 新进程运行，并报告冷/热状态。

单元测试为了验证算术、无模型的分支契约和边界而构造返回值。它们不参与真实模型准确率统计；真实结果标识与固定返回测试分开保存。

## 运行命令

先启动 Ollama，确保配置中的生成模型、embedding 模型已存在。本机能力和模型 digest 由每次 run 的记录给出。

```powershell
# 先验证 dev 运行管线；limit 用主题轮询选取，避免只取列表最前面一个主题
.\.venv\Scripts\python.exe scripts/evaluate_v2.py --split dev --modes dense hybrid agent --limit 4 --output-dir eval/v2/runs/my-dev-smoke

# 冻结配置后的完整 test 检索对照
.\.venv\Scripts\python.exe scripts/evaluate_v2.py --split test --modes dense hybrid agent --retrieval-only --output-dir eval/v2/runs/my-test-retrieval

# 完整 test 端到端对照，每个 mode 48 个案例
.\.venv\Scripts\python.exe scripts/evaluate_v2.py --split test --modes dense hybrid agent --output-dir eval/v2/runs/my-test-e2e
```

支持 `--dataset`、`--corpus-dir`、`--index-dir`、`--gate`、`--rebuild`。`--limit` 必须大于零。输出目录非空时拒绝写入；省略 `--output-dir` 时生成时间戳/随机后缀目录。不会覆写旧评测报告。需要让 CI 按门禁退出时加 `--enforce-gates`，任一方式不通过或超改写预算返回退出码 3。通常首次真实运行因为人工未审而不能通过全套门禁，这是明确的状态，不是执行崩溃。

## 指标定义与限制

### 检索

金标证据单元由 doc_id/version/section 和字符 span 确定；当前生成器选取章节正文为 span。命中要求同一文档、同一版本、章节包含关系、字符区间重叠；如果金标含 page_number 则还要求页码相同。重复命中同一单元不重复计分。

- Recall@k = 前 k 条覆盖的金标证据单元 / 金标单元总数。
- MRR = 首个相关块排名倒数，无命中为 0。
- nDCG@k = 按排名折损的二元相关增益 / 理想增益；重复单元的后续命中增益为 0。
- 跨版本问题先分别计算每个金标版本的 top_k 指标，再对版本取均值；最后在有金标的案例之间做宏平均。无答案和澄清案例不进入检索指标分母，`retrieval_eligible_n` 会单列。

它是章节/位置相关性指标，不保证该块单独包含完成回答所需全部事实。尤其金标 span 很大时，少量重叠仍可算命中；答案缺要点由下游指标和人工审阅补充。

### 端到端

| 指标 | 分母与含义 |
|---|---|
| status_accuracy | 全部案例；实际 status 是否与预期一致，不能当答案语义正确率 |
| rubric_fact_coverage | 有要点案例中，允许字符串出现在 answered 回复的要点比例，再做案例宏平均；拒答的要点得 0 |
| citation_validity | 全部返回引文；使用与服务相同 `app.sources.validate_existing_citation` 验证真实文件、SHA、位置、原文 quote；没有任何引文时为 null |
| citation_page_version_validity | 单条记录中，引用版本在金标版本集合的比例；实际 PDF 页映射由共享校验器验证。主 Markdown 集没有页码分母，不能称 PDF 页准确率 |
| citation_gold_alignment | 返回引文与该问题金标单元对齐的比例；说明证据位置相关，不证明引文蕴含回复 |
| correct_refusal_rate | 预期 insufficient_evidence 案例中，实际也如此的比例 |
| false_refusal_rate | 可回答案例中，实际 insufficient_evidence 的比例；澄清/运行不可用另看状态与失败类型 |
| answerability_false_positive_answers | 预期不可直接回答（含澄清）却 answered 的自动计数；只反映标签冲突，不是完整幻觉检测 |
| answers_without_citations | answered 却无引文的数量 |
| unsupported_answers | 自动阶段为 null；必须完成注明身份类型的人工审阅后才能给出人工判定计数 |
| semantic_accuracy | 自动阶段为 null；有人工审阅后按已审案例算比例，同时报告覆盖率和审阅来源 |
| P50/P95 seconds | 案例级端到端耗时；会话案例包含两轮，普通案例包含一轮。含真实调用和本进程 cache 协议影响 |
| llm_calls / embedding_requests / embedding_cache_hits | 前者是服务逻辑记录的 LLM 调用；后两者是运行内实际 embedding 请求与命中数。逻辑 embedding_calls 可能与实际请求数不同 |

所有自动指标、引用检查和模型支持性判定都不能证明答案没有额外无据主张。报告同时提供错误样例和人工审阅队列，不能只展示一个“综合正确率”。

## 门禁、人工回填和失败闭环

`eval/v2/gates.json` 在运行前声明，逐次冻结 SHA 与内容：样本数至少 20、Recall@k 至少 0.8、状态符合率至少 0.8、引文有效率 1.0、无无引文回答、误拒率不超过 0.25、P95 不超过 60 秒；此外要求 `unsupported_answers=0` 且人工审阅覆盖 100%。必需指标 null 一律不通过。小样例只能证明可运行，不能通过样本门禁。检索专项只适用样本数与检索指标门禁，不能解释为端到端通过。

不要事后为了通过本次结果而放松阈值；若调整，创建新 gate 配置、说明原因、重新运行并并列报告。延时阈值是本机工程目标，不是行业标准。

真实运行输出 `review_queue.json`，先复制它再逐条读原文和回复，填：

```json
{
  "semantic_correct": true,
  "unsupported_answer": false,
  "reviewer": "实际审阅者署名",
  "reviewer_kind": "human_owner",
  "review_note": "逐条核对答案全部主张与所引版本原文；说明遗漏、错误或充分依据"
}
```

`reviewer_kind` 允许 `human_owner`、`independent_human`、`model_assisted`。Codex/LLM 自动看结果必须记 `model_assisted`，不能记为人工。模型辅助复核不计入人工覆盖率，不会解锁语义门禁。人工署名只是本地自报，程序无法验证身份；本人复核也不是独立盲评。统计时必须报告审阅来源。

```powershell
Copy-Item eval/v2/runs/my-test-e2e/review_queue.json eval/v2/runs/my-test-e2e/my-reviews.json
# 人工编辑 my-reviews.json 后，另存聚合结果；不覆写原始 records/results
.\.venv\Scripts\python.exe -m evaluation.review --run eval/v2/runs/my-test-e2e --reviews eval/v2/runs/my-test-e2e/my-reviews.json --enforce-gates
```

得到 `reviewed-results.json`，记录原始结果与审阅文件 SHA，保留 raw results。部分人工审阅只给已审比例，unsupported_answers 继续 null，全量门禁继续不通过。独立人工比例另列；可以导出 owner review 结果，但不能换名为独立人工准确率。

`failures.json` 的归因用于选择下一次改动：`unavailable` 是服务/索引/文件故障；`retrieval_miss` 是首轮金标未召回；`grader_false_reject` 是已经召回但证据判定拒绝的候选；`semantic_checker_reject` 是模型支持性检查拒绝；`citation_or_schema_validation` 是引文/结构校验故障；`incomplete_rubric` 是缺少字符串要点；另有状态、澄清、会话契约与改写预算违规。它们是自动诊断候选，不是人工根因证明；例如一个首轮漏检而后续补检成功的案例可能仍得到正确结果，不能简单统计为最终失败。

一次迭代应当是：dev 发现问题 → 阅读原始证据与轨迹、核实归因 → 修改一个明确机制 → 重跑 dev 和相关回归 → 冻结配置/数据/阈值 → test 对照 → 人工复核 → 留下新旧结果和改动说明。不要根据测试题特例写答案，也不要用固定模型分支测试替代真实模型评测。

## 可复现产物

每次目录包含：

- `run.json`：输入/模型 digest、配置、数据和门禁 SHA、Git HEAD（没有 Git 时 null）、平台、索引快照与代码逐文件 SHA、协议限制。
- `source/`：本次 app/evaluation/scripts Python 文件、config 和 requirements 按字节冻结，不只留 hash。
- `dataset.snapshot.json`、`gates.snapshot.json`、`corpus/`：本次题目、阈值与文档快照。
- `records/<mode>/<case>.json`：实际问题、原始模型回复、全部 trace、来源/引用和会话轮次；检索专项保存实际命中块。
- `results.json`：每条指标与聚合，逐案例写入可保留中断前结果；完成标志是 `completed_at`。
- `summary.md`：真实运行汇总；`failures.json`：自动归因；`review_queue.json`：等待有署名的审阅。

重新跑时须使用冻结配置、语料、模型 digest 和依赖；模型输出仍可能波动。本机测一次得到的是一次观测，不应写成保证值。无 `completed_at` 的中断结果应注明未完成，不和完整对照混用。
