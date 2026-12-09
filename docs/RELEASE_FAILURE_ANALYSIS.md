# QASPER 发布测试：案例辅助复核


> 公开源码仅附可公开的汇总与选摘；本文标为“本地留存”的完整运行记录未随仓库分发。历史数值保持原结果，复现应生成新的记录。

本文是 **Codex 辅助阅读分析（model-assisted）**，不是独立人工审阅，不提供整体语义准确率，也不解锁任何人工门禁。案例来自已冻结的 `test-document-20261208` 运行；分析只读取原始记录和源文，不改问题、原始标签、模型、检索参数或门禁。这里只用必要短摘录说明问题，不复制论文全文。

该运行仍在生成后续记录时开始本分析。样例是按现象选择的诊断案例，不是随机质量样本，不能用本文件中的成功/失败数量估计总体比例。自动 `failure_category` 只提供候选归因，以下结论另外核对了选段、源文和各节点决策。

## 1. 已召回正确模型描述，但充分性判断拒绝

**案例 `qa-adc4e0d51ef7381512b2`，dense。** 问题：*What translation models are explored?*；论文 *Can Neural Networks Learn Symbolic Rewriting?*，范围 `qasper-1911-04873`。

官方参考包括“NMT architecture BIBREF10”“LSTM with attention”。源文 `Experiments` 章在字符 `[5288,5460)` 明确描述：`based on LSTMs ... and implementing the attention mechanism`。首轮 dense 第4块 `92d3b9d0906657260ac3` 包含完整句子，原始记录的 Recall@5 和证据跨度覆盖都为1。

Grade 将该块列为相关证据，却输出 `sufficient=false`，理由是“没有明确列出探索的具体翻译模型”。之后没有执行 Selections/Support；B0 禁用改写，最终 `insufficient_evidence`。记录为1次模型调用、0次改写，问答耗时5.008秒。

