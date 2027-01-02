# RAGForge

**English** · [简体中文](README.zh-CN.md)

[Publication receipts and legacy inventory](docs/spec/27-publication-visibility.md)

[Reviewed-only deployments and upgrade permissions](docs/spec/26-reviewed-ingestion.md)

[Reviewed ingestion jobs and worker deployment](docs/spec/25-ingestion-jobs.md)

[Filtered vector retrieval and diagnostics](docs/spec/23-filtered-retrieval.md)

[Package layout, import migration and quality checks](docs/spec/22-package-boundaries.md)

**Hybrid search over Markdown, text-based PDFs and DOCX in PostgreSQL.** RAGForge stores text and embeddings together, searches them with PostgreSQL full-text search and pgvector, then combines the two rankings with reciprocal rank fusion (RRF).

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

The first request with at least two candidates loads the model. Pre-cache trusted weights or set `RERANK_MODEL` to a local model directory. Cold starts count toward `RERANK_TIMEOUT_SECONDS` (2 by default). Each process admits up to `RERANK_MAX_CONCURRENCY` jobs (default 2). Overload, timeout and model errors log a warning and return RRF scores subject to identifier coverage ordering. A timeout stops waiting. Running threads retain their slots until completion. A permanently stuck model may require a worker restart.

Run offline ranking tests with `uv run --extra dev pytest tests/retrieve/test_rerank.py tests/retrieve/test_service.py`. To download and test the real model, run `uv run --extra dev --extra rerank pytest tests/retrieve/test_rerank.py --runslow -k real`. See the [research notes](docs/research/).

## Answers with citations

Existing deployments must run `uv run alembic upgrade head` before deploying the updated queries. Revision `0003` adds a nullable `documents.deleted_at`. Retire old readers before setting deletion timestamps. Rolling back to older readers could expose deleted content. The downgrade refuses to drop the column while deletion timestamps exist.

`ask` and `AnswerGenerator.generate` now return an `Answer`. Migrate string consumers to `answer.text` and check `answer.status` and `answer.citations`. Strict mode requires a model supporting structured JSON Schema output.

```python
from rag.generate.answer import AnswerGenerator
from rag.qa import ask

# Supply an AsyncOpenAI client and a request-scoped retrieval service.
answer = await ask(
    "Does sick leave require a certificate?",
    user_id=authenticated_user_id,
    retriever=retriever,
    generator=AnswerGenerator(client),
)
for citation in answer.citations:
    print(citation.n, citation.source, citation.page, citation.quote)
```

| Status | Meaning |
| --- | --- |
| `extracted` | The model selected passages. The service rendered verbatim text and numbered markers. |
| `no_evidence` | No usable evidence or the model abstained. Empty retrieval skips generation. |
| `invalid_evidence` | An invalid selection, truncation or provider refusal rejects the whole answer. Transport errors propagate. |
| `unverified` | Only `AnswerGenerator(client, mode="compatible")` allows free text and potentially missing citations. |

Strict chat displays each selected parent once in first-selection order. Every stored child is quoted in source order with its own marker, including conditions the model did not select. Legacy chunks without parent metadata stand alone. A response can have more citations than model selections. Use `answer_range` for trusted markers and `chunk_range` to recover the quotation. Both are zero-based, half-open Unicode code-point offsets. Original file offsets (`char_range`) remain unset. Render content as plain text. Never interpret embedded HTML or numbers in the source as links. Exact provenance does not guarantee relevance or coverage of exceptions.

The single-turn ask helper uses the same question validation (nonblank, up to 2,000 characters), timeout and SQL permission checks as chat. A full answer may exceed the history message limit. Send authorized user turns only for follow-ups. For mixed sources or separate SQL sessions, supply an explicit context_reader that verifies the origin of every hit.

[Citation contract](docs/spec/08-citations.md) · [Research notes](docs/research/extractive-citations.md) · [Database integration test](tests/generate/test_citation_acl.py)

## Follow-up questions

```python
from rag.generate.answer import AnswerGenerator
from rag.graph import run_rag

answer = await run_rag(
    user_id=authenticated_user_id,
    question="What about sick leave?",
    history=[
        {"role": "user", "content": "How much notice does personal leave require?"}
    ],
    retriever=retriever,
    generator=AnswerGenerator(client),
    rewrite_client=client,
)
```

Inject the authenticated identity, a request-scoped retriever and an AsyncOpenAI client supporting structured output. The rewriter sees user turns only. One selected user turn goes to embedding, reranking and answer generation. The caller supplies the roles. Empty history skips rewriting. Ambiguous references reported by the model produce `needs_clarification` with no citations. Invalid rewrites raise `InvalidRewriteError`. The rewrite and overall deadlines default to 5 and 30 seconds, configured through `REWRITE_TIMEOUT_SECONDS` and `RAG_TIMEOUT_SECONDS`. Timeouts raise `TimeoutError` without retrying the original question.

