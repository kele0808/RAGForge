# 检索研究索引

| 主题 | 相关规格 | 决策 |
| --- | --- | --- |
| [有限候选上的跨编码器精排](cross-encoder-rerank.md) | [Step 7](../spec/07-rerank.md) | 接入本地 BGE，保留 RRF 回退 |
| [可核验的原文引用](extractive-citations.md) | [Step 8](../spec/08-citations.md) | 服务端划定范围，模型选择句段，整答校验 |
| [多轮检索与澄清](conversational-retrieval.md) | [Step 9](../spec/09-graph.md) | 历史只用于改写，指代不明时暂停，按当前权限检索 |
| [私有 HTTP 与重试](private-http-api.md) | [Step 10](../spec/10-api.md) | 网关身份、强制请求键与事务去重 |
| [文档解析与溯源](document-parsing.md) | [Step 11](../spec/11-parsers.md) | PDF 按页切块，DOCX 保留段落与表格顺序，整份校验 |
| [检索评测与可复现性](retrieval-evaluation.md) | [Step 12](../spec/12-eval.md) | 记录检索排名和请求级精排降级 |
| [从改写到证据覆盖](evidence-pipeline.md) | [Step 13](../spec/13-evidence-pipeline.md) | 受限改写、父子切分、语义边界与授权上下文 |
| [多轮查询何时需要分路](query-planning.md) | [Step 14](../spec/14-query-planning.md) | 保留原问，分配候选预算，逐个验证编号 |
| [无空格中文如何召回](chinese-retrieval.md) | [Step 15](../spec/15-chinese-retrieval.md) | 原生 GIN 上的双字匹配与离线对照 |
| [制度生效、追溯更正与冲突](temporal-knowledge.md) | [架构决策 09](../architecture-decisions/09-policy-lifecycle.md) | 办理采用当前已批准的适用版本，审计按原发布批次回放，均检查当前权限 |
| [部门授权与撤权一致性](authorization-consistency.md) | [架构决策 11](../architecture-decisions/11-department-access.md) | 行安全、关系权限、授权快照与过滤召回 |
| [过滤与必要证据](filtered-evidence.md) | [架构决策 12](../architecture-decisions/12-evidence-sufficiency.md) | 区分近邻损失、联合证据缺失和拒答风险 |
| [问题复杂度与证据依赖](query-orchestration.md) | [架构决策 13–15](../architecture-decisions/13-query-routing.md) | 查询分解、可复算结果、全局主题和多源时限 |
| [索引换代与恢复](index-lifecycle.md) | [架构决策 16](../architecture-decisions/16-ingestion-recovery.md) · [17](../architecture-decisions/17-index-generations.md) | 同库分代表、增量捕获、墓碑优先与回滚条件 |
| [版面、视觉检索与不可信内容](document-evidence.md) | [架构决策 18–20](../architecture-decisions/18-document-evidence.md) | 续表与原文分开定位，页图仅辅助查找，审核前限制外发 |
| [诊断、发布和成本控制](operating-rag.md) | [架构决策 21](../architecture-decisions/21-incident-diagnosis.md) · [22](../architecture-decisions/22-release-decisions.md) · [23](../architecture-decisions/23-cache-and-cost.md) | 脱敏观测、人工裁决、按依赖复用 |

每篇记录注明调研日期、论文与可核查的代码版本，回答为什么需要、怎样接入、其他方案如何解决、适用边界和代价。区分已验证结果与假设。模型、依赖或评测集变更后复查结论，并链接对应测试。
