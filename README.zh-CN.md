# RAGForge

[English](README.md) · **简体中文**

[存量隔离与发布凭据盘点](docs/spec/27-publication-visibility.md)

[受控入库与权限升级](docs/spec/26-reviewed-ingestion.md) · [异步任务部署](docs/spec/25-ingestion-jobs.md)

[目录职责、导入路径迁移与质量检查](docs/spec/22-package-boundaries.md)

**用 PostgreSQL 对 Markdown、文字版 PDF 和 DOCX 做混合检索。** RAGForge 将正文和向量存进同一个数据库，分别用 PostgreSQL 全文检索和 pgvector 查找候选片段，再用倒数排名融合（RRF）合并结果。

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

首次有至少两条候选时才加载模型。建议预先缓存可信权重，或用 `RERANK_MODEL` 指向本地模型目录。冷启动计入 `RERANK_TIMEOUT_SECONDS`（默认 2 秒）。每进程最多同时运行 `RERANK_MAX_CONCURRENCY` 个任务（默认 2 个）。满载、超时或模型报错时记录告警，保留 RRF 分数并继续执行编号覆盖排序。超时只结束等待，运行中的线程会继续占位，永久卡住时可能需要重启进程。

离线测试用 `uv run --extra dev pytest tests/retrieve/test_rerank.py tests/retrieve/test_service.py`。下载并验证真实模型用 `uv run --extra dev --extra rerank pytest tests/retrieve/test_rerank.py --runslow -k real`。参见[研究记录](docs/research/)。

## 带引用的问答

已有部署需先运行 `uv run alembic upgrade head`，再发布新查询。迁移 `0003` 增加可空的 `documents.deleted_at`。启用软删标记前须下线旧版读取进程。回滚旧代码可能重新暴露已删除内容，有软删记录时迁移会阻止删列。

`ask` 和 `AnswerGenerator.generate` 现在返回 `Answer`。原有调用方从 `answer.text` 读取文本，同时检查 `answer.status` 和 `answer.citations`。默认严格模式需要支持 JSON Schema 结构化输出的模型。

```python
from rag.generate.answer import AnswerGenerator
from rag.qa import ask

# client 是 AsyncOpenAI 实例，retriever 使用当前请求的数据库会话。
answer = await ask(
    "病假是否需要证明？",
    user_id=authenticated_user_id,
    retriever=retriever,
    generator=AnswerGenerator(client),
)
for citation in answer.citations:
    print(citation.n, citation.source, citation.page, citation.quote)
```

| 状态 | 调用方可展示的内容 |
| --- | --- |
| `extracted` | 逐字原文与编号，例如“病假无需证明。[1]”。模型只选句段。 |
| `no_evidence` | 无可用资料或模型弃答。空检索不会调用生成模型。 |
| `invalid_evidence` | 任一选择无效、输出截断或模型拒绝时整答拒答。网络异常仍向上传播。 |
| `unverified` | 仅显式使用 `AnswerGenerator(client, mode="compatible")` 才允许自由回答，可能没有引用。 |

严格聊天按首次选中的顺序展示完整父段，每个父段只展示一次。子块按原顺序逐块附编号，包含模型没有单独选中的例外。没有父段元数据的旧块独立展示。引文数可能超过模型选择数。用 `answer_range` 定位服务端生成的编号，用 `chunk_range` 回读授权片段中的原文。区间按 Unicode 码点从零计数，含左端、不含右端。原文件偏移 `char_range` 暂为空。仅以纯文本展示内容，禁止把原文自带的编号或 HTML 当作链接。引用能证明原文出处，仍可能遗漏其他父段的例外或选错材料。

单轮 ask 与聊天使用相同的问题校验（非空、最多 2000 字）、超时和数据库权限复查。完整回答可能超过单条历史消息上限。追问只需传已授权的用户轮次，避免回传整段助手回答。 两路 SQL 会话不同或混合其他来源时，必须显式提供能验证所有来源的 context_reader。

[引用规格](docs/spec/08-citations.md) · [研究与验证方法](docs/research/extractive-citations.md) · [数据库集成测试](tests/generate/test_citation_acl.py)

## 多轮追问