Verify history ownership and redact withdrawn sensitive content before calling. Supply at most 20 user or assistant messages, up to 2,000 characters each and 12,000 in total. The current question allows 2,000 characters. The graph keeps no session memory and retrieves fresh evidence each time a question resolves. It isolates inherited tracing callbacks and context variables, so pass dependencies explicitly.

[Conversation contract](docs/spec/09-graph.md) · [Research notes](docs/research/conversational-retrieval.md)

## Private HTTP service

**Migration 0012** enables row security for documents and chunks. Use separate DATABASE_URL values for migrations and the API. [Grant runtime privileges](docs/spec/20-row-security.md) before starting the service. Shared deployments reject privileged or incomplete logins. Integration tests create a temporary login in the isolated test cluster.

**Department sharing** defaults off. After [0011 and role setup](docs/spec/19-department-sharing.md), enable `DEPARTMENT_SHARING_ENABLED=true` only for approved deployments. Retrieval and single-turn chat may include department documents. Chat with history searches private documents only. Show users the scope from `X-Retrieval-Scope`.

**Breaking change in 0010** — Drain legacy services before migration. Register a unique, non-reusable gateway subject per tenant membership. Unknown or disabled subjects are denied. Old documents remain isolated from HTTP until an administrator verifies the complete manifest including deleted rows. [Directory grants and cutover](docs/spec/18-principal-directory.md).

**Upgrade requirement** — External model calls default to denied, even with an API key. Review the endpoint (including OPENAI_BASE_URL), retention and permitted inputs before setting `MODEL_EGRESS_ALLOWED` in .env. For example, `MODEL_EGRESS_ALLOWED='["document_embedding","query_embedding"]'` enables uploads and retrieval. Add `answer_generation` to send evidence and `history_rewrite` for follow-ups. Selected history can also travel with queries and answers. Denied calls return HTTP 403 `model_egress_denied`. Earlier authorized calls can incur charges. To revoke, set `[]` and restart all workers. [Data by purpose](docs/spec/17-model-egress.md).

Prepare PostgreSQL with pgvector and configure DATABASE_URL and OPENAI_API_KEY. The example binds only to loopback. Assess table locking for revision 0004 before migrating large datasets. Downgrading drops upload deduplication records.

```bash
uv sync --locked --extra dev
uv run --locked alembic upgrade head
uv run --locked uvicorn rag.main:app --host 127.0.0.1 --port 9000 --no-proxy-headers --no-access-log
```

**Business routes deny access by default.** Set `TRUSTED_GATEWAYS` to a JSON array of controlled direct gateway addresses, for example `["10.20.0.7/32"]`. For a remote gateway, bind to a private address and enforce network isolation and encrypted transport. Trusting loopback also trusts local processes. The gateway must authenticate requests, remove external Forwarded, X-Forwarded-For and identity headers, then inject exactly one `X-Authenticated-User`. Use stable 1–128 character IDs containing ASCII letters, digits and `._:@-`. Omit identity fields from request bodies.

| Route | Usage |
| --- | --- |
| POST /ingestion-jobs | Submit registration_id with Idempotency-Key. Returns 202 for a reviewed object version. |
| GET /ingestion-jobs/{job_id} | Owner-only status and published document ID. |
| DELETE /ingestion-jobs/{job_id} | Cancel an owned queued or running job. |
| POST /documents | Reviewed-only mode returns 403 review_required. Otherwise, One UTF-8 Markdown, text PDF or DOCX file in the multipart field file. Supply Idempotency-Key. Returns 201 with document ID, status and chunk count. |
| DELETE /documents/{id} | Owner-only soft deletion returns 204. Absent, deleted and foreign documents return 404. |
| POST /retrieve | `{"query":"policy","top_k":8}` returns hits. |
| POST /chat | `{"question":"What is the policy?","history":[]}` returns text, citations and status. |
| GET /health and GET /ready | Public process and database probes. Neither checks model configuration or access. |

Use a new random key for each logical upload. Retry with the same key, filename and bytes. In-flight or withdrawn uploads return 409 and mismatched content returns 422. Retries after a failed commit can incur another embedding charge. Defaults are 60 requests per user per minute per worker, 45 seconds per request and 256 KiB per Markdown upload or 5 MiB per PDF or DOCX. Enforce global quotas and connection limits at the gateway. Benchmark before sizing production capacity.

The private schema is available at `/openapi.json`. Errors contain code and request_id, matching X-Request-ID. Enable INFO for rag.api.boundary to record route, status and duration. Keep request bodies, identity headers and query strings out of gateway logs.

[API contract](docs/spec/10-api.md) · [Upload retries](docs/research/private-http-api.md) · [Integration tests](tests/api/test_lifecycle.py)

