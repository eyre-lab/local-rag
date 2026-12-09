# 公开 PDF 演示样例

`pdf/asterqueue-v1.pdf` 与 `pdf/asterqueue-v2.pdf` 是自编虚构 AsterQueue 手册的英文演示版本，生成器为 [scripts/make_example_pdfs.py](../scripts/make_example_pdfs.py)，修订标识为 `public-english-base14-v1`。

本次公开整理使用 PDF 标准 Helvetica / Helvetica-Bold 字体，不嵌入 Windows 系统字体程序。v1/v2 的超时默认值分别为 30/20 秒，重试计数、迁移错误与故障说明保持示例语义；每节一物理页并提供书签，v2 第 4 页为 Timeout settings。

**这些 PDF 在公开整理时重新生成，和历史 V2 模型评测中的中文 PDF 不是同一份字节输入。** 历史 59 项 HTTP 演示和页码/章节描述对应原样例；没有把它们改记为新英文样例的质量成绩。本次只对新样例执行离线解析、页码/书签、事实与字体嵌入检查，模型质量需要另建运行记录。

在仓库根目录重建：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[pdf-examples]"
.\.venv\Scripts\python.exe scripts/make_example_pdfs.py
```

生成器的输入文字在脚本内，只使用自编内容，不读取个人 PDF、外部数据、系统字体或本地路径。运行项目本身不需要 ReportLab。英文问题如 `What is the default worker.timeout_seconds in AsterQueue v2?` 可直接用于演示，实际是否回答由模型证据判定决定。
