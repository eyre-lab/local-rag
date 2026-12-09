# QASPER 派生评测材料归属

本项目在本机准备 QASPER 派生题目、人工参考答案和证据选摘；它们不随本仓库发布。上游数据来自 **Allen Institute for AI (AllenAI) QASPER v0.3**。作者为 **Pradeep Dasigi、Kyle Lo、Iz Beltagy、Arman Cohan、Noah A. Smith、Matt Gardner**。

- 官方数据卡：[allenai/qasper](https://huggingface.co/datasets/allenai/qasper)
- 原始论文：[QASPER，NAACL 2021](https://aclanthology.org/2021.naacl-main.365/)
- 数据卡标示许可：[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)
- 官方包地址、大小与 SHA-256：source-downloads.json（`source-downloads.json`，本机生成或未随仓库发布）

本项目按官方数据卡标示的 CC BY 4.0 为这些派生材料保留署名和来源；它们不由仓库的 MIT 许可重新授权。正文论文仍归各自权利人，数据卡标示不等于已逐篇核实原始 PDF 的商业再分发权利。本仓库不分发完整原始包、完整论文正文或 PDF 集合。

## 本项目做了哪些改变

使用固定 v0.3 发布包，仅将 `title`、`abstract`、`full_text` 转为检索正文；问答、人工证据和图表标签不进入检索库。公开评测按官方 dev/test 论文划分选取文本证据可匹配子集，排除可答性冲突、图表专属与无法对齐的条目，保留多个参考答案、原 question/annotation ID、源文哈希和证据跨度。

本机生成的 `dataset.json` / `global-test.dataset.json` 含题目、答案与证据摘录；这些文件已从公开源码中排除。版本澄清、来源追问、输入注入和错误文档范围等挑战由本项目构造，与官方题目按 `source` 分桶。转换与抽题程序为 [prepare_qasper.py](../../scripts/prepare_qasper.py)，完整协议见 [RELEASE_EVALUATION_PROTOCOL.md](../../docs/RELEASE_EVALUATION_PROTOCOL.md)。

公开仓库仅保留数值汇总，不提供含引用或参考内容的逐题结果 JSON；本机研究产物仍应保留上游归属。未做独立人工语义复核，未完成逐论文商业权利审核，`dataset_rights_review_pass` 保持 `null`。这些材料用于复现与研究比较，不声称是完整 QASPER 排行榜提交或已通过生产发布验收。