## Document parsing and provenance

Setting INGESTION_BUCKET defaults to reviewed jobs only. Pin INGESTION_MODE=reviewed to fail startup if the bucket is missing. Revoke document and chunk INSERT from the API and use a separate worker login. Explicit mixed mode allows unreviewed synchronous uploads during migration. See [cutover instructions](docs/spec/26-reviewed-ingestion.md).

[Offline document inspection](docs/spec/21-document-review.md) uses the upload parser. Run `python -m rag.ingest.inspection source.pdf --out review.json` in a private directory. Compare the full text with the original, then run the same command with `--verify review.json` in place of `--out review.json`. The report contains sensitive text. Verification does not authorize uploads.

Use `parse_file(path)` for local text extraction or `await pipeline.ingest_file(path, owner_id=...)` for local ingestion. The upload route accepts one `.md`, `.markdown`, `.pdf` or `.docx` file. Binary parsing requires Linux resource limits and an installed package. Each application process can run two parser subprocesses concurrently. Budget memory accordingly. The workers run without the application environment. Use container isolation and egress restrictions as well.

PDF citations retain one-based physical page numbers, including gaps for blank pages. The default limit is 100 pages. A detected scan without readable text rejects the entire PDF with `422 ocr_required`. Run OCR separately and verify the result. Word extraction preserves body paragraphs and simple tables in order, without assigning page numbers. Review mixed image/text pages, headers, footers, multi-column layouts and complex tables manually. Detected corruption or encryption aborts ingestion.

Configure `MAX_UPLOAD_BYTES`, `MAX_BINARY_UPLOAD_BYTES`, `MAX_PDF_PAGES` and `PARSER_TIMEOUT_SECONDS`. Over-budget requests return 413, saturation 503 and timeouts 504. See the [parser contract](docs/spec/11-parsers.md) and [research notes](docs/research/document-parsing.md).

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

Live embeddings require both `OPENAI_API_KEY` and the relevant purpose in `MODEL_EGRESS_ALLOWED`. The [test fixtures](tests/conftest.py) use a separate `ragforge_test` database on localhost and truncate its document and chunk tables after database tests. Keep real data out of it.

</details>

[Design and roadmap](docs/spec/README.md) · [Retrieval tests](tests/retrieve/) · [MIT license](LICENSE)

## Retrieval evaluation

Use a migrated PostgreSQL development database with TEMP privileges. The default run uses local character vectors, full-text search and RRF without model credentials.

```bash
uv run --locked python scripts/evaluate.py --out reports/eval.csv
```

Each run evaluates 24 questions over 120 passages from the [Chinese XQuAD subset](fixtures/NOTICE.md) in temporary tables, rolls back and appends one row. Supply matching `--golden` and `--corpus` files to change datasets. Compare the [offline baseline](reports/baseline.csv) only across compatible inputs and settings. Hit measures any match, Recall measures the fraction of labeled passages retrieved and MRR measures first-match rank.

For an evaluation-only process use `MODEL_EGRESS_ALLOWED='["evaluation"]'`. **Use `--openai` only with authorization to send all passages and queries to the configured OpenAI endpoint (including OPENAI_BASE_URL overrides) and incur embedding charges on every run.** Independently enable `--rerank` with `uv sync --extra rerank` and a cached model. Check fallback_count for missing weights or timeouts. The default proxy cannot establish production quality. See the [contract](docs/spec/12-eval.md) and [limitations](docs/research/retrieval-evaluation.md).

## Parent groups and context coverage

Run `uv run alembic upgrade head` before deploying. Migration 0005 adds nullable parent, extracted-text offset and strategy metadata. Existing passages remain independently retrievable. New uploads use page, heading and sentence boundaries with a hard limit of 800 characters per child. Upload replays keep their original version. Stop new workers before downgrading, which discards hierarchy metadata.

`/retrieve` returns children. Before generation, `/chat` checks access again and packs whole groups in first-hit order with children in source order. `CONTEXT_MAX_BYTES=32768` limits the two message bodies in UTF-8 bytes. Oversized groups are skipped. Standalone `run_rag` callers must pass `context_reader=ContextReader(session)` from `rag.retrieve.context` to enable the second check and expansion.

`SEMANTIC_CHUNKING=true` enables additional embedding calls on new uploads. By default, exceeding 128 extra sentence vectors or 16,384 characters selects structural splitting before the extra calls. The experimental cosine distance threshold is 0.35 with at least 200 characters per side. Final child embedding costs also apply.

Run `uv run --locked python scripts/evaluate_context.py` to compare both context policies using offline character vectors. See the [paired results and deployment gaps](docs/research/evidence-pipeline.md).

## Query views and exact identifiers

