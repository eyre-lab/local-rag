# PDF 导入、位置与连续会话

本项目处理有文本层的 PDF，不提供 OCR。首次使用先按 [运行说明](DEPLOYMENT.md) 安装 Python 依赖、启动 Ollama 并下载模型；公开源码自带 `examples/pdf/` 合成样例，不包含个人 PDF。

## 启动样例与个人目录

在仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -m app.cli chat --input examples/pdf --library-dir library/examples --index-dir data/examples
```

出现 `你 >` 后提问，例如“worker.timeout_seconds 默认是多少秒？”，然后问“在哪一页？”或“对应哪个章节？”。新主题应写明具体内容；引用存在不意味着相关性与答案完整性必然正确。

个人资料请放入自行创建的 `inbox/`，或通过 `--input` 指定已授权文件夹。`chat` 默认读取 `inbox/`，网页模式将子命令改为 `serve --port 8000`。Qdrant local 同一路径只开一个进程，API 与 CLI 不要同时占用。

```powershell
# 只提取 PDF 与位置映射，不调用模型或生成 embedding
.\.venv\Scripts\python.exe -m app.cli import --input inbox

# PDF 导入、建索引、单轮问答
.\.venv\Scripts\python.exe -m app.cli index --input inbox
.\.venv\Scripts\python.exe -m app.cli ask '文档介绍了哪些超时设置？' --input inbox
```

不带 `--input` 的 `index/ask` 使用 `corpus/` 自编 Markdown，不读取 `inbox/`。PDF 文档库统一使用 `local` 语料版本；PDF 正文里的 v1/v2 不会自动按 Markdown 双版本规则隔离，应选择具体文档或在问题中注明范围。

## 会话命令与更新

| 输入 | 行为 |
| --- | --- |
| `/files` | 文档、总页数与文本覆盖状态 |
| `/sources` | 重新验证上一答案的引用与位置 |
| `/reload` | 刷新导入和索引，清空上下文 |
| `/clear` | 清空主题与上一引用，历史日志仍保留在本地 |
| `/quit` | 退出；`/exit` 也可使用 |

程序在下一轮问题或库操作时检查文件内容指纹。新增、删除或修改 PDF 后刷新并清除旧上下文，避免沿用失效页码；这不是后台实时监听。处理期间源文再次变化时，需先保存文件再重试。

纯来源追问重新核验上一轮原文件、提取文本、映射和跨度，不调用 LLM 或 embedding。出现新主题的问题仍重新检索；上一题无有效引用、已清会话或刚切换文档时，需要先提供内容问题。规则式追问识别无法覆盖任意复杂指代。

## 保存的数据

| 默认路径 | 内容 |
| --- | --- |
| `inbox/` | 用户自行提供的原 PDF，不改写或删除 |
| `library/manifest.json` | 当前文档身份、哈希、提取与映射路径 |
| `library/import_report.json` | 导入成功/失败/需 OCR、页覆盖与警告 |
| `library/generations/<snapshot>/` | 提取 Markdown、逐页映射和快照报告 |
| `data/library/` | 分块、向量矩阵与索引元数据 |
| `runs/chat/<session_id>/` | 本地逐轮问题、路由、引用与调用记录 |

导入检查文件内容中的 PDF 标识；损坏、加密或无可检索文本不会伪装成成功。每个片段保存原文件 SHA-256、提取文本哈希、所属页、章节识别来源和字符跨度；映射包含页面尺寸、文本块和文字行边界框。

这些运行目录均不进入 Git 或公开归档。日志可能包含用户问题和原文，新增公开案例前应单独审核。

## 页码、坐标与章节

`page_number` 从 PDF 第一页起计为 1，是物理页序。`page_label` 是 PDF 中的标签，可能为罗马数字或书内编号；二者和纸面页脚数字都不能直接混用。

坐标来自与引文重叠的提取文字行，单位为 PDF points、原点在页面左上，是行级位置而非逐字形高亮。字符跨度对应规范化 Markdown，不是 PDF 二进制偏移；合成页标题不作为证据。

章节优先使用书签目录，后续可参考字体大小与标题样式。`section_source=outline` 表示书签，`font_heuristic` 表示含字体启发式，未识别为 `unknown`。同页多标题与跨页继承有位置映射，但复杂多栏、表格和标题样式仍需人工核对。

## 覆盖与许可边界

纯扫描文件报告 `requires_ocr`；混合文件保留可提取页，并标出 `unindexed_pages`。因此“证据不足”只针对当前已索引文本，不能据此断言未提取页面没有答案。即使全部页面有文本，召回与模型判定也可能漏检。

PyMuPDF/MuPDF 的 AGPL 或商业许可条件见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。当前解析接口使用页面坐标、标签和字体信息，替换解析后端需要重新验证来源契约，不能直接以纯文本提取效果替代。

程序回归见 `tests/test_pdf_sources.py`、`tests/test_conversation.py`；公开合成 PDF 的真实模型演示见 [V2 实测](EVALUATION_V2_RESULTS.md)。固定模型测试、开发演示与正式外部质量评测应分别解释。
