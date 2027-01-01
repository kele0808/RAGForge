# 在线重建的关键是知道哪些写入还没追上

2026-12-30 · [作业恢复与撤销](../architecture-decisions/16-ingestion-recovery.md) · [分代切换](../architecture-decisions/17-index-generations.md)

## 从现有系统借鉴什么

| 谁和哪段实现 | 如何解决问题 | 在 RAGForge 的取舍 |
| --- | --- | --- |
| [RAGFlow v0.20.5 的任务提取](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/svr/task_executor.py#L198-L232)与[取消判断](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/svr/task_executor.py#L551-L575) | 从队列取得任务，检查取消状态，减少无用的后续处理，适合独立扩展解析工作进程 | 借鉴分阶段取消检查。取消检查与最终写入之间仍有时间差，建议在同库提交时再核验版本和租约。小文件上传继续同步，无需为此引入 Redis 和对象存储 |
| [pg_repack 的全表重建步骤](https://github.com/reorg/pg_repack/blob/master/doc/pg_repack.rst#L447-L461) | 先记录变化，再复制、建索引、应用变化并短时锁定交换，减少长时间独占 | 借鉴先捕获再复制。它解决物理重排，无法验证语义模型、调用费用和授权。我们切换应用路由清单，不直接交换系统目录 |
| [Qdrant 的集合别名操作](https://github.com/qdrant/qdrant/blob/master/lib/storage/src/content_manager/collection_meta_ops.rs#L504-L510) | 一次原子操作提交多个别名动作，使调用者保持稳定名称 | 别名只能约束集合切换。在切换前生成的旧查询向量仍可能发给新集合。把编码器和索引共同绑定，切换后旧请求保留原代直至完成 |
| [Debezium Outbox](https://github.com/debezium/debezium/blob/main/documentation/modules/ROOT/pages/transformations/outbox-event-router.adoc#L146-L174) | 事件 ID 支持去重，聚合键帮助分区内有序投递 | 跨存储才考虑引入。消息去重处理不了不同事件 ID 的旧修订重发。因此消费者仍要比较来源变更序号与墓碑 |
| [PostgreSQL 16 逻辑解码](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/logicaldecoding.sgml#L286-L360) | 从提交日志读取变化，适合多个独立消费者 | 重启可能重复投递，停滞的复制槽可能积压 WAL。同库的单个候选代先用事务内待处理表，避免额外复制链，但要治理表膨胀和卡住的任务 |

分支源码可能变化，采用前核对目标版本。这里只比较机制，不推断外部项目整体性能或安全性。

## 为什么高水位很容易算错

写入甲先取得序号 100，乙取得 101 后先提交。消费者读到 101，并把下次条件改成只取大于 101 的变化。随后甲提交，100 就被永久漏掉。数据库的序号分配与事务提交是两件事。类似地，[SKIP LOCKED](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/ref/select.sgml#L1600-L1608)可让其他工作进程继续取任务，同时意味着空结果不能证明队列已清空。

同库方案逐条保留未完成工作，清单与业务变更同事务提交。切换前等已进入发布阶段的写入完成，在同一控制锁下核对未决与失败记录。若将来采用日志流，应使用与一致快照配套的提交位置，分别追踪各分区已连续应用的进度，不能拿最大的已见序号代替所有分区完成。管理员手工修复也必须走受控写入口。

## 千万块的预算怎样估算

按 [pgvector 0.8.1 存储说明](https://github.com/pgvector/pgvector/tree/v0.8.1#vector-type)，普通 vector 每条占 4 × 维度 + 8 字节。以下只算向量值，按十进制 GB 计，假设每代恰好一千万条。示例维度不表示选定了新模型。

| 情景 | 每条字节 | 向量值合计 |
| --- | ---: | ---: |
| 原代 1536 维 | 6,152 | 61.52 GB |
| 候选代 1024 维 | 4,104 | 41.04 GB |
| 两代同时保留 | 10,256 | 102.56 GB |
| 原列与独立 G1 尚未清理且 G2 已建 | 16,408 | 164.08 GB |

表行、外部存储、HNSW 图、词法索引、构建临时空间、WAL、备份与副本还要单独测量。[HNSW 支持范围](https://github.com/pgvector/pgvector/tree/v0.8.1#hnsw)中普通 vector 最多索引 2,000 维。能存不代表能按同一方式建索引。若考虑半精度或降维，要重新比较精确近邻和业务召回。余弦索引还会排除[零向量](https://github.com/pgvector/pgvector/tree/v0.8.1#why-are-there-less-results-for-a-query-after-adding-an-hnsw-index)，因此仅检查元素有限不够。

**速度**　假设持续完成 200 块每秒，同时每秒新增 50 块等价工作，净减少 150 块每秒，一千万块理想追平约 18.52 小时。若降至每秒 50 块，等待再久也不会追平。应按实际输入长度、限流、失败、重试和在线保留配额估算，另计建图、对账与回退准备。

**费用**　按各模型实际计费输入单位分别估算历史回填、迁移期增量、影子查询、回退代维护及重复请求。分批上限不等于请求次数保证。超过批准额度就暂停候选代的新付费工作，继续记录增量和处理删除。若待处理表或磁盘也趋近上限，退出迁移并在下次重新建立完整基线，不能静默丢事件。

## 什么时候可以回收空间

[并发建索引](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/ref/create_index.sgml#L611-L656)需要额外扫描和等待，失败会留下无效索引。完全隔离的候选表可在暂停该表写入时普通建索引，再追平增量，减少并发构建开销。共享磁盘和 CPU 仍需对在线检索限压。

[PostgreSQL 日常维护](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/maintenance.sgml#L160-L194)说明普通 VACUUM 通常使空间可重用。应用只更新 deleted_at 时，块与向量仍是活行，不能指望 VACUUM 清除它们。物理清理应分别证明各代数据、原件与派生副本已处理，备份与供应商留存遵守各自政策。

## Step 25 的落地与取舍

按 [S3 GetObject 接口](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html)使用显式版本和版本读取权。管理员掌握保留策略，独立审核人确认审批摘要。[工作进程](../../src/rag/ingest/job_worker.py)采用 RAGFlow 的分阶段取消检查，再在同库使用租约代次阻断旧进程提交。选择不保存原件副本，代价是版本丢失时必须重新登记。数据库队列复用现有事务边界，代价是轮询与过期任务维护负载，放量前核对领取延迟和锁等待。

独立评审发现存储故障可能连续消耗任务，清理错误可能串联私有异常，数据库隐藏角色继承和单精度下溢可能破坏边界。已补故障退避、受限角色与负例验证。当前验证使用真实 PostgreSQL、模拟供应商与 S3 SDK 离线桩。未验证企业云权限、真实费用、原件保留策略或跨区域灾备。换模、索引分代与存量同步仍需独立实施。
