# RAGForge

[English](README.md) · **简体中文**

**用 PostgreSQL 对 Markdown 文档做混合检索。** RAGForge 将正文和向量存进同一个数据库，分别用 PostgreSQL 全文检索和 pgvector 查找候选片段，再用倒数排名融合（RRF）合并结果。

## 为什么要融合两份排名？

搜索发票号 `ADX-156` 时，即使向量模型认为另一段文字更相似，也应保留精确匹配的片段。[混合检索测试](tests/retrieve/test_hybrid.py)用这个场景描述预期行为。RRF 按片段在各自列表中的名次计分，两路检索可以使用不同的评分尺度。

## 试跑排名融合

准备 Python 3.13 和 [uv](https://docs.astral.sh/uv/) 即可运行。无需数据库、模型或 API 密钥。

```bash
git clone https://github.com/kele0808/RAGForge.git
cd RAGForge
uv sync --extra dev
uv run python - <<'PY'
from rag.retrieve.fusion import rrf_fuse

keywords = ["invoice", "refund", "policy"]
vectors = ["refund", "payment"]
print([doc for doc, score in rrf_fuse([keywords, vectors])])
PY
```

```text
['refund', 'invoice', 'payment', 'policy']
```

`refund` 在关键词结果中排第二，在向量结果中排第一。默认 `k = 60` 时，它得到 `1/62 + 1/61`，超过只得到 `1/61` 的 `invoice`。运行 `uv run pytest -q tests/retrieve/test_fusion.py` 可以核对分数。

## 检索流程

| 组件 | 工作方式 |
| --- | --- |
| [入库](src/rag/ingest/pipeline.py) | 按标题切分 Markdown，生成向量，再将片段与文档所有者信息一起写入。 |
| [全文检索](src/rag/retrieve/lexical.py) · [向量检索](src/rag/retrieve/vector.py) | 两路查询都只检索指定用户拥有且状态为 ready 的文档。调用方负责验证用户身份。 |
| [融合](src/rag/retrieve/fusion.py) | 合并两路片段 ID，按融合得分返回候选片段。 |
| [精排](src/rag/retrieve/rerank.py) | 默认对最多 50 条可见候选打分，取前 8 条。 |

## 启用本地精排

执行 `uv sync --extra dev --extra rerank`。每个进程创建一个精排器，在各请求的[检索服务](src/rag/retrieve/service.py)中复用它。

```python
from rag.config import settings
from rag.retrieve.rerank import CrossEncoderReranker
from rag.retrieve.service import RetrieveService

ranker = CrossEncoderReranker(settings.rerank_model)
# lexical 和 vector 由调用方用当前请求的数据库会话构造。
retriever = RetrieveService(lexical, vector, reranker=ranker)
```

首次有至少两条候选时才加载模型。建议预先缓存可信权重，或用 `RERANK_MODEL` 指向本地模型目录。冷启动计入 `RERANK_TIMEOUT_SECONDS`（默认 2 秒）。每进程最多同时运行 `RERANK_MAX_CONCURRENCY` 个任务（默认 2 个）。满载、超时或模型报错时记录告警，返回 RRF 分数与顺序。超时只结束等待，运行中的线程会继续占位，永久卡住时可能需要重启进程。

离线测试用 `uv run --extra dev pytest tests/retrieve/test_rerank.py tests/retrieve/test_service.py`。下载并验证真实模型用 `uv run --extra dev --extra rerank pytest tests/retrieve/test_rerank.py --runslow -k real`。参见[研究记录](docs/research/)。

<details>
<summary>配置本地 PostgreSQL 开发环境</summary>

准备安装了 pgvector 的全新本地 PostgreSQL 16 实例，以数据库管理员身份运行以下命令。示例账号和密码仅限隔离的本地开发环境。

```bash
psql postgres <<'SQL'
CREATE USER rag WITH PASSWORD 'rag';
CREATE DATABASE ragforge OWNER rag;
CREATE DATABASE ragforge_test OWNER rag;
SQL
psql ragforge -c 'CREATE EXTENSION IF NOT EXISTS vector;'
psql ragforge_test -c 'CREATE EXTENSION IF NOT EXISTS vector;'
cp .env.example .env
uv run alembic upgrade head
```

调用真实向量模型时，在 `.env` 中设置 `OPENAI_API_KEY`。[测试环境](tests/conftest.py)固定使用本机独立的 `ragforge_test` 数据库，数据库测试结束后会清空文档表和片段表。请勿存入真实数据。

</details>

[设计与路线图](docs/spec/README.md) · [检索测试](tests/retrieve/) · [MIT 许可](LICENSE)
