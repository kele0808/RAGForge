# Step 7 · Rerank

**Goal:** RRF 之后的候选（默认 50）用 cross-encoder 重新打分，截断为生成用的 TopK（默认 8）。

**Prerequisites:** Step 6 的 `RetrieveService`。

## 为什么

RRF 只融合排名，不理解「问题和这段话是否真相关」。Cross-encoder 同时看 query 和 document，适合精排小候选集。不要用 rerank 替代召回，也不要把 8B embedding 当成精排。

## 完成标准

- [x] `Reranker.rerank(query, hits) -> list[ChunkHit]` 按新分数降序
- [x] `RetrieveService`：ACL → 多路 recall_k → RRF 取 `rerank_candidates` → rerank → `top_k`
- [x] 单测用 fake reranker（按关键词是否出现打分），不强制 CI 下载大模型
- [x] 配置可切换：`RERANK_MODEL` 默认 `BAAI/bge-reranker-base`
- [x] 候选少于 2 条时 skip 模型，原样返回
- [x] **rerank 失败降级为返回 RRF 结果**（不 raise，log warning）；测试覆盖：注入一个 `raise RuntimeError` 的 Reranker，`retrieve` 仍返 `fused[:top_k]`

## Files

- Create: `src/rag/retrieve/rerank.py`
- Modify: `src/rag/retrieve/service.py`
- Modify: `src/rag/config/runtime.py`

```python
rerank_model: str = "BAAI/bge-reranker-base"
rerank_candidates: int = 50
```

- Modify: `pyproject.toml`：新增可选依赖组 `[project.optional-dependencies].rerank = ["sentence-transformers>=3.0"]`（`sentence-transformers` 会拉 `torch` ~500MB；CI 只跑 FakeReranker 不需要装，opt-in `uv sync --extra rerank`），并注册 pytest marker `slow`
- Create: `tests/retrieve/test_rerank.py`
- Create: `tests/retrieve/test_service.py` — Stub lex/vec 端到端断言最终顺序来自 reranker（fusion / rerank 各自单测覆盖不到的盲区）
- Modify: `tests/conftest.py` — 加 `--runslow` 开关（见下）

## Interfaces

```python
class Reranker:
    def rerank(self, query: str, hits: list[ChunkHit]) -> list[ChunkHit]:
        """Return new list, same hits, score replaced by model score, sorted desc."""


class FakeReranker(Reranker):
    """For tests: score = 1.0 if query substring in content else 0.0."""


class CrossEncoderReranker(Reranker):
    def __init__(self, model_name: str): ...
```

`RetrieveService` 构造函数注入 `Reranker`，测试注入 `FakeReranker`。生产注入 `CrossEncoderReranker`。

流程：

```text
req.top_k = 8
recall = 50
all_hits = gather(*(s.search(...) for s in searchers))
fused = rrf(all_hits, top_k=recall)          # 最多 50
fused = fused[:settings.rerank_candidates]
try:
    reranked = await asyncio.to_thread(reranker.rerank, req.query, fused)
except Exception as e:
    logger.warning("rerank failed, falling back to RRF order: %s", e)
    reranked = fused
return reranked[:req.top_k]
```

注意：
1. RRF 的 `top_k` 此时是候选数 50，不是最终 8。最终截断发生在 rerank 之后。
2. **rerank 失败必须降级**（SRE 层面）——rerank 是可选优化，服务挂 / 模型 OOM / 超时不应拖垮整个检索。用户仍能拿到未精排的答案，只是相关度稍差。降级路径走一次要打 `WARN` 日志，未来接观测时汇总看有多少 fallback（Step 12 Eval 会验证 fallback 情况下 Recall 掉多少）。

## FakeReranker 单测（必须有）

hits 顺序故意排错：

```python
query = "医院证明"
hits = [
    ChunkHit(..., content="食堂菜单", score=0.99),
    ChunkHit(..., content="病假需要医院证明", score=0.10),
]
out = FakeReranker().rerank(query, hits)
assert "医院证明" in out[0].content
```

再测 `RetrieveService`：lexical/vector 用 stub 返回固定列表，断言最终 `[:top_k]` 来自 reranker 排序。

