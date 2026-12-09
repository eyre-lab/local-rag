# 中文网页使用说明

先按 [运行说明](DEPLOYMENT.md) 安装环境、启动 Ollama 和下载模型。在仓库根目录运行自带 PDF 样例：

```powershell
.\.venv\Scripts\python.exe -m app.cli serve --input examples/pdf --library-dir library/examples --index-dir data/examples --port 8000
```

打开 http://127.0.0.1:8000/，右上角“使用教程”可查看操作步骤；开发调试页为 http://127.0.0.1:8000/docs 。首次检索或创建会话会准备索引，需要等待 embedding，源码不附预建数据库。

## 第一次提问

1. 在左侧搜索标题或文件名，选择一份文档。
2. 输入具体问题，如“worker.timeout_seconds 默认是多少秒？”。
3. 展开回答下方的原文证据，核对内容是否支持结论。
4. 有有效引用时，可以追问“对应原文在哪一章节？”或“在哪一页？”。新主题需明确写出内容。

切换文档、选择全部文档或新建对话后，旧论文的引用不会作为新主题来源。全库问题应尽量带完整标题；选定论文问答与全库检索是不同任务，效果分开报告。

页面状态保存在当前页面内存，刷新页面会开始新会话；服务可能继续保留本地日志。网页没有账号系统或跨设备聊天同步。

## QASPER 与个人 PDF

QASPER 必须先按 [QASPER 说明](QASPER_CORPUS.md) 下载和建库，再运行：

```powershell
.\.venv\Scripts\python.exe -m app.cli --config config.qasper.json serve --corpus-dir datasets/qasper/corpus --index-dir data/qasper/index --port 8000
```

论文库引用提供章节、行号与原文跨度，**没有原始 PDF 物理页码**。可以选择 *From English To Foreign Languages: Transferring Pre-trained Language Models* 后提问 `What languages are the model transferred to?`，但实际是否作答取决于证据判断，示例不保证每次成功。

个人 PDF 放入 `inbox/` 后，先停止其他服务，再运行 `python -m app.cli serve --port 8000`（使用已安装项目的虚拟环境 Python）。页面会显示当前模式；PDF 模式点击“导入 PDF”会扫描输入目录并准备索引，论文库的刷新列表不会导入 `inbox`。

## 如何理解结果

| 界面状态 | 含义 |
| --- | --- |
| 找到相关证据 | 返回经原文/位置校验的片段，仍需核对相关性与完整性 |
| 需要补充信息 | 问题、版本或上一轮引用不足以确定范围 |
| 证据不足 | 检索与限次补检后仍无充分证据，不等于服务故障 |
| 服务暂不可用 | 模型、索引或文件访问错误，按提示检查后重试 |

运行中不要重复发送同一问题；大库初始化与模型推理需要时间。处理详情用于查看检索和调用过程，日常使用无需处理 JSON。文档与推理请求在配置的本地环境运行。

网页可用不代表质量门禁通过。历史界面回归验证过论文选择、证据展开、来源追问和窄屏布局；这些功能检查不增加正式独立测试集的质量成绩，真实能力与失败见 [实测报告](RELEASE_RESULTS.md)。