```python
from rag.generate.answer import AnswerGenerator
from rag.graph import run_rag

answer = await run_rag(
    user_id=authenticated_user_id,
    question="那病假呢？",
    history=[{"role": "user", "content": "事假要提前多久申请？"}],
    retriever=retriever,
    generator=AnswerGenerator(client),
    rewrite_client=client,
)
```

传入已认证身份、当前请求独立的检索服务和支持结构化输出的 AsyncOpenAI 客户端。改写模型只接收用户轮次。选中的一轮用户原话还会传给向量、精排和回答模型。历史角色由调用方声明。无历史时跳过改写。模型报告指代不明时返回 `needs_clarification` 和空引用。改写响应不合法会抛出 `InvalidRewriteError`。改写及全图的默认等待时间分别为 5 秒和 30 秒，可配置 `REWRITE_TIMEOUT_SECONDS` 与 `RAG_TIMEOUT_SECONDS`。超时抛出 `TimeoutError`，不会改用原问题重试。

调用方应核实历史归属并清除已撤回的敏感信息。每次最多传 20 条 user 或 assistant 消息，每条及当前问题均最多 2000 字，历史共计最多 12000 字。图不保存会话或复用旧命中，每次成功消解指代后重新检索。图运行时隔离上游追踪回调与上下文变量，依赖需显式传入。

[多轮检索规格](docs/spec/09-graph.md) · [研究及验证方法](docs/research/conversational-retrieval.md)

## 私有 HTTP 服务

**0012 升级要求**　文档和切片启用行级安全。迁移与 API 分别注入独立的 DATABASE_URL，启动前按[运行账号说明](docs/spec/20-row-security.md)配置权限。开启部门共享时会拒绝特权账号或缺少必要授权的账号。集成测试会在隔离测试集群创建临时登录。

**部门共享默认关闭**。按 [0011 部署说明](docs/spec/19-department-sharing.md) 分离管理员和业务权限后，在获批环境设置 `DEPARTMENT_SHARING_ENABLED=true`。检索和单轮问答可读取获准的部门资料。带历史的问答仅查个人资料，客户端应展示 `X-Retrieval-Scope` 表示的检索范围。

**0010 升级要求**　迁移前停写并排空旧服务。每个组织成员使用独立且不可复用的网关标识，未登记或已停用均拒绝访问。旧资料默认对 HTTP 隔离，管理员核验含删除记录的完整清单后才能绑定。详见[目录授权与切换](docs/spec/18-principal-directory.md)。

**升级提示**　即使配置了密钥，默认也禁止外发。先审核端点（含 OPENAI_BASE_URL）、数据留存和输入范围，再在 .env 设置 `MODEL_EGRESS_ALLOWED`。例如 `MODEL_EGRESS_ALLOWED='["document_embedding","query_embedding"]'` 允许上传和检索。发送证据生成答案需添加 `answer_generation`，处理追问另需 `history_rewrite`。选中的用户原话也可能进入查询与生成。拒绝时返回 HTTP 403 `model_egress_denied`，之前获准的步骤可能已计费。撤销时设为 `[]` 并重启全部进程。详见[各用途数据范围](docs/spec/17-model-egress.md)。

准备 PostgreSQL 和 pgvector，配置 DATABASE_URL、OPENAI_API_KEY 后运行以下命令。示例仅监听本机。部署前检查迁移 0004 的唯一索引对大表的锁影响。回退删除该列会丢失上传去重记录。

```bash
uv sync --locked --extra dev
uv run --locked alembic upgrade head
uv run --locked uvicorn rag.main:app --host 127.0.0.1 --port 9000 --no-proxy-headers --no-access-log
```

**默认拒绝所有业务请求。** 仅在能够限制直接访问者时，将 `TRUSTED_GATEWAYS` 设为受控网关地址的 JSON 数组，例如 `["10.20.0.7/32"]`。远端网关需要将监听地址调整为实际私网地址，配合防火墙和加密传输。允许回环地址会信任同机其他进程。网关必须验证身份，移除外部 Forwarded、X-Forwarded-For 和身份头，再写入唯一的 `X-Authenticated-User`。使用稳定的 1–128 位用户标识，仅允许 ASCII 字母、数字和 `._:@-`。不要把用户身份放入请求体。