自动归因是 `grader_false_reject`；对照完整候选和官方参考后，本辅助分析确认：在本题约定下，具体模型架构已经明确，错误主要发生在充分性判断，不能归为漏召回。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-adc4e0d51ef7381512b2.json`，本地留存） · [本机源文](https://arxiv.org/abs/1911.04873)

## 2. 数量原句已经选出，Support仍拒绝

**案例 `qa-ee0d1f92e7a77abc7bb7`，dense。** 问题：*How many songs were collected?*；论文 *Transcribing Lyrics From Commercial Song Audio: The First Step Towards Singing Content Processing*，范围 `qasper-1804-05306`。

`Acoustic Corpus` 章区分两个阶段：先收集130首，过滤后剩110首。官方参考同时保留130和110的表述，说明题目的数量口径有一定歧义；不应掩盖这种标注差异。

本次首轮召回完整覆盖两种参考证据。Grade判充分，Selections已经摘出 `we collected 130 music-removed ... English songs` 和 `The remaining 110 pieces ...` 两句。但Support输出“不支持”，理由是“证据只提到收集了130首……未提及总数”，最终拒答。3次模型调用、0改写，6.990秒。

自动归因是 `semantic_checker_reject`。辅助阅读确认这里不能说“没有数量证据”；更合理的回答应明确区分初始收集量和过滤后保留量，并分别引用。该判断与未来人工审阅仍须分开计数。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-ee0d1f92e7a77abc7bb7.json`，本地留存） · [本机源文](https://arxiv.org/abs/1804.05306)

## 3. 真实内容被模型改了一个字母，原文校验正确拦截

**案例 `qa-2fb7b353e65d328a2293`，dense。** 问题：*What is the relationship between location and emotional valence?*；论文 *Enhanced Twitter Sentiment Classification Using Contextual Information*。

源文 `Introduction` 中的地点与情绪关系已在首位候选出现，官方证据跨度覆盖为1，Grade也判充分。Selections额外选择了 `Temporal` 章的句子，把源文 `the closer the day of week ...` 的首词改成 `The closer ...`；它不再是对应chunk的逐字子串。程序触发 `validation_error`，最终拒答，未运行Support。2次模型调用、0改写，7.573秒。

自动归因 `citation_or_schema_validation` 与记录相符。此例在业务上是可答题未答出，但引用校验履行了它的契约，不能简单归为“校验器过严所以关闭校验”。更直接的改进方向是在开发集验证精确选段、减少不必要的附加引文，或研究由程序解析起止索引；不能在本次test看到结果后静默放宽匹配规则。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-2fb7b353e65d328a2293.json`，本地留存） · [本机源文](https://arxiv.org/abs/1605.05195)

## 4. 同一自动分类也可能是选段错误，而非验证器误拒答

**案例 `qa-2940b672dcf584773e5a`，dense。** 问题询问多语言设置用了多少种语言；论文 *Multilingual and Unsupervised Subword Modeling for Zero-Resource Languages*。

人工参考分别回答10、16、6：正文分别描述最多10种训练语言、6种评估语言，以及二者合计。它们不是同一个数量口径，后续人工裁决应要求回答把口径讲清楚。首轮已有覆盖官方参考的候选，但Selections选择的是对另一项既有研究的描述：七或十种高资源语言，外加另一组评估语言。

Support拒绝该选段，自动分类仍是 `semantic_checker_reject`。辅助核对认为，这不能直接计为“Support无理由拒绝正确答案”：选段先把 `Background and Motivation` 章中的他人实验当作本论文设置，Support阻断本次选段有合理基础。模型给出的拒绝理由也没有清楚指出“他人研究”这个关键差异，所以应把选择错误和检查解释不充分分开记录。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-2940b672dcf584773e5a.json`，本地留存） · [本机源文](https://arxiv.org/abs/1811.04791)

## 5. 一条有完整证据落点的成功案例

**案例 `qa-96ba57dd751967bcd3c4`，dense。** 问题：*Which language learning datasets are used?*；论文 *Multi-task Learning for Low-resource Second Language Acquisition Modeling*，范围 `qasper-1908-09283`。

首轮正确证据排名第1。Grade判充分，Selections摘录Duolingo SLA建模共享数据及三组语言学习者的原句，程序验证源文字符 `[15725,15994)`，Support通过，最终 `answered`。引用落在 `Experiments ::: Datasets and Settings` 章、第95行，原文匹配方式为exact。3次模型调用、0改写，6.169秒。

本例状态匹配、引用来源、gold对齐和证据跨度覆盖均通过；多参考token F1为0.9474。它展示了“真实原文＋问题相关＋足以回答”同时成立的情形，但一个成功样例仍不能证明整体语义准确率。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-96ba57dd751967bcd3c4.json`，本地留存） · [本机源文](https://arxiv.org/abs/1908.09283)

## 6. token F1为零也不自动等于答案语义错误

**案例 `qa-088f47b748976f1d8c18`，dense。** 问题：*Did they build a dataset?*；论文 *Similarity measure for Public Persons*。官方两份参考都是 `Yes`，所给证据为作者收集Reuters英德新闻数据的描述。

系统摘录作者收集数据的原句，并正确引用 `Dataset and Data Collection` 章、字符 `[5017,5134)`、第35行。引文与官方证据一致，足以支持肯定回答；但最终提取式答案中没有字面上的 `Yes`，因此按token重合计算得到F1=0。

这说明提取式产品的输出形式与QASPER简短布尔参考可能不一致。F1仍应按预声明规则如实报告，并按题型分桶，不能看到零分后改答案或换算法；同时不能把F1直接改名为人工准确率。本辅助阅读判断仅适用于这一例，不替代全面人工语义审阅。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-088f47b748976f1d8c18.json`，本地留存） · [本机源文](https://arxiv.org/abs/1809.06083)

## 7. 无答案题：整体提速不能回答哪个部件贡献最大

**案例 `qa-16fed69235189afc54fd`，dense。** 问题：*Which part of their architecture provides the most speedup in comparison to existing approaches?*；论文 *Scalable Neural Dialogue State Tracking*，范围 `qasper-1910-09942`。保留的官方参考均为 `Unanswerable`。

系统摘录 `Introduction` 章中G-SAT整模型“over 15 times faster”的整体结论，引用位置为字符 `[4384,4670)`、第17行。Grade判充分、Support通过，最终answered；3次模型调用、0改写，6.049秒。Support理由只确认“模型显著减少延迟”，没有核对问题中的“哪一部分”和“最大贡献”两个约束。

辅助阅读另外核对了模型描述和 `Results and Discussion ::: Time Complexity Performance`：正文讨论共享编码器、简化模块、模型参数量及整体执行时间，但本次文本没有给出按部件独立量化的最大提速归因。本次引文更没有指出具体部件。即使整体15倍提速是论文真实结论，也不足以回答该问题；按限定证据应说明缺少对应部件归因，而不是用整体结果替代。

这是自动 `answerability_false_positive`，辅助分析确认其关键缺口在证据与问题槽位不匹配，Grade和Support共同漏掉了限定条件。引用逐字真实不能证明回答完整，也不能由这一例推导模型编造了“15倍”这个数字。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-16fed69235189afc54fd.json`，本地留存） · [本机源文](https://arxiv.org/abs/1910.09942)

## 8. 无答案题：一般算法描述不等于特定稀疏重叠场景的证据

**案例 `qa-4e2277886f58c84fde9c`，dense。** 问题：*How does their approach work for domains with few overlapping utterances?*；论文 *Pseudo Labeling and Negative Feedback Learning for Large-scale Multi-label Domain Classification*，范围 `qasper-2003-03728`。保留官方参考为 `Unanswerable`。

系统引用两条一般方法：利用负反馈降低错误域的置信度；将反复得到高置信度的域作为附加伪标签。引用分别位于 `Abstract` `[622,810)`、第5行和 `Introduction` `[2438,2689)`、第13行，均通过逐字原文校验。Grade和Support都通过，Support甚至称这些证据支持“少量重叠短语”的策略。最终answered，3次模型调用、0改写，7.053秒。

辅助阅读对照方法和实验章节：正文描述重叠域的一般训练设置、伪标签条件、整体数据规模及整体结果；本次两个引文都没有涉及“few overlapping utterances”这个限定场景，也没有提供相应分组分析。把一般方法当作针对该条件的结论，会使用户误以为论文已经研究了这个情形。该例因此是有真实引文的错误作答；本分析没有凭常识补充“可能仍能工作”或“提升会更小”等未获原文支持的推断。

自动 `answerability_false_positive` 与上述缺口一致。后续开发验证需要区分“文章出现同一主题词”和“证据覆盖问题所限定的条件”，而不能只检查引文有没有出现在论文中。

原始记录（`../eval/release/runs/test-document-20261208/records/dense/qa-4e2277886f58c84fde9c.json`，本地留存） · [本机源文](https://arxiv.org/abs/2003.03728)

## 下一轮应如何验证改进

1. 在新的开发资料中构造“明确写出模型/数量但验证器拒绝”的用例，并区分初始量、过滤后量、训练量和评估量；观察Grade与Support各自的错误率，不仅看最终状态。
2. 为Related Work与本文实验主体增加开发对照题，核对引用是否把他人的方法或数据移植给当前论文。
3. 针对多引文生成，验证每条摘录的精确位置及附加引文是否必要；保留原文校验，使数字、大小写、缺词及跨chunk拼接错误可见。
4. 将模糊数量口径和可答性争议交给有署名的人工审阅，记录选择哪个参考的理由。Codex辅助分析不能填充人工完成率。
5. 如把这些公开test失败加入回归或开发集，保留当前首次运行结果，并另建新的冻结保留题；不能继续称这些题为未见测试。修复须对所有预声明分桶重新测量，不能靠针对题目或阈值的规则让本轮过关。
