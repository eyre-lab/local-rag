# 本地发布候选运行检查

`scripts/verify_release_operations.py` 对两篇公开开发论文的独立副本执行运行验收。它调用真实 Ollama、真实持久化 Qdrant，并通过 FastAPI ASGI TestClient 访问实际应用；不会连接或更改主论文库的 Qdrant，不会停止现有模型服务。

```powershell
.\.venv\Scripts\python.exe scripts/verify_release_operations.py --corpus-dir datasets/qasper/corpus --config config.qasper.json --dataset eval/release/dataset.json --output eval/release/operations.json
```

输出文件默认不允许覆盖；复测请指定新文件名。工作区为 `data/qasper/operations-<随机ID>`，用继承父目录权限的普通目录，保留源副本、配置、向量、审计文件及会话记录供检查。文档embedding使用既有按模型digest和文本摘要缓存，原数据文件不改写。

检查内容：

- 真正落盘的Qdrant快照，父进程释放数据库后以独立Python操作系统进程重新加载。
- 篡改索引审计摘要后，冷加载必须拒绝；恢复原元数据后继续检查。
- 模型与文档就绪、doc_ids在dense/hybrid检索中生效、未知文档422和未知会话404。
- 一条真实模型请求运行时重复访问liveness/metrics，记录在途样本和延迟，要求这些观察样本小于1秒。
- 会话清空；修改操作副本的源文后刷新快照，旧来源不能继续回查。
- 临时选择一个确定不存在的模型标签，真实Ollama返回模型错误，接口应503/unavailable；不能把模型故障伪装成证据不足。随后恢复原配置。
- 请求关联ID存在。

这些是运行检查，不要求某条模型答案语义正确，质量由独立评测与人工审阅负责。`passed`只聚合这里的运行断言；输出始终带 `validity_scope=local_single_user` 和 `dataset_rights_review_pass=null`。后者仍阻塞数据权利门禁，运行成功不能代替逐论文商用再分发许可审查。

并发观察是单卡本地ASGI进程的控制面响应，不是TCP压测、互联网鉴权验收或吞吐能力结论。两篇小库的延迟也不能充当全量61,985向量库的SLO；报告记录了模型、输入摘要、工作区及带时区时间，正式评测会冻结该报告字节和SHA。当前未覆盖多租户、分布式故障恢复、长期运行稳定性或独立人工答案复核。

`tests/test_release_operations_contract.py` 只验证验收工具自身的选择、隔离和路径保护，使用固定小文件，不计入真实模型质量成绩。
