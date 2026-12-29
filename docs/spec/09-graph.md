# Step 9 · 问题改写与 LangGraph

> [Step 13A](13-evidence-pipeline.md) 已更新改写协议，模型只选择历史用户轮次，当前问题由服务端原样保留。下文保留原始设计供追溯。

**Goal:** 多轮对话时把「那病假呢」改写成独立问题，再走既有 `RetrieveService` + `AnswerGenerator`。LangGraph 只编排，不拥有索引。

**Prerequisites:** Step 8 的 `ask` 返回 `Answer`。

## 为什么现在才上图

前 8 步没有图也能问答。图的价值是：状态、多轮、以后加「检索不够就再搜一次」。过早上 LangGraph 会让你分不清是检索错了还是图错了。

## 完成标准

- [x] `rewrite_question(question, history) -> str | None`：无 history 时原样返回
- [x] 有 history 时，fake LLM 可测：prompt 含历史和当前句
- [x] `rag_graph` 节点顺序：`rewrite → retrieve → generate`
- [x] 单轮（history=[]）与直接 `ask` 行为一致（同一 retriever/generator 注入时）
- [x] graph 不 import `rag.ingest`，不写 PG

## 接口与状态

```python
async def run_rag(
    *,
    user_id: str,
    question: str,
    retriever: RetrieveService,
    generator: AnswerGenerator,
    history: list[Turn] | None = None,
    rewrite_client: AsyncOpenAI | None = None,
) -> Answer: ...
```

- [改写](../../src/rag/generate/rewrite.py) 的独立入口为异步 `rewrite_question(question, history, *, client=None) -> str | None`。有历史时必须提供客户端。图与独立入口共用已校验的 Conversation 改写逻辑。
- [状态](../../src/rag/graph/state.py) 将问题、历史副本和逐步产生的 rewritten、hits、answer 与独立 RequestContext 区分。身份和请求依赖只属于后者。
- [图](../../src/rag/graph/rag_graph.py) 使用 LangGraph 1.x runtime context。正常路径 START → rewrite → retrieve → generate → END，歧义路径 rewrite → END。生成和检索都用同一个独立问题。图不入库、不写 checkpoint、不调用 RetrievalQA 或工具。
- [响应校验](../../src/rag/generate/completion.py) 供改写与生成共用。响应文本上限 16 KiB，改写最多 1024 输出 token。提示约束为单个独立问题，服务端能检查结构和单行格式，不能证明模型一定遵循语义指令。

### 决策与失败语义

- [x] 无历史跳过改写模型，直接使用原问题，与 ask 保持一致。有历史时以单独系统消息和 JSON 数据指令改写，只允许结构化 `{"question":"完整问题"}` 或 `{"question":null}`。后者表示需用户澄清。此时返回固定提示、空引用和 needs_clarification，立即结束。无检索证据沿用 no_evidence。
- [x] 任何额外字段、重复键、拒绝、截断、空白、多行、超过 2000 字或缺失当轮数字标识的输出均抛 InvalidRewriteError。不得用原问题重试。检查当前问题中含十进制数字的标识集合，包括常见负号和百分号，新增数字标识须来自历史。该检查无法判定自然语言同义或否定关系。
- [x] 改写等待上限 REWRITE_TIMEOUT_SECONDS 默认 5 秒，总时限 RAG_TIMEOUT_SECONDS 默认 30 秒，均须为正且有限。超时抛 TimeoutError。其他依赖错误与取消原样传播。全图不配置自动重试，SDK 自身重试受等待上限约束。

### 请求边界

- [x] 入口只接受已认证身份、非空问题（上限 2000 字）和当前会话的历史消息。按 Step 10 的 Turn 定义最多 20 条，每条非空且不超过 2000 字，累计最多 12000 字。仅接受 user / assistant 和 content，拒绝其他字段。不得静默截断。调用方负责历史归属，输入文本不构成授权。
- [x] 身份和依赖经 LangGraph 单次调用的 runtime context 提供，禁止用模型结果覆写。图结构可复用，无持久化、无历史缓存，不把原始历史传给检索或生成。只返回本次 Answer，不输出内部状态。在隔离的 asyncio 任务上下文中运行，禁用自动 LangSmith 追踪，避免继承调用方回调。依赖需显式注入，不能依赖调用方 ContextVar。
- [x] 每次重新按用户身份检索 Top 8。跨请求共享图时每个请求独立注入数据库会话。使用当前证据生成，禁止把上一轮文本当证据。仅可在上游重新提交问题后开启新请求，不从旧快照恢复命中。

### 验收

- [x] 离线覆盖单轮对齐、正确改写、澄清短路、伪造身份、超限、并发隔离、节点超时、取消清理和错误传播。真实 PostgreSQL 验证多轮中权限和已删除资料不因历史而绕过。
- [x] [研究依据](../research/conversational-retrieval.md)、接入文档、独立评审、锁文件和全套回归齐备。


## 交付

提交信息 `Orchestrate rewrite, retrieve, and generate with LangGraph.`。下一步 [HTTP 接口](10-api.md) 需保留澄清状态，并在调用前验证身份与历史归属。
