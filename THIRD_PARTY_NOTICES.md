# 第三方来源与许可

本项目是基于 LangChain / LangGraph 官方 RAG 示例思想重新组织的本地演示，不能将上游框架或原示例设计声明为本人原创。模型权重与已安装依赖另受各自许可证约束，本文件不替代它们随包提供的许可。

仓库 `LICENSE` 中的 MIT 授权针对本项目自有源码，不对第三方代码、依赖、数据或模型重新授权。

**PDF 解析强制依赖 PyMuPDF 1.26.7 / MuPDF，适用 GNU AGPL 或 Artifex 商业许可。** 许可信息见 [PyMuPDF 官方许可页](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright)。MIT 声明不能替代这些条件；使用、组合分发与部署须遵守上游适用条款。本仓库只发布项目源码，不捆绑 PyMuPDF/MuPDF 二进制、依赖源码或模型权重，也不据此声称整个组合产品均为 MIT。

当前 PDF 路径使用文字行坐标、页面标签、书签与字体线索；更换解析后端需重做来源映射和布局回归，本次发布没有为了改变许可说明而替换或削减这些能力。模型和其他依赖同样保留原许可。

公开样例 PDF 仅由自编 corpus 生成，不含用户资料。公开版本改用英文样例与 PDF 标准 Helvetica / Helvetica-Bold 字体，不嵌入系统字体程序；历史 PDF 演示与新样例的区别见 [examples/README.md](examples/README.md)。

## 可复核来源

| 来源 | 固定方式 | 本地副本 |
| --- | --- | --- |
| [Adaptive RAG Local Notebook](https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/rag/langgraph_adaptive_rag_local.ipynb) | 提交 `23961cff61a42b52525f3b20b4094d8d2fba1744` | `vendor/langgraph_adaptive_rag_local.ipynb` |
| [LangGraph MIT 许可](https://raw.githubusercontent.com/langchain-ai/langgraph/23961cff61a42b52525f3b20b4094d8d2fba1744/LICENSE) | 同一固定提交 | `vendor/langgraph-LICENSE` |
| [当前官方 Agentic RAG 教程](https://docs.langchain.com/oss/python/langgraph/agentic-rag) | 2026-11-30 访问快照，非固定提交 | `vendor/agentic-rag-current.md` |
| [LangChain 文档 MIT 许可](https://github.com/langchain-ai/docs/blob/main/LICENSE) | 2026-11-30 访问快照 | `vendor/langchain-docs-LICENSE` |

原始下载字节、SHA-256、URL、访问日期与时区见 `vendor/sources.json`。`vendor/fetch_sources.py` 用于重新获取；运行它会刷新当前教程快照及哈希，固定 Notebook 提交保持不变。`vendor` 内容用于来源审查，不参与 Demo 的问答语料或在线检索。

## 基线边界

固定提交采用 Ollama `llama3.2:3b-instruct-fp16`、本地 Nomic embeddings、SKLearnVectorStore；网页内容按 1000 token、200 overlap 分块，检索 `k=3`。图节点为 `retrieve`、`grade_documents`、`websearch`、`generate`，带问题入口路由、逐片段相关性判定，以及生成后的幻觉/问题匹配判定。任一片段判为无关会触发联网搜索，生成重试参数默认 `max_retries=3`。**该固定 Notebook 没有查询改写节点。**

当前教程采用 `MessagesState`、`StateGraph`、`ToolNode`，让模型决定是否检索，再由文档相关性条件边转向回答或 `rewrite_question`；示例使用 OpenAI 模型和 embeddings。该教程中的改写回路未显式限制为一次。

本项目新增或重写的本地 Markdown 加载、版本隔离、章节与行号引用、证据充分性判断、限次改写、补检合并、证据不足终止、日志与本地评测，应在 README 中分别说明。使用 LangGraph 的状态、节点和条件边，不能等同于自行开发 LangGraph。

## LangGraph 原始 MIT 许可全文

以下原文来自固定提交的 `LICENSE`，与 `vendor/langgraph-LICENSE` 内容一致。

```text
MIT License

Copyright (c) 2024 LangChain, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## LangChain 文档 MIT 许可全文

以下原文来自访问当日的文档仓库 `LICENSE`，与 `vendor/langchain-docs-LICENSE` 内容一致。

```text
MIT License

Copyright (c) 2025 LangChain

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```


## QASPER 外部论文问答数据

新增研究评测使用AllenAI QASPER v0.3，作者Pradeep Dasigi、Kyle Lo、Iz Beltagy、Arman Cohan、Noah A. Smith、Matt Gardner。来源为[官方机构数据卡](https://huggingface.co/datasets/allenai/qasper)与[原始论文](https://aclanthology.org/2021.naacl-main.365/)。官方发布包 URL 与校验摘要见 `eval/release/source-downloads.json`；完整下载清单由 `scripts/download_qasper.py` 在本地生成。

官方数据卡标示 CC BY 4.0。公开的派生评测题目、参考答案和必要证据摘录按该数据卡标示保留作者、来源、许可链接和转换/筛选说明，见 [eval/release/ATTRIBUTION.md](eval/release/ATTRIBUTION.md)。项目构造的挑战与官方标签分桶，不把第三方材料标为 MIT。

原始包、完整转换正文、完整运行快照和个人 PDF 不发布；评测标签及选摘并未被全部排除。数据卡不据此替每篇底层论文授予商业再分发权；原始 tar 未随附统一 LICENSE，因此不宣称逐论文商业权利审核已完成。发布验收的 `dataset_rights_review_pass` 保持 `null`。官方人工参考不意味着本地模型输出已被独立人工复核；本项目没有用这些数据训练或微调模型。
