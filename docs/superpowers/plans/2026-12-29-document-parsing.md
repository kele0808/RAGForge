# Document Parsing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — [Step 11](../../spec/11-parsers.md) 支持 PDF、DOCX 与 Markdown 共用入库链路，失败不写入部分资料。

**Architecture** — 格式校验 → 有资源上限的解析 → 按来源分段 → 原有切块、embedding 与事务。检索和生成只读现有页码和原文。

**Tech Stack** — Python 3.13、pypdf、python-docx、pytest、PostgreSQL、FastAPI。

## Tasks

- [x] 对照 DeepDoc、Docling 和 OmniDocBench，记录可验证的适用边界。
- [x] 在 tests/ingest/test_parser.py 动态生成样例，先验证原实现缺少 parse_file。实现 src/rag/ingest/parser.py 和格式适配器，更新依赖和锁。
- [x] 先验证解析超时、并发、取消和异常路径，再实现隔离执行，控制输入、页数、展开体积和并发。
- [x] 在 tests/api/ 和 tests/ingest/ 验证页码、正文顺序、不可读输入、回滚与重放。接入 pipeline.py、api/ingest.py、boundary.py、errors.py。
- [x] 更新双语文档。独立评审和复测，运行 uv run --locked --extra dev pytest -q、Ruff、uv lock --check、git diff --check。

## Review Focus

页码准确性、跨页拼接、模型调用前失败、解压与工作进程边界、幂等键释放、权限和引用回读。

## 复审记录

独立评审复现了损坏内容流和仅含可见批注的页面被当作空白页跳过的问题。补充回归测试后修复，两类混合文档现在分别返回 invalid_document 和 ocr_required。复审通过。加密 DOCX 的 OLE 标记检测属于启发式判断，无法识别的损坏容器仍会被拒绝。

全量测试 237 项通过，跳过 1 项需下载模型的精排慢测。变更的 13 个 Python 文件通过 Ruff 检查和格式校验，依赖锁校验通过。
