# 验证材料

这些文件来自2026-12-07实际本地运行，使用公开自编语料。`http.json`为真实HTTP/Qdrant/Ollama演示；`tests.txt`为程序回归（模型多为固定）；`fixed-branches.json`全部固定返回；`models.json`为模型驻留与digest；`gpu.json`为中途每秒整卡观察，去掉GPU硬件UUID和逐进程明细；`desktop-account-check.json`记录实际桌面账号读新库及问答结果；`gates.json`保留未审队列执行门禁退出3。

原始正式质量运行目录为 `runs/test-full-20261207`，检索专项为 `runs/retrieval-20261207`；它们是维护者本地历史证据，完整运行快照未随公开仓库分发。汇总与解释见 [V2实测报告](../../../docs/EVALUATION_V2_RESULTS.md)。不要把程序测试数或演示断言数当成独立问答样本数。

公开版本 PDF 样例已在整理时改为英文标准字体版本；本目录历史 HTTP 记录仍对应原中文样例，不代表新样例已重跑模型。见 [样例说明](../../../examples/README.md)。
