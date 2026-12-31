# Conversational Retrieval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — [Step 9](../../spec/09-graph.md) 对有上下文的追问消解指代，歧义时停止，无静默回退。

**Architecture** — LangGraph 单次上下文保存可信依赖和身份，三个异步节点复用检索及引用模块。

**Tech Stack** — Python 3.13、LangGraph 1.x、Pydantic、OpenAI、PostgreSQL、pytest。

## Tasks

- [x] 调研 RAGFlow、QReCC 与 MTRAG-UN，记录取舍。
- [x] tests/generate/test_rewrite.py 先红。实现 src/rag/generate/rewrite.py，复用生成响应校验，运行 pytest -q tests/generate。
- [x] tests/qa/test_multi_turn.py 先红。补依赖、配置与 AnswerStatus，创建 graph/state.py、graph/rag_graph.py 和包入口。覆盖无历史、澄清、并发、取消与总时限。
- [x] 用 tests/qa/test_multi_turn_acl.py 验证 PostgreSQL 跨轮可见性。更新双语 README，独立评审。
- [x] 运行 uv run --locked --extra dev pytest -q、uv lock --check、Ruff、git diff --check。

## Review Focus

身份边界、无隐式追踪、未授权历史、超时资源清理、历史变更、结构化输出和测试可重现性。无持久化和跨轮命中复用。

## 评审与验证记录

- 基线 104 项通过。先复现缺少改写和图模块的失败，再验证调用方修改历史、无效 Unicode、控制字符与无效身份等边界。
- 独立评审发现全角数字、负号和百分比变化可漏检。新增失败用例，修复数字标识检查。改写时限移到共享入口，独立调用也受限。
- 本地模拟上游 LangChain 追踪器原先收到 5 次运行记录。隔离任务上下文后为 0。调用方原有回调设置保持不变。服务依赖不能依赖隐式上下文注入。
- OpenAI 1.55.3 和 LangGraph 1.0.0 组合通过 107 项生成、问答及图测试。修复两种 HTTPX 同时安装时测试选择错误传输层的问题。旧版本组合有 LangChain 序列化器默认值和 pytest-asyncio 配置弃用提示。
- 锁定环境全套 164 项通过，真实精排模型 1 项跳过。13 个 Python 文件通过 Ruff 和格式检查。uv lock --check 和 git diff --check 通过。PostgreSQL 实测撤回文档后不沿用前轮证据。
- 限制包括离线模拟模型、未经压测的 5 秒和 30 秒等待预算、无法仅凭输入验证历史归属，以及数字校验不能检测全部语义漂移。没有保存会话或运行检查点。
