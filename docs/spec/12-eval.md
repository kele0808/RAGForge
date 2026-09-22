# Step 12 · 小型自评测

**Goal:** 建立一套 20–50 条问题的 golden set，跑一次能算出 **Recall@k** 和 **MRR@k**，输出固定格式 CSV。有数据才有下调参数、比较算法的凭据。

**Prerequisites:** Step 11 完成，PDF/DOCX 也能入库；`POST /retrieve` 可用（或直接 `RetrieveService.retrieve`）。

## 为什么

RAG 效果的关键在**检索命中率**，其次才是生成质量。没有量化指标，任何"我调了 chunk_size 感觉好些"都是错觉。

企业级 RAG 演进 = 加 metric 反复调参。这一步给你一把最小可用的尺子：

- **检索侧**（本步做完）：Recall@k, MRR@k。完全离线，可 CI，可反复跑。
- **生成侧**（本步**不做**，未来）：Faithfulness / Answer Relevancy。需要 LLM-as-judge，费钱，波动大。先把便宜可靠的做出来。

RAGAS / TruLens 是行业方案，但依赖重、上手门槛高。**本步用手写脚本 + CSV**，能跑通再谈引入框架。

## 完成标准

- [ ] `fixtures/eval.jsonl` 有 ≥ 20 条 golden 样本
- [ ] `scripts/evaluate.py` 能跑：读 golden → 跑 `RetrieveService.retrieve` → 计算 Recall@1/5/10, MRR@10 → 输出 CSV
- [ ] CSV 格式固定：一列一 metric，一行一次运行，可 append 便于对比不同 chunk_size / recall_k / rerank 模型
- [ ] 至少一次跑通并 commit 一版 baseline CSV（不 commit golden set 之外的实验数据）
- [ ] `README.md` 加一节「怎么跑评测」

## Files

- Create: `fixtures/eval.jsonl` — golden set，每行一个 JSON
- Create: `scripts/evaluate.py` — 跑一次评测
- Create: `scripts/__init__.py`（空）
- Create: `tests/eval/test_metrics.py` — 测 metric 计算函数正确性
- Modify: `README.md` — 加「评测」小节

## Golden set 格式

`fixtures/eval.jsonl`，一行一个：

```jsonl
{"question": "病假超过三天需要什么", "expected_chunk_ids": ["<chunk-uuid-1>"], "notes": "sample.md 病假段"}
{"question": "发票号 ADX-156 状态", "expected_chunk_ids": ["<chunk-uuid-2>", "<chunk-uuid-3>"], "notes": "多命中"}
```

字段：

- `question`（必填）：用户提问原文
- `expected_chunk_ids`（必填，list[str]）：应该被检索到的 chunk_id。允许多个（问题跨段）
- `notes`（可选）：人写的备注，评测本身不用，方便回头看

> **Golden set 从哪来**：先手工写。跑一次 ingest 拿到 chunk_ids，再基于 sample 内容写 20 条你已经知道答案的问题。**不要用 LLM 生成 golden**——测的是检索，用生成的 LLM 又混进 LLM 判断，闭环。

## 指标定义

对每个 golden question：

- `retrieved` = `retrieve(question, top_k=K)` 返回的 chunk_id 列表（按分数降序）
- `hit@k`：`expected_chunk_ids` 中**至少一个**出现在 `retrieved[:k]`，1 或 0
- `rr` (reciprocal rank)：第一个命中的位置 `1/rank`，一个都没命中记 0

汇总：

- `Recall@k = sum(hit@k) / N`（问题数）
- `MRR@k = sum(rr) / N`（rr 上限对 k 位置外的命中记 0）

**为什么 Recall 用「至少一个命中」而不是「全部命中」**：企业级 RAG 用户看到 8 条 chunk，只要**其中一条**支撑答案就算成功。要求全命中太严格，也和实际使用不符。如果 golden 想区分「主命中」vs「相关命中」，加权重字段是**下一版**的事，本步不做。

## `scripts/evaluate.py` 契约

CLI：

```bash
python scripts/evaluate.py \
    --golden fixtures/eval.jsonl \
    --user-id evaluator \
    --top-k 10 \
    --out reports/eval-YYYYMMDD-HHMMSS.csv
```