| 路径 | 调用方式 |
| --- | --- |
| POST /ingestion-jobs | 提交 registration_id 与 Idempotency-Key，返回 202。审核登记绑定所有者、原件版本与解析摘要。 |
| GET /ingestion-jobs/{job_id} | 所有者读取任务状态与成功发布的文档编号。 |
| DELETE /ingestion-jobs/{job_id} | 所有者取消排队或执行中的任务。 |
| POST /documents | 仅同步或混合模式可用。仅审批模式返回 403 review_required。 multipart 仅一个 file，支持 UTF-8 Markdown、文字版 PDF 和 DOCX，必须提供 Idempotency-Key。返回 201、文档 ID、状态和片段数。 |
| DELETE /documents/{id} | 所有者软删成功返回 204。不存在、已删或其他所有者均返回 404。 |
| POST /retrieve | `{"query":"病假","top_k":8}` 返回 hits。 |
| POST /chat | `{"question":"病假需要证明吗？","history":[]}` 返回有状态的引用答案。 |
| GET /health 与 GET /ready | 免认证。前者验证进程，后者检查数据库连接。两者均不验证模型配置或权限。 |

每次逻辑上传使用新的随机键，重试保留同一键、文件名和原始字节。处理中或已撤回返回 409，内容冲突返回 422。模型调用成功后数据库若未提交，重试仍可能再次计费。每个工作进程默认每位用户每分钟 60 次，HTTP 等待上限 45 秒，Markdown 上限 256 KiB，PDF 与 DOCX 上限 5 MiB。网关负责全局配额、连接和并发限制。实际容量需要压测。

网关鉴权后可访问 `/openapi.json`。错误响应含 code 和 request_id，关联 X-Request-ID。在日志配置中启用 rag.api.boundary 的 INFO 级别查看路由、状态和耗时。网关日志也应排除正文、身份头和查询参数。

[服务契约](docs/spec/10-api.md) · [上传重试设计](docs/research/private-http-api.md) · [端到端测试](tests/api/test_lifecycle.py)

## 文档解析与引用

配置 INGESTION_BUCKET 后默认只接受审核登记号。生产建议固定 INGESTION_MODE=reviewed 并撤销 API 对文档和切片的 INSERT 权限，缺桶即拒绝启动。工作进程需要独立登录。仅在已评审的过渡期设置 mixed，允许未逐份审批的同步上传。见[切换步骤](docs/spec/26-reviewed-ingestion.md)。

[离线资料核验](docs/spec/21-document-review.md) 复用上传解析器。在受控目录中执行 `python -m rag.ingest.inspection source.pdf --out review.json`，核对全文与原件后改用 `--verify review.json` 再次验证。报告含敏感正文，核验通过不授予上传权限。

本地调用 `parse_file(path)` 读取纯文本，或通过 `await pipeline.ingest_file(path, owner_id=...)` 入库。HTTP 上传只接受单个 `.md`、`.markdown`、`.pdf` 或 `.docx` 文件。二进制解析依赖 Linux 的资源限制和已安装的项目包。应用进程最多并发两个子进程，需为每个子进程预留内存。子进程不继承应用环境变量，仍应在受限容器运行并限制出网。

PDF 默认最多 100 页。引文页码从 1 开始，跳过空白页时保留原页号。扫描页缺少文字层时整份返回 `422 ocr_required`，请先在可信环境完成 OCR 并复核。Word 按顺序读取正文和简单表格，页码为空。图文混排、页眉页脚、跨页表格和多栏阅读顺序需要人工核对。检测到加密或损坏时，不会用部分结果入库。

可用 `MAX_UPLOAD_BYTES`、`MAX_BINARY_UPLOAD_BYTES`、`MAX_PDF_PAGES` 和 `PARSER_TIMEOUT_SECONDS` 配置上限。超限返回 413，解析繁忙 503，等待超时 504。详见[解析契约](docs/spec/11-parsers.md)和[研究记录](docs/research/document-parsing.md)。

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

调用真实向量模型时，需设置 `OPENAI_API_KEY` 并在 `MODEL_EGRESS_ALLOWED` 开放相应用途。[测试环境](tests/conftest.py)固定使用本机独立的 `ragforge_test` 数据库，数据库测试结束后会清空文档表和片段表。请勿存入真实数据。

