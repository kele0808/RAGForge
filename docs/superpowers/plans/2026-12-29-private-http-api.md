# Private HTTP API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — [Step 10](../../spec/10-api.md) 从私有网关调用入库、删除、检索、问答和运维探针。

**Architecture** — 请求边界先验证直连对端、网关身份和预算。FastAPI 注入现有服务。按用户和幂等键加事务锁，数据库唯一约束兜底。

**Tech Stack** — FastAPI、Uvicorn、HTTPX、PostgreSQL 16、Alembic、pytest。

## Tasks

- [x] 记录 RAGFlow 和 HTTP 标准取舍。
- [x] tests/ingest/test_idempotency.py 先红，新增 0004、Document 字段、Repository 与 IngestPipeline 内存入口，验证并发、失败重试和软删。
- [x] tests/api/ 先红，接入 src/rag/api/app.py、api/deps.py、网关中间件、Pydantic 请求、路由、错误和生命周期。更新依赖与环境样例。
- [x] 用真实 PostgreSQL、模拟模型测试上传到删除的 HTTP 路径，验证真实 Uvicorn 启停，补齐双语文档。
- [x] 独立评审并复测，运行 uv run --locked --extra dev pytest -q、uv lock --check、Ruff 和 git diff --check。

## Review Focus

代理头伪造、未校验的表单字段、正文与片段预算、跨用户重放、取消后回滚、错误泄露、探针和进程资源释放。

## 验证和独立评审

- PostgreSQL 测试覆盖并发锁、同键异内容、跨用户同键、撤回、模型失败及任务取消。独立会话并发时只有一次 embedding 调用。
- 评审后复现 14 项失败。修复不完整 multipart 被接受、数据库连接失败错误码、空白片段和模型批次重复、缺失索引与非有限分量。额外测试 CIDR 边界与 OpenAPI 错误契约。
- 锁定依赖全套 211 项通过，真实精排模型 1 项跳过。21 个 Python 文件通过 Ruff 与格式检查。依赖锁、离线迁移 SQL 与差异检查通过。
- 在回环地址启动 Uvicorn，使用测试库，探针 200，空白名单业务请求 403。SIGTERM 后生命周期正常结束。实际网关、真实模型及跨副本容量尚未验证。
