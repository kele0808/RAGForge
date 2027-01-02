# 研究落地与实施顺序

[33 个业务问题与方案取舍](../architecture-decisions/README.md#按题号查阅) · [工程规格](../spec/README.md) · [当前交付 Step 36 上下文编号覆盖](../spec/36-context-target-coverage.md)

题号对应业务问题，覆盖表示已评估，不能说明功能全部可用。状态只描述证据列中的交付范围。每次改动先找相关行，复核研究结论、适用条件、对照实现和未解决风险。评审时同步更新代码、测试、限制与下一步。模型、授权、数据分布或费用变化也触发重评。

## 建议的实施顺序

1. **当前权限与证据**。Step 16 先解决已能复现的出口失效。Step 17 增加部署级用途许可。Step 18 接入不可复用的组织主体。Step 19 支持可选的直接部门只读。Step 20 为受限业务账号增加文档与切片行安全。下一步补资料审核。身份无法唯一绑定时保持关闭。
2. **受控资料与业务判断**。以不可变来源、签发和有效期为前提，先做单一制度范围，再接排除查询、完整证据组和可复算结果。表格输入必须先解决结构与来源位置。
3. **贯穿每次发布**。在放量前补齐脱敏诊断、独立人工标注、分路评估和成本核算。不能等到全部功能开发完才接入观测。
4. **按证据升级**。过滤损失、跨语言漏召回、换模、全局汇总、视觉检索、缓存与多源接入分别验证收益和退出条件。未满足条件时保留现有路径。

## 研究跟踪表

| 研究 | 状态 | 题号 | 已有证据或设计依据 | 剩余工作与重评条件 |
| --- | --- | --- | --- | --- |
| [有限候选精排](cross-encoder-rerank.md) | 部分落地 | 5,6,28 | [同请求评分复用](../../src/rag/retrieve/rerank.py) · [评分对照](../../tests/retrieve/test_rerank.py) · [Step 7](../spec/07-rerank.md) · [限流与回退](../../src/rag/retrieve/service.py) · [测试](../../tests/retrieve/test_service.py) | 生产负载下核对超时后占槽、满载回退和长尾，未校准前不调并发 |
| [可核验引文](extractive-citations.md) | 部分落地 | 9,10,25 | [Step 8](../spec/08-citations.md) · [原句绑定](../../src/rag/generate/citations.py) · [测试](../../tests/generate/test_citations.py) | 原句仍可能属于错误主体。受控回答需再验证条件和例外 |
| [追问与澄清](conversational-retrieval.md) | 部分落地 | 8 | [Step 9](../spec/09-graph.md) · [选轮](../../src/rag/generate/rewrite.py) · [测试](../../tests/generate/test_rewrite.py) | Step 13 已收紧选轮。共享前需证明历史归属和当前阅读权 |
| [身份与重试](private-http-api.md) | 部分落地 | 3,4,22 | [重放快照](../../src/rag/store/uploads.py) · [Step 18](../spec/18-principal-directory.md) · [目录](../../src/rag/store/directory.py) · [绑定与重放](../../tests/api/test_document_formats.py) · [Step 10](../spec/10-api.md) · [网关](../../src/rag/api/boundary.py) · [测试](../../tests/api/test_lifecycle.py) | 已兼容一对一旧键及删除记录。混合归属继续隔离 |
| [文档解析](document-parsing.md) | 部分落地 | 1,32 | [Step 11](../spec/11-parsers.md) · [文字提取](../../src/rag/ingest/formats.py) · [测试](../../tests/api/test_document_formats.py) | 正文混在图片且只有页码可提取时仍可能漏页，正式发布前核对原件 |
| [检索评测](retrieval-evaluation.md) | 部分落地 | 11,13 | [Step 12](../spec/12-eval.md) · [排名指标](../../src/rag/eval/metrics.py) · [测试](../../tests/eval/test_metrics.py) | 换模型或切分时重映射证据。补充拒答与澄清的独立人工标注 |
| [证据管线](evidence-pipeline.md) | 部分落地 | 8,18,19,28 | [选组实现](../../src/rag/generate/context.py) · [穷举对照](../../tests/generate/test_identifier_coverage.py) · [Step 13](../spec/13-evidence-pipeline.md) · [父子切分](../../src/rag/ingest/hierarchy.py) · [测试](../../tests/ingest/test_hierarchy.py) | 语义边界可选。FAQ 与长文混排、近重复挤占时按文种比较覆盖与成本 |
| [查询分路](query-planning.md) | 部分落地 | 7,8,26,29 | [Step 14](../spec/14-query-planning.md) · [原问与编号](../../src/rag/retrieve/planning.py) · [测试](../../tests/retrieve/test_query_plan.py) | 未启用 HyDE。私有术语优先核验词表，跨语言扩展前验证主体和否定不漂移 |
| [中文双字](chinese-retrieval.md) | 按需启用 | 5,7,16,29 | [Step 15](../spec/15-chinese-retrieval.md) · [词法召回](../../src/rag/retrieve/lexical.py) · [测试](../../tests/retrieve/test_chinese.py) | 拆分追问有退化，保留默认关闭。生产语料验证延迟和写放大后再评审 |
| [制度时效](temporal-knowledge.md) | 部分落地 | 2,3,12 | [签发](../../alembic/versions/0017_policy_schedules.py) · [查证](../../src/rag/retrieve/policy.py) · [回放与失权](../../tests/api/policies/test_policy_evidence.py) | 补齐可信业务范围映射、例外完整性复核和灾备恢复演练 |
| [授权一致性](authorization-consistency.md) | 部分落地 | 4,22,31 | [Step 20](../spec/20-row-security.md) · [事务身份](../../src/rag/store/row_security.py) · [隔离](../../tests/store/test_row_security.py) · [Step 19](../spec/19-department-sharing.md) · [读范围](../../src/rag/retrieve/acl.py) · [共享回归](../../tests/api/test_department_sharing.py) · [角色验证](../../tests/store/department_roles.sql) · [Step 18](../spec/18-principal-directory.md) · [目录](../../src/rag/store/directory.py) · [绑定与重放](../../tests/api/test_document_formats.py) · [Step 17](../spec/17-model-egress.md) · [用途检查](../../src/rag/providers/egress.py) · [外发回归](../../tests/api/test_document_formats.py) · [Step 16](../spec/16-response-visibility.md) · [复查](../../src/rag/retrieve/context.py) · [并发回归](../../tests/api/test_response_visibility.py) · [共享提案](../architecture-decisions/11-department-access.md) | 已有所有者、证据快照复核和部署级外发许可。已有单轮部门共享，待补历史溯源和租户级出域策略 |
| [过滤与证据](filtered-evidence.md) | 部分落地 | 9,16,20,25,27 | [扫描](../../src/rag/retrieve/scanning.py) · [回归](../../tests/retrieve/test_filtered_scan.py) · [对照](../../src/rag/eval/filtered_neighbors.py) ·  [扫描与必要证据](../architecture-decisions/12-evidence-sufficiency.md) | 可选迭代与精确探测已接入，待真实分布压测。否定与客户模板需受控属性 |
| [查询编排](query-orchestration.md) | 部分落地 | 8,14,20,26,30,33 | [配送目录](../../src/rag/retrieve/shipping.py) · [完整性验证](../../tests/api/policies/test_shipping_catalog.py) · [路由](../architecture-decisions/13-query-routing.md) · [披露原文](../../src/rag/retrieve/financial.py) · [输入位置](../../tests/api/policies/test_financial_evidence.py) | 仅显式排除与披露定位。财务计算暂缓，跨来源汇总与实时源编排待实施 |
| [索引生命周期](index-lifecycle.md) | 部分落地 | 3,17,31 | [任务](../../src/rag/store/jobs.py) · [接管验证](../../tests/store/test_job_leases.py) ·  [作业恢复](../architecture-decisions/16-ingestion-recovery.md) · [分代迁移](../architecture-decisions/17-index-generations.md) | 已支持受控异步任务。换模前落实分代接管、增量捕获、删除对账及回退检查 |
| [复杂文档](document-evidence.md) | 部分落地 | 1,23,32 | [仅查证](../spec/31-evidence-only.md) · [用途回归](../../tests/api/policies/test_evidence_only.py) · [存量隔离](../spec/27-publication-visibility.md) · [盘点](../../src/rag/store/publication_inventory.py) · [回归](../../tests/api/test_publication_visibility.py) · [入库策略](../spec/26-reviewed-ingestion.md) · [入口验证](../../tests/api/test_reviewed_ingestion.py) · [异步工作进程](../../src/rag/ingest/job_worker.py) · [审批回归](../../tests/api/test_ingestion_jobs.py) · [核验材料](../spec/21-document-review.md) · [摘要](../../src/rag/ingest/review.py) · [核验回归](../../tests/ingest/test_review_material.py) · [Step 17](../spec/17-model-egress.md) · [用途检查](../../src/rag/providers/egress.py) · [外发回归](../../tests/api/test_document_formats.py) · [版面](../architecture-decisions/18-document-evidence.md) · [视觉](../architecture-decisions/19-visual-retrieval.md) · [审核](../architecture-decisions/20-untrusted-content.md) | 已有上传出域开关和离线核验，异步入库逐份审批已接入，仅审批模式隔离无凭据历史资料。图表场景先证明位置与单位可回读，再评估视觉成本 |
| [运营治理](operating-rag.md) | 部分落地 | 6,11,13,15,21,24 | [批次关联](../spec/34-batch-correlation.md) · [预留](../../src/rag/store/jobs.py) · [入库验证](../../tests/api/test_ingestion_jobs.py) · [取消后查费](../spec/33-charge-review.md) · [分桶授权](../../tests/store/test_charge_review.py) · [队列观测](../../src/rag/store/queue_health.py) · [低权限与并发](../../tests/store/test_queue_health.py) · [模型用量](../../src/rag/providers/usage.py) · [费用验证](../../tests/providers/test_usage.py) · [诊断日志](../../src/rag/api/boundary.py) · [并发验证](../../tests/api/test_department_sharing.py) ·  [诊断](../architecture-decisions/21-incident-diagnosis.md) · [发布](../architecture-decisions/22-release-decisions.md) · [缓存](../architecture-decisions/23-cache-and-cost.md) | 放量前补脱敏追踪、人工裁决与费用账本。授权失效无法可靠处理时禁用答案复用 |

[默认检查](../../tests/architecture/test_research_coverage.py)验证目录覆盖、题号、文件链接和交付证据是否齐全。它不能判断证据是否充分。评审仍需逐项检查实现与研究结论是否一致。新增研究应注明日期、可核查版本、收益、代价与不采用条件，区分已有观测和假设。
