# Cross-Encoder Reranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — 完成 [Step 7](../../spec/07-rerank.md)，对授权候选精排，模型失败时保留融合结果。

**Architecture** — PostgreSQL 两路 ACL 召回 → RRF → 受限候选 → 工作线程同步打分 → TopK。只在模型边界降级。

**Tech Stack** — Python 3.13、SQLAlchemy、pgvector、pytest、可选 sentence-transformers。

## Global Constraints

保留构造注入、不可变 ChunkHit 和 SQL 可见性谓词。默认测试离线。禁止日志输出问题、正文和密钥。

## Tasks

- [x] 在 docs/research 记录 RAGFlow、BGE 和指令式排序的差异及验证办法。
- [x] 先让 tests/retrieve/test_rerank.py 因缺少模块失败。覆盖跳过、分数、乱序、无效输出和输入对。实现 src/rag/retrieve/rerank.py，更新 pyproject.toml、uv.lock、tests/conftest.py，运行 uv run --extra dev pytest -q tests/retrieve/test_rerank.py。
- [x] 在 tests/retrieve/test_service.py 先复现异常传播、候选限制和会话问题。更新 service.py、config.py、types.py、.env.example，在 test_acl.py 和 test_hybrid.py 显式注入 FakeReranker。运行 uv run --extra dev pytest -q tests/retrieve。
- [x] 更新双语 README，运行 uv lock --check、uv run --locked --extra dev pytest -q 和 git diff --check。

## Review Focus

- [x] 独立评审 ACL、回退、会话安全、可选依赖与可复现性。修复后重跑，记录未验证项。

## 评审补充

- [x] 用户选择每进程 2 个推理任务、2 秒等待预算。先测跨服务饱和、超时后仍占位、结束恢复和取消传播。采用独立线程池与非阻塞准入，避免默认执行器被占满。

## 评审与验证记录

- 基线因缺少 rerank 模块导致 3 个测试模块无法收集。先复现模型模块缺失和服务层 6 个失败用例，再实现精排、降级和预算。完整回归暴露 Alembic 会禁用应用日志，已保留已有日志器。
- P1 · service.py 独立会话的并发召回在一路失败时可能留下后台查询。已取消并等待另一任务退出，用清理事件验证原始异常传出前已释放资源。
- P1 · test_service.py 受开发机配置影响。已隔离设置和工作池。额外使用并发 4、候选 1 的外部配置验证服务及 ACL 测试，14 项通过。test_acl.py 直接观察模型收到的两个授权片段，排除其他所有者。
- P2 · README 补齐每进程共享实例的配置与注入示例。修正手工模型测试命令，保留 dev 依赖。
- 最终验证通过 PostgreSQL 16 + pgvector 全套测试 57 项，跳过真实模型 1 项。变更的 10 个 Python 文件通过 Ruff 检查和格式校验。uv lock --check 通过。
- 未验证真实模型吞吐与召回收益。时间预算限制等待，无法中止已经运行的原生线程。第 6 步要求的 ready 谓词仍分别由两路 SQL 实施，尚未收拢到 visible_clause。