## 真模型（手工）

第一次本地下载 `BAAI/bge-reranker-base` 可能较慢。CI 默认不跑真模型。用 pytest 自定义 flag `--runslow` 打开：

```bash
uv run --locked --extra dev --extra rerank pytest tests/retrieve/test_rerank.py --runslow -k real
```

没有 GPU 用 CPU 即可，候选 50 条可接受。

## `--runslow` 开关（写进 conftest.py）

```python
# tests/conftest.py
def pytest_addoption(parser):
    parser.addoption(
        "--runslow",
        action="store_true",
        default=False,
        help="Run tests marked as slow (real model downloads, network).",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--runslow"):
        return
    skip_slow = pytest.mark.skip(reason="need --runslow (real model / network)")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip_slow)
```

在 `pyproject.toml` 里注册 marker，防止 `PytestUnknownMarkWarning`：

```toml
[tool.pytest.ini_options]
markers = [
  "slow: 需要 --runslow 才跑（真模型下载、网络访问）",
]
```

真模型测试写法（当环境未装 `sentence_transformers` 时优雅跳过）：

```python
@pytest.mark.slow
def test_cross_encoder_reranker_real_model():
    pytest.importorskip("sentence_transformers")
    reranker = CrossEncoderReranker("BAAI/bge-reranker-base")
    ...
```

## 不要做的事

- 不要对全库跑 cross-encoder
- 不要把 rerank 分数和 RRF 再加权混一次（rerank 分数直接作为最终 score）
- 不要在 rerank 里再打一遍 OpenAI embedding

## 常见坑

- sentence-transformers 把 query-document pair 顺序写反：必须 `(query, content)`。
- 在 async 事件循环里直接跑同步模型推理会卡住。用 `asyncio.to_thread(reranker.rerank, ...)`。
- 忘了截断 8 条：prompt 会膨胀，费用和幻觉都上升。
- 把 `<2 skip` 契约写在**每个** Reranker 子类里：加新实现时容易漏。放**基类模板方法**里一次搞定，子类只实现 `_score`。
- `sentence-transformers` 塞进 `[project.dependencies]`：CI 每次跑测试都要拉 torch ~500MB。放 `[project.optional-dependencies].rerank`，读者显式 opt-in。
- **rerank 失败让整个 retrieve 挂**：SRE 层面反面案例。rerank 是可选，用 try/except 降级为 RRF 顺序，log warning 让告警可见——**不要 silent 吞掉**。
- **降级用 `except: pass` 静默吞异常**：违反 norms「要么处理要么让它挂」。必须记 warning 日志带原始异常。

## RAGFlow 对照

RAGFlow 在 `rag/llm/rerank_model.py` 做了**工厂 + 多后端**（Xinference / bge-local / Jina / Cohere / Voyage / Youdao 等），`rag/nlp/search.py` 走 `RerankModel[factory]()` 拿实例再 `.similarity(query, docs)`。

**采纳**「Reranker 是可替换后端」这个抽象——我们的 `Reranker` 基类就是这个意思。

**不采纳**工厂式后端选择器：本步只有 1 个生产实现（bge-reranker-base 走 `sentence_transformers.CrossEncoder`），提前铺工厂就是提前铺下一片。未来要接 Xinference / Cohere，新加一个 `Reranker` 子类就行，`RetrieveService` 不用动。

## Commit

```bash
git commit -m "$(cat <<'EOF'
Rerank hybrid candidates with a cross-encoder.

EOF
)"
```

## 下一步

[08-citations.md](./08-citations.md)：答案必须能指回 chunk。

## 本轮评审补充（优先于上方伪代码）

- [x] `RERANK_TIMEOUT_SECONDS` 默认 2 秒，`RERANK_MAX_CONCURRENCY` 默认每进程 2 个任务，均须为正数。满载立即回退，主动超时后仍在运行的推理继续占位。调用方取消须向上传播。
- 使用独立、有并发上限的工作线程执行推理。日志记录异常类型和回退原因，避免异常文本泄露问题或文档。共享同一 AsyncSession 的两路查询串行执行，独立会话可并发。
