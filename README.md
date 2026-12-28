# RAGForge

**English** · [简体中文](README.zh-CN.md)

**Hybrid search over Markdown in PostgreSQL.** RAGForge stores text and embeddings together, searches them with PostgreSQL full-text search and pgvector, then combines the two rankings with reciprocal rank fusion (RRF).

## Why combine two rankings?

A search for invoice `ADX-156` should keep the exact match even when an embedding favors a different passage. The [hybrid search test](tests/retrieve/test_hybrid.py) models that case. RRF gives each passage credit for its position in each list, so the two search engines can use different scoring scales.

## Try rank fusion

With Python 3.13 and [uv](https://docs.astral.sh/uv/), run this example without a database, model download or API key.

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

`refund` ranks second for keywords and first for vectors. With the default `k = 60` it earns `1/62 + 1/61`, ahead of `invoice` at `1/61`. Check the arithmetic with `uv run pytest -q tests/retrieve/test_fusion.py`.

## Inside the pipeline

| Component | Behavior |
| --- | --- |
| [Ingestion](src/rag/ingest/pipeline.py) | Split Markdown by heading, embed chunks, then store them with the document owner. |
| [Keyword search](src/rag/retrieve/lexical.py) · [Vector search](src/rag/retrieve/vector.py) | Both queries filter for ready documents owned by the supplied user ID. The caller must authenticate the user. |
| [Fusion](src/rag/retrieve/fusion.py) | Merge ranked chunk IDs and return the highest scoring candidates. |
| [Reranking](src/rag/retrieve/rerank.py) | Score up to 50 authorized candidates and keep the top 8 by default. |

## Enable local reranking

Install with `uv sync --extra dev --extra rerank`. Create one ranker per worker process and inject it into each [retrieval service](src/rag/retrieve/service.py) with its authenticated request's searchers.

```python
from rag.config import settings
from rag.retrieve.rerank import CrossEncoderReranker
from rag.retrieve.service import RetrieveService

ranker = CrossEncoderReranker(settings.rerank_model)
# Supply the two searchers from your database session.
retriever = RetrieveService(lexical, vector, reranker=ranker)
```

The first request with at least two candidates loads the model. Pre-cache trusted weights or set `RERANK_MODEL` to a local model directory. Cold starts count toward `RERANK_TIMEOUT_SECONDS` (2 by default). Each process admits up to `RERANK_MAX_CONCURRENCY` jobs (default 2). Overload, timeout and model errors log a warning and return RRF scores and order. A timeout stops waiting. Running threads retain their slots until completion. A permanently stuck model may require a worker restart.

Run offline ranking tests with `uv run --extra dev pytest tests/retrieve/test_rerank.py tests/retrieve/test_service.py`. To download and test the real model, run `uv run --extra dev --extra rerank pytest tests/retrieve/test_rerank.py --runslow -k real`. See the [research notes](docs/research/).

<details>
<summary>Set up PostgreSQL for development</summary>

Use a fresh local PostgreSQL 16 instance with pgvector installed. Run the following as a database administrator. The role and passwords are for isolated local development only.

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

Set `OPENAI_API_KEY` in `.env` for live embeddings. The [test fixtures](tests/conftest.py) use a separate `ragforge_test` database on localhost and truncate its document and chunk tables after database tests. Keep real data out of it.

</details>

[Design and roadmap](docs/spec/README.md) · [Retrieval tests](tests/retrieve/) · [MIT license](LICENSE)
