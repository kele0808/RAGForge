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

> [!IMPORTANT]
> The [retrieval service](src/rag/retrieve/service.py) imports `rag.retrieve.rerank`, which is missing from this checkout. End-to-end Q&A and the full test suite are blocked. The fusion example above runs independently. The HTTP API and structured citations are planned.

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
