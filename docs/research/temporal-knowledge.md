# 时效、追溯更正与知识冲突的技术依据

整理于 2026-12-30 · [制度发布与查询决策](../architecture-decisions/09-policy-lifecycle.md) · [并发、授权和迁移](../architecture-decisions/10-policy-integration.md)

## 需要分开回答的三个问题

一条“7 月 1 日起按 600 元执行”的更正可能在 8 月才签发。9 月办理 7 月费用，应能取到更正。若要复核 7 月底当时的依据，8 月的更正又不能提前出现。两种查询还要分别检查今天的阅读权限。

- **适用性**由业务日期、主体、地区和规则范围决定。发布日期、文件名和相似度不能代替这些条件。
- **可知性**由哪一批签发结果在指定时点已对系统可见决定。业务追溯不能倒改历史发布记录。
- **可披露性**由当前认证、授权和撤回状态决定。历史上看得到不意味着今天仍能读取。

## 论文告诉我们什么

| 研究与可核查材料 | 研究问题与方法 | 可借鉴之处与局限 |
| --- | --- | --- |
| [StreamingQA](https://arxiv.org/abs/2205.11388) · [作者数据说明](https://github.com/google-deepmind/streamingqa) | 分开保存提问时点 question_ts 和新闻发布时点 evidence_ts，研究不断有新知识时的问答 | 借鉴单独记录提问和证据时点，防止用未来材料解释过去。但新闻发布时间并不等于企业政策生效日，仍需明确业务日期 |
| [TIME，NeurIPS 2025](https://arxiv.org/abs/2505.12891) · [作者项目](https://github.com/sylvain-wei/TIME) | 区分时间密集文本、快速演化的新闻和带多轮依赖的对话 | “上个月”“当时”“按现在政策”要结合参照时点解释。模型可以提出日期候选，不能据此决定审计权限或擅自选费用发生日 |
| [ConflictBank](https://arxiv.org/abs/2408.12076) · [作者项目](https://github.com/zhaochen0110/conflictbank) | 区分时间、语义及错误信息造成的知识冲突 | 同一数字的变化可能来自换版、统计口径或错误材料。先按生效和适用条件消除表面冲突，再由有权主体处理剩余争议。基准本身没有定义企业的签发权 |
| [FreshLLMs](https://arxiv.org/abs/2310.03214) · [FreshQA 与 FreshPrompt](https://github.com/freshllms/freshqa) | 用更新的外部搜索证据补充模型知识 | 对快速变化的公开事实有价值。对私有制度，近期检索结果可能只是转发或未经批准的草案。不能将外部搜索结果直接提升为制度依据 |

这些工作支撑问题拆分。下面的审批、发布和撤回规则属于 RAGForge 的设计选择。以上比较依据作者公开说明、数据字段和源码，不引用未经复现的效果数字。

## 对照开源实现

### 先看 RAGFlow 的可用性控制

在 RAGFlow v0.20.5 中，[文档更新](https://github.com/infiniflow/ragflow/blob/v0.20.5/api/apps/sdk/doc.py#L312-L318)会更新文档状态并同步搜索字段 available_int。[检索端](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py#L58-L75)支持按知识库、文档和可用性等字段过滤。对“立即停用一份资料”很直接，也能在检索前缩小范围。

这里借鉴把限制推到召回层的做法。一位可用标记表达不了“今天仍可查旧版，但旧版只适用于 6 月”。RAGForge 已把文档、块和索引放在同库，先用同一事务发布受控关系，避免新增跨存储同步点。这个判断只针对上述代码路径，不推断 RAGFlow 的其他模块无法扩展。

### 哪些数据结构值得引入

| 路线 | 解决的问题与优点 | 剩余代价 | 本项目选择 |
| --- | --- | --- | --- |
| [PostgreSQL 16 范围与排斥约束](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/rangetypes.sgml) · [btree_gist](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/btree-gist.sgml) | 用半开范围表示连续业务日，可对相同范围键设置互斥约束 | 混合标量等值与范围重叠的 GiST 约束通常要附加扩展。等值约束也不懂“全国”包含“上海” | 首期保留原生日期范围、规范化范围键和短事务串行发布。扩展可用再增加数据库约束作为第二层保护 |
| [temporal_tables](https://github.com/arkhipov/temporal_tables) | 触发器维护系统时间历史，能减少手写归档逻辑 | 项目说明明确只支持系统周期。技术字段更新也可能生成历史，无法代替签发与业务有效期 | 不按底层行更新推断业务发布。只在签发、纠正、废止、冻结等有效决策发生时记录新批次 |
| [XTDB](https://github.com/xtdb/xtdb/blob/main/README.adoc) | 原生支持系统时间和有效时间，便于跨表历史查询 | 另引数据库涉及迁移、权限一致性、备份恢复和运维。双时间查询也不会替企业作出冲突裁决 | 借鉴双时间语义。若未来大量业务表都依赖历史联查，再评估独立时态数据库 |
| [Apache Iceberg 表格式规范](https://github.com/apache/iceberg/blob/main/format/spec.md) | 先形成完整元数据快照，再原子切换，读取者固定快照，写入方处理版本竞争 | 表级方案的元数据和清理成本不适合直接套在每个切片上。旧快照也不应保留已失效的授权 | 借鉴发布前准备、比较基线、原子切换。只复制制度目录的引用关系，不复制正文和向量 |
| [Debezium 事务发件箱](https://github.com/debezium/debezium/blob/main/documentation/modules/ROOT/pages/transformations/outbox-event-router.adoc) | 业务变更和待发送事件一起提交，便于跨系统投递 | 消费者仍须处理重复、乱序和同步延迟，消息送达不能作为即时撤权保证 | 当前同库发布不依赖消息系统。将来有外部索引再推送已提交事件，授权和停用仍由权威库判定 |

## 两个容易误用的数据库时间

[PostgreSQL 的时间函数](https://www.postgresql.org/docs/16/functions-datetime.html#FUNCTIONS-DATETIME-CURRENT)中，CURRENT_TIMESTAMP 反映事务开始时间。即使用墙钟函数，写入一行时也不代表事务已经对别人可见。不能以这些值单独承诺“某秒已经发布”。首期用每个治理范围内串行提交的发布序号和真实读取凭据回放，未保留可信时点映射时明确无法精确回放。

[PostgreSQL 隔离语义](https://github.com/postgres/postgres/blob/REL_16_STABLE/doc/src/sgml/mvcc.sgml)也说明，同一连接的多次查询未必共享同一快照。只读历史内容要固定批次，授权和撤回则需要新鲜读取。把整个模型调用包进长事务既占连接，也可能延迟发现撤权。

## Step 28 的落地取舍

对明确范围的制度查证，采用同库完整批次和受权发布者指定的原文组。与 RAGFlow 上述可用性过滤相比，多维护一份有界目录，换取按业务日期纠正和按原批次核查的能力。相比 XTDB，沿用 PostgreSQL 的授权与备份，代价是无法跨范围按任意墙钟时间回放。签发时验证连续性，查证时按主键读取批次，省去近似检索漏掉例外条款的风险。数据库无法识别签发人漏选的例外。

[回归案例](../../tests/api/policies/test_policy_evidence.py)中同一个 7 月业务日按当前批次返回 600 元，按原批次返回 550 元。两条路径均不需要模型。删除更正原件后办理拒绝返回，不能用旧标准兜底。该验证只证明受控样例，尚无真实审批负载或领域准确率数据。超过 64 个业务区间或需要统一跨制度快照时重评关系化区间索引和跨范围提交序号。