</details>

[设计与路线图](docs/spec/README.md) · [检索测试](tests/retrieve/) · [MIT 许可](LICENSE)

## 检索评测

在已完成迁移、有 TEMP 权限的 PostgreSQL 开发库运行。默认只使用本地字符向量、全文检索和 RRF，无需模型密钥。

```bash
uv run --locked python scripts/evaluate.py --out reports/eval.csv
```

默认取 [XQuAD 中文子集](fixtures/NOTICE.md) 的 24 题、120 段，在会话临时表中运行，结束回滚。用 `--golden` 和 `--corpus` 指定自己的配对文件。每次追加一行，[基线](reports/baseline.csv) 供对照。Hit 表示命中任意正例，Recall 表示覆盖的标注比例，MRR 衡量首个正例的排名。对比时核对数据摘要、模型、候选预算和回退次数。

仅用于在线评测的进程可设置 `MODEL_EGRESS_ALLOWED='["evaluation"]'`。**仅当允许外发且接受费用时使用 `--openai`**。该选项会将全部评测正文和问题发送到配置的 OpenAI 服务（会读取 OPENAI_BASE_URL），每次重跑都会重新向量化。可独立添加 `--rerank`，需安装 `uv sync --extra rerank` 并事先缓存模型。模型缺失或超时会降级，查看 fallback_count。默认基线仅用于离线回归。详见[评测规范](docs/spec/12-eval.md)和[研究局限](docs/research/retrieval-evaluation.md)。

## 父子切分与上下文评测

部署前执行 `uv run alembic upgrade head`。迁移 0005 增加可空的父段号、解析文本起点和策略版本。旧数据仍可检索，缺少父段关系时只回读本块。新文档按页、标题和句界切分，长句最多 800 字。相同上传键重放保留原版本。回滚时先下线新代码，删列会丢失层次信息。

`/retrieve` 仍返回子块。`/chat` 在生成前按当前用户再次查库，按命中顺序装入完整父段，在同一父段内恢复原文顺序。默认 `CONTEXT_MAX_BYTES=32768` 限制两条消息正文的 UTF-8 字节数，超预算整组跳过。独立调用 `run_rag` 时需传入 `context_reader=ContextReader(session)`（来自 `rag.retrieve.context`）才能执行二次授权与展开。

`SEMANTIC_CHUNKING=true` 会为新文档另行调用向量模型。默认限制每份额外 128 个句向量、16384 字，超限直接走结构切分。语义切点的左右最小段长为 200 字，余弦距离阈值 0.35。这些是实验参数，实际费用还取决于最终子块的向量化。

```bash
uv run --locked python scripts/evaluate_context.py
CONTEXT_MAX_BYTES=8192 uv run --locked python scripts/evaluate_context.py
SEMANTIC_CHUNKING=true uv run --locked python scripts/evaluate_context.py
```

以上命令仅用离线字符向量。参见[配对实验和上线缺口](docs/research/evidence-pipeline.md)。

## 多轮分路和编号校验

部署前运行 `uv run alembic upgrade head`。迁移 0006 添加版本化 SQL 提取函数，0007 在 public.chunks 上并发构建 GIN 表达式索引，已有数据无需重新向量化。需预留索引空间与构建 I/O。若建索引中断，先检查 alembic_version、pg_stat_progress_create_index、pg_index.indisvalid 和 pg_get_indexdef。仅当版本仍为 0006、无构建任务且确认同名索引是本次遗留时，由数据库管理员在事务外执行 `DROP INDEX CONCURRENTLY public.ix_chunks_identifiers_v1`，再重跑迁移。回滚时先下线依赖该函数的代码。

有明确历史依赖时，检索器将当前问句及拼接问句合批向量化，按两份输入计费。各分支共享词法和向量各 50 条的默认候选预算，最终只对组合问句精排一次。当前问句中的完整编号优先，未出现时继承选中的用户历史。最多两个额外编号探测。编号格式为 ASCII 字母、连字符、数字，保留前导零，忽略字母大小写。最终次序会为目标编号保留位置，不能按 score 重新排序。

