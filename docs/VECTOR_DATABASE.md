# 向量数据库与检索层

真实模型配置使用 Qdrant，而 `vectors.npy` 仅保留为可校验的向量审计快照和历史兼容后端。`Index.search()` 的 Qdrant dense 分支调用 `QdrantClient.query_points()`；不会再通过 NumPy 点积作为实际数据库检索。

## 存储模型

- 每个语料/embedding 内容快照对应一个不可变 collection：`rag_<snapshot前24位>`。
- point ID 由 chunk ID 计算 UUID5，重复发布相同快照不会新增重复点。
- vector：L2 归一化的 dense 向量，collection 距离为 Cosine，维度由实际 embedding 结果确认。
- payload：chunk ID、文档/版本、正文、原文摘要、字符范围、章节，以及 PDF 物理页码、页标签、映射摘要和文字行坐标。
- `_snapshot`、`_chunk_digest`、`_vector_digest` 记录点属于哪个审计快照。读取时核验数据库 payload 与本地审计快照；引用仍由原文验证器回查，而不信任模型生成的文件名/页码。
- 删除输入文档会构建新快照，新 collection 不包含已删除文档。历史 collection 保留，只有显式 `delete_snapshot(snapshot, confirm=True)` 才会删除；没有后台自动删库。

`meta.json` 最后发布。旧 schema 1 的 NumPy Demo 索引不会被悄悄当作 Qdrant 索引；需要重建迁移。

## 运行方式

默认 `vector_backend=qdrant`、`qdrant_path=data/qdrant` 使用磁盘持久化 Qdrant local。多个 `Index` 在同一进程内复用引用计数客户端与互斥锁，`Index.close()` 释放持有的连接；关闭所有持有者后可以重新打开数据库。

**local 模式只允许一个操作系统进程拥有数据库目录。** 同时开多个 CLI、API worker 或评测进程可能导致目录锁冲突，程序会明确诊断。需要多进程共享时应使用独立 Qdrant 服务，并配置 `QDRANT_URL`；可用 `QDRANT_API_KEY` 传认证密钥。API 只复用现有 Index，不为了查询 collection 列表额外打开 local 数据库。

本机真实验证范围是嵌入式 local 持久化和精确向量检索。服务端部署代码路径可配置，但没有在本机测试 Qdrant server、HNSW 效率、集群或百万级规模，不报告相应性能。

## 三种检索配置

`Index.search(query, versions, k=5, mode=None, doc_ids=None)` 先按版本与可选文档 ID 过滤，再分别检索；跨版本按版本保留各自的候选配额。

| mode | 检索逻辑 |
|---|---|
| `dense` | Qdrant Cosine dense，供 B0 使用 |
| `hybrid` | dense + 应用侧 BM25，以 RRF 融合，供 B1 使用 |
| `agent` | 检索与 hybrid 相同；是否改写/补检由上层图控制，供 B2 使用 |

默认每路取 `candidate_k=12`，再取最终 top-k。BM25 保留英文配置名和数字，中文使用二元词，且使用同一片段集合和文档/版本范围。英文空格不直接拼接为新单词；额外恢复换行断开的技术标识符。

RRF 分数为 `Σ 1/(rrf_k + rank)`，默认 `rrf_k=60`，rank 从 1 开始。输出包含 dense/sparse rank、两路原分数、融合分数和 retrieval_method，可复核排序。排名分数不是答案可信概率，也没有用它代替证据判断。

## 自动化验证

`tests/test_vector_store.py` 使用真实 Qdrant local 和临时独立数据库，只固定 embedding 数值。验证持久化重开、同进程共享客户端、版本和文档过滤、快照幂等、增删后的隔离、显式删除、payload 篡改拒绝、RRF 可重算以及旧 schema 迁移。

测试还用不可检索的 NumPy 审计对象替换 `Index.vectors`，确认 dense 结果确实由 Qdrant 返回。模型问答质量须另看真实评测，不能由数据库集成测试推导。

参考：[Qdrant Filtering](https://qdrant.tech/documentation/concepts/filtering/)、[Qdrant Local Quickstart](https://qdrant.tech/documentation/quickstart/)。
