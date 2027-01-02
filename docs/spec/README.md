# RAGForge Spec

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从零做出一套最终能接近企业级 RAG 的系统。实施按步切片：文档进 PostgreSQL，先按可见性过滤再混合检索，生成带引用的答案。

**参考项目:** 每一步的方案和代码都对照 [infiniflow/ragflow](https://github.com/infiniflow/ragflow)（以及同类生产 RAG）。好的采纳，不好的按我们的方案。规则见 [`.cursor/rules/ragforge-learning-norms.mdc`](../../.cursor/rules/ragforge-learning-norms.mdc)。栈不同（Peewee+MySQL+ES+MinIO+Redis vs. SQLAlchemy+Postgres/pgvector）——是参考系，不是模板。

**Architecture:** 解析、切块和写入由 rag.ingest 与 rag.store 负责。PostgreSQL 是唯一索引（正文 + tsvector + pgvector + ACL）。Retrieval Service 先 ACL，再全文+向量召回，RRF 融合后 rerank，只返回 chunk。LangGraph 只编排「改写 → 检索 → 生成」。

**Tech Stack:** Python 3.13 · FastAPI · SQLAlchemy 2 / asyncpg · Alembic · pgvector · OpenAI `text-embedding-3-small` · pypdf · python-docx · LangGraph · pytest

## Global Constraints

- 语言：Python 3.13（`requires-python = ">=3.13,<3.14"`），包路径固定为 `src/rag/`
- 生产 Embedding：只允许 `text-embedding-3-small`，维度固定 `1536`；当前运行时一个库一个模型，不能直接修改配置换模型。未来按[已确认的迁移设计](../architecture-decisions/17-index-generations.md)允许同库独立分代表在受控迁移期并存，目标代全量重算，查询编码器和索引共同切换，每个请求仅使用一代。迁移功能尚未实施
- 存储：PostgreSQL 是唯一索引；文档、chunk、向量、ACL 同一事务
- 检索：先可见性谓词，再召回；过滤在 SQL 里，失败关闭；检索接口不调用 LLM
- 权限：资源是 Document；searcher 只调用 `visible_clause`。本步谓词可以是 `owner_id`，升级授权表只改这一处
- 节奏（全项目）：最终形态按企业 RAG 想；**每一步**只交付当前切片。方案和代码都要能升级，但不要提前铺下一片的实现
- 对照（全项目）：参考 RAGFlow 等现成实现；好的采纳，不好的按我们的方案，禁止照抄
- 生成：只根据给定 chunk 回答；没有命中就明确说没有找到，禁止编造
- 融合：RRF，不是加权求和
- 测试：每一步先写失败测试再写实现（TDD）
- 密钥：只放 `.env`，不要提交；提交 `.env.example`
- 不要一次铺开全部目录；按下面的步骤，每步结束必须能运行或测试

## 你现在在哪

你只听说过 RAG，还没写过。所以前四步只做最小闭环：

```text
Markdown → 切块 → embedding → 写入 PG → 向量 TopK → LLM 生成
```

第 5 步起才加全文、权限、精排、引用、编排、HTTP、PDF。不要跳步。

## 步骤总览

| 步 | 文档 | 做完你能证明什么 |
|---|---|---|
| 1 | [01-scaffold.md](./01-scaffold.md) | `pytest` 能跑，配置能读到 embedding 模型名 |
| 2 | [02-store.md](./02-store.md) | PG 里有 documents / chunks 表，能插入一条 chunk |
| 3 | [03-ingest.md](./03-ingest.md) | 一篇 Markdown 变成带 1536 维向量的多条 chunk |
| 4 | [04-vector-qa.md](./04-vector-qa.md) | 问一句能根据向量检索生成答案（第一条 RAG） |
| 5 | [05-hybrid-rrf.md](./05-hybrid-rrf.md) | 订单号/专有名词靠全文召回，语义靠向量，RRF 合并 |
| 6 | [06-acl.md](./06-acl.md) | 检索 SQL 带可见性谓词；别人的文档进不了召回 |
| 7 | [07-rerank.md](./07-rerank.md) | 候选 50 条压成 Top 8，精排分数可测 |
| 8 | [08-citations.md](./08-citations.md) | 答案里带 `[1]` 并能对上 chunk_id |
| 9 | [09-graph.md](./09-graph.md) | 多轮指代改写后走同一条检索-生成图 |
| 10 | [10-api.md](./10-api.md) | HTTP 可入库、可检索、可问答；`DELETE` 软删；`/health` `/ready` |
| 11 | [11-parsers.md](./11-parsers.md) | PDF/DOCX 也能进同一套管线 |
| 12 | [12-eval.md](./12-eval.md) | Recall@k / MRR@k 可复现评测；调参有数据 |
| 13 | [13-evidence-pipeline.md](./13-evidence-pipeline.md) | 受限改写、有版本的父子切分、语义边界与上下文预算 |
| 14 | [14-query-planning.md](./14-query-planning.md) | 双路查询、完整编号索引和证据覆盖 |
| 15 | [15-chinese-retrieval.md](./15-chinese-retrieval.md) | 中文双字召回、权限过滤与词法对照实验 |
| 16 | [16-response-visibility.md](./16-response-visibility.md) | 聊天与检索在返回前复核实际使用的证据 |
| 17 | [17-model-egress.md](./17-model-egress.md) | 外部模型请求按用途逐项授权，默认禁止 |
| 18 | [18-principal-directory.md](./18-principal-directory.md) | 组织主体停用、存量隔离与显式绑定 |
| 19 | [19-department-sharing.md](./19-department-sharing.md) | 直接成员只读，单轮共享与撤权复查 |
| 20 | [20-row-security.md](./20-row-security.md) | 文档与切片行安全、连接复用和软删除重试 |
| 21 | [21-document-review.md](./21-document-review.md) | 核对原件与实际解析文本 |
| 22 | [22-package-boundaries.md](./22-package-boundaries.md) | 目录职责、依赖边界与自动检查 |
| 23 | [23-filtered-retrieval.md](./23-filtered-retrieval.md) | 授权过滤后的向量扫描与脱敏诊断 |
| 24 | [24-model-usage.md](./24-model-usage.md) | 按用途记录模型用量与估算费用 |
| 25 | [25-ingestion-jobs.md](./25-ingestion-jobs.md) | 独立审批、异步任务与接管 |
| 26 | [26-reviewed-ingestion.md](./26-reviewed-ingestion.md) | 默认关闭受控部署的同步入口 |
| 27 | [27-publication-visibility.md](./27-publication-visibility.md) | 存量资料隔离与发布凭据 |
| 28 | [28-policy-evidence.md](./28-policy-evidence.md) | 制度签发、查证与历史回放 |
| 29 | [29-shipping-catalog.md](./29-shipping-catalog.md) | 受控目录与显式排除 |
| 30 | [30-financial-evidence.md](./30-financial-evidence.md) | 财务披露原文与输入位置 |
| 31 | [31-evidence-only.md](./31-evidence-only.md) | 仅查证登记与模型隔离 |
| 32 | [32-queue-health.md](./32-queue-health.md) | 分用途入库队列观测 |
| 33 | [33-charge-review.md](./33-charge-review.md) | 取消后的费用告警与只读核对 |
| 34 | [34-batch-correlation.md](./34-batch-correlation.md) | 异步入库按批次核对用量 |
| 35 | [35-rerank-score-reuse.md](./35-rerank-score-reuse.md) | 同请求精排分数复用 |
| 36 | [36-context-target-coverage.md](./36-context-target-coverage.md) | 严格模式的上下文编号覆盖 |
| 37 | [37-chat-evidence-diagnostics.md](./37-chat-evidence-diagnostics.md) | 聊天证据诊断 |
| 38 | [38-full-parent-citations.md](./38-full-parent-citations.md) | 严格回答展示完整父段 |
| 39 | [39-evidence-comparison.md](./39-evidence-comparison.md) | 完整证据与拒答比较 |
| 40 | [40-context-budget-sweep.md](./40-context-budget-sweep.md) | 同快照多预算对照 |
| 41 | [41-public-context-holdout.md](./41-public-context-holdout.md) | 公开段落留出复验 |
| 42 | [42-chinese-public-comparison.md](./42-chinese-public-comparison.md) | 中文双字的公开段落对照 |
| 43 | [43-mixed-definition-terms.md](./43-mixed-definition-terms.md) | 中英混排定义问句 |

## 依赖方向

```text
api → qa → generate
         → retrieve → store → PostgreSQL
api → ingest → store
ingest / retrieve / generate → providers
跨模块数据契约 → domain
```

后一步可以调用前一步的接口，不许反向依赖（例如 retrieve 不得 import generate）。

## 研究如何进入交付

每一步先查[研究落地表](../research/README.md)中相关问题，说明本步采纳哪些做法、为何暂缓其余方案以及何时重评。计划写明能证伪预期的用例。评审时核对实际代码与测试，更新状态和未解决项。新增或迁移研究文档时同步维护索引。默认测试检查覆盖和文件存在性，技术适用性与风险仍由评审判断。

## 每一步怎么用这份 spec

1. 只打开**当前步**的文档，不要提前把后面步骤的实现当作业。
2. 按文档里的文件列表创建文件；路径必须一致，后面的步骤会按这些名字引用。
3. 先写测试，跑红，再写实现，跑绿，再按文档里的 commit message 提交。
4. 「完成标准」全部勾上再进入下一步。
5. 写方案/代码时同时想：这一步的切片是否完整；下一片升级时是改一处还是改遍全库。
6. 对照 RAGFlow（或同类）的等价做法：好的采纳，不好的按我们的方案，并说清理由。
