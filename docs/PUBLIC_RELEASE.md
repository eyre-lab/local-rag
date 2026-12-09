# 公开源码边界

本仓库发布代码、合成样例、公开评测标签、来源和数值摘要。公开 PDF 在本次整理时改为标准字体英文样例，与历史模型评测输入不同，见 [样例说明](../examples/README.md)。

完整论文正文、原始数据包、个人资料、模型、数据库及会话日志需在本地准备，不随源码分发。

## 源码归档

`scripts/package_source.py` 使用根文件清单和按目录/扩展名列出的公开文件模式。除白名单外，还独立拒绝运行目录、隐藏缓存、数据库、二进制、密钥类文件和符号链接逃逸。新增材料必须先审查内容与许可，再扩展白名单。

`eval/release/runs/` 与 `eval/v2/runs/` 全部排除，包括其中的冻结源码、模型回应、review queue 和原文快照。对应的原始实验仍保留在维护者本地，公开汇总没有重算或改写正式成绩。公开 JSON 中出现的历史运行目录、源码哈希或模型 digest 是证据索引，不表示仓库附带完整原始运行。

`scripts/package_source.py` 只在本地生成 `dist/traceable-local-rag-source-<版本>.zip`，不会上传。包内 `SOURCE_MANIFEST.json` 包含所选文件的 SHA-256。Git 忽略、Docker 忽略和 sdist 的 `MANIFEST.in` 同样排除完整运行目录及本地资源；提交前仍应核对暂存文件列表。

## 评测材料

- `corpus/` 和 `examples/pdf/` 为本项目自编技术文档及合成 PDF。
- `eval/v2/` 为自编双版本语料的标签与历史验证摘要；固定返回测试与真实模型质量分开解释。
- `eval/release/` 保留 QASPER 派生题目、参考答案、证据选摘及必要来源/汇总。归属与改动详见 [ATTRIBUTION.md](../eval/release/ATTRIBUTION.md)。不把底层论文权利重新标为 MIT。
- `dataset_rights_review_pass=null` 与质量门禁 BLOCKED 保留原值。公开研究材料不等于逐论文商业再分发审核或生产验收完成。

## 依赖与许可

自有代码 MIT 见 [LICENSE](../LICENSE)。第三方示例、PyMuPDF/MuPDF、模型和数据各按自身条款；仓库不捆绑依赖二进制、模型权重或依赖源码，不代表使用和组合部署可忽略上游条件。详见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。
