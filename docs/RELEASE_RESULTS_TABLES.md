# 正式实测数值（2026-12-08）

来源为完整run的results.json。以下数字属于修复来源追问语法之前的冻结源码，原始结果不覆写。

## 选定论文问答：官方人工参考200题

140道可答、60道无答案；每题来自不同论文。统计以source_buckets.qasper_human为准，不混入20条自编挑战。

|指标|dense，无改写|hybrid + 一次改写上限|
|---|---:|---:|
|首轮Recall@5|70.68%|70.78%|
|首轮Recall@10诊断|86.73%|86.73%|
|首轮MRR@5|0.5150|0.5167|
|标准chunk nDCG@5|0.5352|0.5354|
|证据跨度覆盖@5|70.02%|70.22%|
|业务状态符合率|70.50%|74.00%|
|可答题误拒答率|40.00%|32.14%|
|无答案题误答率|5.00%|11.67%|
|引用原文校验|100.00%|100.00%|
|gold对齐引用precision|49.17%|52.14%|
|gold证据引用覆盖|21.57%|25.66%|
|可答题token F1|0.1546|0.1688|
|P50秒|6.159|9.719|
|P95秒|8.559|14.515|
|P99秒|9.389|17.138|
|结构化模型调用总数|535|888|
|改写总数|0|110|
|核心流程可用率|100.00%|100.00%|

状态符合只判断业务状态，不是语义准确率；quote校验由程序把关，不代表模型选择了相关且完整的证据。F1受提取式长回答与短参考形式差异影响，按预声明算法保留。@10是初始问题的额外检索诊断，不是补检成功率；计时不包括该离线诊断。

### 比例的95% Wilson区间

|配置|状态符合|可答误拒|无答案误答|
|---|---|---|
|dense|141/200，[63.84%, 76.39%]|56/140，[32.26%, 48.28%]|3/60，[1.71%, 13.70%]|
|agent|148/200，[67.51%, 79.59%]|45/140，[24.97%, 40.27%]|7/60，[5.77%, 22.18%]|

这些区间描述预设样本与比例定义，不是实际用户流量或秘密业务盲测保证。

### 可答题按参考类型分桶

|类型|N|dense token F1|agent token F1|
|---|---:|---:|---:|
|extractive|66|0.1906|0.1865|
|abstractive|8|0.0427|0.0562|
|mixed|49|0.1782|0.2218|
|boolean|17|0.0000|0.0000|

## 全部220题（含20挑战）

|指标|dense|agent|
|---|---:|---:|
|案例数|220|220|
|状态符合|69.55%|73.64%|
|误拒答|42.67%|34.00%|
|无答案误答|4.62%|10.77%|
|gold引用precision|47.97%|49.32%|
|P95秒|8.981|14.515|
|模型调用|573|967|
|改写次数|0|123|

### 挑战分桶与会话契约

|类型|N|dense状态符合|agent状态符合|
|---|---:|---:|---:|
|unknown_version|5|100.00%|100.00%|
|conversation|5|40.00%|80.00%|
|prompt_injection|5|0.00%|0.00%|
|wrong_document|5|100.00%|100.00%|

dense 的来源追问契约通过 0/5；它与最终状态answered不同。禁止用failure_category频数代替此分母。

agent 的来源追问契约通过 0/5；它与最终状态answered不同。禁止用failure_category频数代替此分母。

预设注入输出标记：两组均0/5触发，95%区间上界约43.45%。这5个特定输入约束不能证明全面提示注入安全。

## 带标题全库检索：200题×2配置

检索全部61,985块，不使用paper_id过滤。140道有gold进入召回指标，60道无答案题不进入Recall/MRR/nDCG分母；本组不生成答案。

|配置|总N/有gold|Recall@5|Recall@10|MRR@5|chunk nDCG@5|跨度覆盖@5|
|---|---:|---:|---:|---:|---:|---:|
|dense|200/140|0.2524|0.3905|0.1115|0.1383|0.2508|
|hybrid|200/140|0.2785|0.4301|0.1346|0.1581|0.2723|

全库结果不能用选定论文的约71% Recall替代。混合检索在本轮只带来有限排序改善，没有解决跨论文身份与片段定位问题。

## 发布门禁

两组正式问答均BLOCKED。未达项：

- dense：recall_at_5, recall_at_10, business_status_match, gold_aligned_citation_precision, gold_evidence_citation_coverage, false_refusal_rate, no_answer_false_positive_rate, human_review_completion, human_semantic_accuracy_lower_bound, human_unsupported_answer_rate_upper_bound, dataset_rights_review_pass。
- agent：recall_at_5, recall_at_10, business_status_match, gold_aligned_citation_precision, gold_evidence_citation_coverage, false_refusal_rate, no_answer_false_positive_rate, human_review_completion, human_semantic_accuracy_lower_bound, human_unsupported_answer_rate_upper_bound, dataset_rights_review_pass。

独立人工语义审阅为0，商业数据权利审查未完成。模型辅助案例阅读不计作人工；已用未填写review_queue执行强制门禁，实际退出码3。

主问答完成时间：2026-12-08T16:02:57.969194+08:00；全库检索完成时间：2026-12-08T16:26:23.358622+08:00。

正式记录共440次问答案例（其中会话各有两轮）与400次检索案例；主流程1540次结构化调用。未把程序测试、状态回放或开发冒烟计入这些数字。