输出 CSV（每次一行 append）：

```csv
timestamp,git_sha,rerank_model,rerank_candidates,recall_k,n_questions,recall_at_1,recall_at_5,recall_at_10,mrr_at_10,fallback_count
2026-09-22T22:10:00Z,abc1234,BAAI/bge-reranker-base,50,50,25,0.68,0.88,0.92,0.74,0
```

关键列：
- `git_sha`：便于关联代码版本
- `rerank_model` / `rerank_candidates` / `recall_k`：本次实验的关键 hyperparam
- `fallback_count`：Step 7 rerank fallback 触发了几次，Recall 断崖式下降时用来 debug

## 指标计算（写进测试）

```python
# src/rag/eval/metrics.py（新建）

def hit_at_k(expected: set[str], retrieved: list[str], k: int) -> int:
    return 1 if any(cid in expected for cid in retrieved[:k]) else 0

def reciprocal_rank(expected: set[str], retrieved: list[str], k: int) -> float:
    for i, cid in enumerate(retrieved[:k], start=1):
        if cid in expected:
            return 1.0 / i
    return 0.0

def aggregate(rows: list[dict]) -> dict:
    """rows: [{"hit@1":0/1, "hit@5":0/1, ..., "rr":float}], 输出各 metric 的平均。"""
```

单测：

```python
def test_hit_at_k_at_least_one_match():
    assert hit_at_k({"a", "b"}, ["c", "a", "d"], k=3) == 1
    assert hit_at_k({"a"}, ["b", "c", "d"], k=3) == 0
    assert hit_at_k({"a"}, ["b", "a"], k=1) == 0  # a 在第 2 位不算 @1

def test_reciprocal_rank():
    assert reciprocal_rank({"a"}, ["b", "a", "c"], k=5) == 0.5
    assert reciprocal_rank({"a"}, ["b", "c"], k=5) == 0.0
```

## 手工验收循环

1. 跑一次 baseline，`Recall@5` 假设 = 0.7
2. 调 `chunk_size`（Step 3 的 `max_tokens=400 → 300`）
3. 重跑评测，比对 CSV
4. 有明确 delta（+3%）才保留改动，直觉调参一律否

这是 RAG 项目区别于"面向 demo 编程"的唯一方式。

## 不要做的事

- **不要一开始就上 RAGAS**：RAGAS 依赖 LangChain、需要 OpenAI key、跑一次几美元、还波动。先用可离线的 Recall/MRR。
- **不要用 LLM 生成 golden set**：会把 embedder 模型的偏好泄漏进"标准答案"，测出来虚高。
- **不要评测生成侧**：这是本步的边界。生成质量（faithfulness、answer relevancy）需要 LLM-as-judge，是下一步或独立步骤。
- **不要把评测跑进 CI**：真跑要连 DB，慢。CI 只跑 `test_metrics.py`。

## RAGFlow 对照

RAGFlow 有 `sdk/python/test/test_sdk_api/`——但那是接口 smoke test，不是 RAG 效果评测。他们的"评测"基本靠 Web UI 里点问题看答案 + 用户反馈。

- **采纳**：把 golden set 当 fixture、评测跑成脚本
- **不采纳**：靠人肉/UI 点选评估——不可复现，没法比较

## Commit

```bash
git commit -m "$(cat <<'EOF'
Add small offline eval harness with Recall@k and MRR.

EOF
)"
```

## 做完 12 步之后

第一期结束，你有了：

- 能问答的 RAG（Step 1–8）
- 能编排的图（Step 9）
- HTTP 接口（Step 10）
- PDF / DOCX（Step 11）
- **可量化的效果基线**（本步）

接下来才能理性讨论：

- 上 zhparser / ParadeDB 提中文全文
- 换 embedding 模型（3-small → 3-large）
- 换 rerank 模型（bge v1 → v2-m3）
- 上 Langfuse observability
- 接 arq / Celery 异步入库
- 上 PG RLS（Step 6 里已说升级路径）
- 加认证 / 多租户 / 分享

每一样都用**本步的评测脚本量化 delta**，不是凭感觉。这才是企业级 RAG 该有的迭代方式。
