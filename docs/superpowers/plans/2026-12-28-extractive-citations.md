# Extractive Citations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — [Step 8](../../spec/08-citations.md) 默认严格摘录，兼容模式显式启用。

**Architecture** — 同一检索快照建立句段索引，模型选择，服务端校验及渲染。无二次数据库查询。

**Tech Stack** — Python 3.13、OpenAI Chat Completions、Pydantic、pytest、PostgreSQL。

## Tasks

- [x] 记录 RAGFlow、ALCE、Trust-Align 对照和选择理由。
- [x] tests/generate/test_citations.py 先红，随后在 src/rag/domain/answers.py 和 generate/citations.py 实现编号、原文范围与整答校验。运行 uv run --locked --extra dev pytest -q tests/generate/test_citations.py。
- [x] tests/generate/test_prompt.py 和 tests/qa/test_single_turn.py 先证明旧链路无法隔离指令、拒答和结构化返回。更新 generate/prompt.py、generate/answer.py、qa.py，复跑生成测试。
- [x] tests/generate/test_citation_acl.py 在真实数据库上验证问题、资料、证据的信任边界。更新双语 README。
- [x] 独立评审后复跑 uv run --locked --extra dev pytest -q、Ruff 和 git diff --check，记录限制。

## Review Focus

核对坐标、否定与条件截断、跨用户泄露、恶意输出、快照变更、降级路径。禁止信任生成的来源元数据和静默回退到兼容模式。

## 可见性回归

- [x] 在 tests/retrieve/test_visibility.py 直接验证 visible_clause 拒绝非 ready 文档和空身份，复现第 6 步遗留问题。将 lexical.py、vector.py 两处状态判断收拢至 acl.py。用本地 HTTP 模拟响应通过真实 OpenAI SDK 序列化。
- [x] 第 6 步假设 documents.deleted_at 已存在，但 0001 和 0002 均未建列。先在 tests/retrieve/test_visibility.py 验证软删后仍为 ready 的片段无法被两路召回，再补版本 0003、Document 映射和 SQL 谓词，并在生成边界复测。仅迁移测试库。

## 评审及验证结果

- 引用解析先因缺少模块失败，生成链路原有实现未通过 14 项新断言。评审后又复现 9 个边界失败。修复模型响应结构缺失、非法 Unicode、兼容模式清理嵌套编号时产生新引用等问题。
- 旧依赖下限 OpenAI 1.40 缺少 max_completion_tokens，已提高至 1.55.3。该版本在隔离环境通过生成、问答、可见性和迁移测试 51 项。锁文件沿用 3.8.0。
- PostgreSQL 上复现软删字段未映射导致仍可召回。版本 0003 已通过测试库升级、临时表升级和回滚、拒绝带软删记录回滚，以及离线 SQL 生成验证。生产环境先升级表，再切换所有读取进程。
- 独立复核未发现剩余高风险问题。完整回归 104 项通过、1 项跳过（真实精排模型）。16 个 Python 文件通过 Ruff 和格式检查，依赖锁与差异检查通过。
- 生成测试在 HTTP 边界模拟响应，未验证在线模型选句质量。严格模式可复验逐字一致性，不能保证资料真实、完整或仍然有效。