Run `uv run alembic upgrade head` before deployment. Migration 0006 installs a versioned SQL function. Migration 0007 builds a concurrent GIN expression index on public.chunks without re-embedding existing rows. Budget disk space and I/O for the build. After interruption, inspect alembic_version, pg_stat_progress_create_index, pg_index.indisvalid and pg_get_indexdef. Only if still at 0006, no build is active and the index is confirmed to be an artifact of that migration, have a DBA run `DROP INDEX CONCURRENTLY public.ix_chunks_identifiers_v1` outside a transaction and retry the migration. Stop dependent application code before downgrading.

Follow-ups with a selected reference batch the current and combined questions as two billable embedding inputs. Routes share 50 lexical and 50 vector rows by default. One rerank uses the combined question. ASCII identifiers like ADX-001 retain leading zeros and match case-insensitively. Explicit current IDs take priority over historical IDs. Two extra exact probes are allowed. Keep the returned order even when scores differ because target coverage may move candidates forward.

Strict answers require every target in both the packed evidence and the selected quotes. Missing evidence yields no_evidence and incomplete selections yield invalid_evidence. Presence alone cannot establish semantic correctness. Re-ingest legacy documents with truncated IDs from their original sources. The /retrieve endpoint returns diagnostic candidates only.

Run `uv run --locked python scripts/evaluate_query_views.py` offline. See the [contract](docs/spec/14-query-planning.md) and [paired results and limitations](docs/research/query-planning.md).

## Optional Chinese lexical retrieval

Run `uv run alembic upgrade head` first. Migrations 0008 and 0009 install a versioned SQL function and build a concurrent GIN expression index on existing content. No re-embedding or extra extension is required. Even with the query feature disabled, the index consumes space and adds write cost. Budget for disk, WAL and I/O. If the build stops, check the migration version, active builds, index definition and validity as for 0007. Only at 0008, after confirming an abandoned artifact, have a DBA run `DROP INDEX CONCURRENTLY public.ix_chunks_han_bigrams_v1` outside a transaction and retry.

Set `HAN_BIGRAM_ENABLED=true` and restart to add up to 32 overlapping Han pairs per lexical query. Exact identifier probes and access checks stay in place. The default is false. Restore it and restart before rolling back migrations. Test high-frequency terms and follow-ups on representative data before rollout.

With bigrams enabled, set `HAN_DEFINITION_TERMS_ENABLED=true` and restart to trial lexical prefix retrieval with stored chunk boundary checks for single-term questions such as `DECnet是什么`. Terms immediately following Chinese text can still be missed. Disable the flag and restart to revert. Compare with `uv run python scripts/evaluate_chinese.py --definition-terms --xquad-holdout /path/to/xquad.zh.json`. Legacy CSV, query-view and context benchmarks keep this experiment off.

Run `uv run --locked python scripts/evaluate_chinese.py` for paired offline measurements. Use a new `--out` path for `scripts/evaluate.py` since the CSV now records `han_bigram_enabled`. See the [contract](docs/spec/15-chinese-retrieval.md) and [measurements and tradeoffs](docs/research/chinese-retrieval.md).

## Response visibility

[Step 16](docs/spec/16-response-visibility.md) checks the owner, readiness, deletion state, text, page and source in one additional SQL statement before returning evidence. A stale hit clears the entire `/retrieve` result. A change to any packed passage, including uncited background, suppresses the whole `/chat` answer with `no_evidence`. The check cannot retract model inputs or cover changes after its snapshot. Standalone graph callers need a ContextReader with a READ COMMITTED session on the primary.

The [research tracker](docs/research/README.md) links 33 business questions to code, tests and remaining work. Update it with each research note and run `uv run --extra dev pytest tests/architecture/test_research_coverage.py`.

[Policy evidence](docs/spec/28-policy-evidence.md) is opt-in for reviewed deployments. Use /policies/lookup with an explicit scope and business date, or /policies/replay with a recorded batch and audit access. Chat does not determine applicability.

[Shipping exclusions](docs/spec/29-shipping-catalog.md) require a deployment-approved scope and a complete issued catalog. The dedicated endpoint checks every product before returning prohibited items.

[Financial evidence](docs/spec/30-financial-evidence.md) returns exact disclosure quotes and input offsets only. Calculations are disabled.

[Evidence-only registration](docs/spec/31-evidence-only.md) skips model calls and excludes the registered copy from ordinary retrieval. Migration 0018 requires updated worker grants.

[Queue health](docs/spec/32-queue-health.md) reports the two ingestion backlogs separately through a private read-only CLI.

[Charge review](docs/spec/33-charge-review.md) includes cancellations after model batch reservation. Upgrade controlled ingestion deployments to migration 0019. No automatic retry or billing decision.

[Batch correlation](docs/spec/34-batch-correlation.md) links asynchronous reservations to local model usage events. Upgrade controlled ingestion deployments to migration 0020.