严格模式要求预算内证据和所选引文均覆盖全部编号。缺少可见证据返回 no_evidence，部分引用返回 invalid_evidence。编号出现不能证明对应关系、结论或时效正确。普通 /retrieve 仅提供候选。历史截断的编号无法自动恢复，应从原文件重建受影响文档。

运行 `uv run --locked python scripts/evaluate_query_views.py` 进行离线对照。参见 [Step 14 规范](docs/spec/14-query-planning.md) 和 [研究、实验与局限](docs/research/query-planning.md)。

## 可选中文双字召回

部署前执行 `uv run alembic upgrade head`。迁移 0008 增加版本化函数，0009 并发构建 GIN 表达式索引，覆盖存量内容，无需额外扩展或重新向量化。即使关闭查询开关，索引仍有存储和写入成本。预留磁盘、WAL 和 I/O 预算。构建中断时按 0007 的流程检查迁移版本、构建任务、索引定义和有效性。仅当仍为 0008、没有构建任务且确认是本次遗留索引时，由 DBA 在事务外执行 `DROP INDEX CONCURRENTLY public.ix_chunks_han_bigrams_v1` 后重试。

设置 `HAN_BIGRAM_ENABLED=true` 并重启，每条词法查询最多使用 32 个相邻汉字对。保留原有精确编号查询与权限检查。默认关闭，回滚迁移前先关闭并重启。上线前用企业样本验证高频词负载和多轮追问。

开启双字后，可另设 `HAN_DEFINITION_TERMS_ENABLED=true` 并重启，仅针对如 `DECnet是什么` 的单术语定义问句启用前缀候选和存储块内的原文边界复查。仅词法路受影响，默认关闭。关闭该开关并重启即可恢复原双字策略。术语紧跟中文前缀时仍可能漏召回。用 `uv run python scripts/evaluate_chinese.py --definition-terms --xquad-holdout /path/to/xquad.zh.json` 单独对照。旧 CSV、分路和上下文评测固定关闭此实验。

运行 `uv run --locked python scripts/evaluate_chinese.py` 可离线对照两种配置。`scripts/evaluate.py` 的 CSV 新增 `han_bigram_enabled`，请用新的 `--out` 文件。参见[规格](docs/spec/15-chinese-retrieval.md)和[实验及局限](docs/research/chinese-retrieval.md)。

## 返回前的权限复查

[Step 16](docs/spec/16-response-visibility.md) 在返回资料前用一条 SQL 复查当前所有者、就绪和删除状态，并核对原文、页码和来源。任一候选失效，`/retrieve` 返回空列表。生成期间任一实际装入的块失效，`/chat` 返回 `no_evidence`，包括未引用的背景。复查无法撤回已发送给模型的内容，也无法阻止最后检查之后的权限变化。独立调用需使用主库读已提交会话及 ContextReader。

[研究落地表](docs/research/README.md)关联 33 个业务问题、现有代码、测试和后续工作。新增研究时同步更新该表，运行 `uv run --extra dev pytest tests/architecture/test_research_coverage.py` 核对覆盖。

[制度查证](docs/spec/28-policy-evidence.md)仅审批部署可显式开启。办理使用 /policies/lookup，提供范围和业务日。审计使用 /policies/replay，另需批次及回放权限。普通聊天不判断制度效力。

[配送排除查证](docs/spec/29-shipping-catalog.md)要求部署方登记范围和目的地。独立接口核验整份已签发目录后返回禁运条目。

[财务查证](docs/spec/30-financial-evidence.md)只定位披露原文、金额和单位，不开放计算。

[仅查证登记](docs/spec/31-evidence-only.md)跳过模型调用，普通检索不能读取这份副本。升级至 0018 时需更新工作进程授权。

[队列监控](docs/spec/32-queue-health.md)通过私有只读命令分别统计普通入库和仅查证任务的积压。

[费用核对](docs/spec/33-charge-review.md)覆盖已预留模型批次后取消的任务。受控入库部署需迁移至 0019。系统不自动重试或判定扣费。

[逐批核对](docs/spec/34-batch-correlation.md)将异步预留与本地用量日志关联。受控入库部署需升级至 0020。
