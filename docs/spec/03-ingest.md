# Step 3 · Markdown 切块入库

**Goal:** 给定一篇 `.md` 文件，切块、调用 `text-embedding-3-small`、写入 Step 2 的表。

**Prerequisites:** Step 2 完成；有效的 `OPENAI_API_KEY`。

## 为什么

这是知识面的第一条流水线。先只支持 Markdown，PDF/DOCX 放到第 11 步。切块和 embedding 分开两个模块，parser 以后可以换，embedder 不许换模型。

**切块是 RAG 效果的第一杀手**——切块粒度、边界、上下文丢没丢，直接决定 Step 4 vector QA 能不能对话。本步的规则不是「学习期够用就行」，是「上限就在这里」。三个关键：

1. **按 token 切，不按 char**：`text-embedding-3-small` 上限 8191 token；char 数与 token 数在中文/代码/混合文本里偏差 20–40%，塞满上下文窗口会硬故障。
2. **有 overlap**：0 overlap 时句子会被切断，检索命中的经常是残句。行业标配 chunk_size=300–600 token / overlap=50–150 token。
3. **保留 heading 父级链**：`## 病假` chunk 里如果没提「请假制度」，LLM 看到「病假超过三天需要证明」根本不知道属于哪个部门/制度。父级 heading 拼进 chunk 内容里让检索和生成都看到。

## 完成标准

- [ ] 一篇至少 3 个段落 + 多级 heading 的 Markdown，入库后 chunk 数 ≥ 2
- [ ] 每条 chunk 的 `embedding` 长度为 1536
- [ ] 调用的 OpenAI model 字符串精确等于 `text-embedding-3-small`
- [ ] 切块按 **token** 度量（用 tiktoken，与 embedder 一致），不按 char
- [ ] 相邻 chunk 之间有 **overlap（默认 100 token）**，且 overlap 起点对齐**句子边界**（不切断句子/词）
- [ ] 每个 chunk **content 头部拼接父级 heading 链**（如 `# 请假制度\n## 病假\n\n病假超过三天需要医院证明`）
- [ ] `split_markdown` 返回 `list[ChunkPiece]`，`ChunkPiece.token_count` 和 `heading_path` 可用于 Step 2 schema 升级后的持久化
- [ ] 切块逻辑有单测（不打 API）：多级 heading 保留父级链；overlap 起点是句子边界；超长句子按 token 硬切
- [ ] embedder 有单测：用 fake client 断言 model 名和输入条数
- [ ] pipeline 集成测试可用 fake embedder 走通 repository（可选：一次真 API 手工测）

## Files

- Create: `src/rag/ingest/__init__.py`
- Create: `src/rag/ingest/parser.py` — 只读 Markdown 文本
- Create: `src/rag/ingest/chunker.py`
- Create: `src/rag/providers/embeddings.py`
- Create: `src/rag/ingest/pipeline.py`
- Create: `tests/ingest/test_chunker.py`
- Create: `tests/providers/test_embeddings.py`
- Create: `tests/ingest/test_pipeline.py`
- Create: `fixtures/sample.md`（测试用样例文档；**必须至少有二级 heading**，例如 `# 请假制度 → ## 病假 → ## 事假`，才能验证父级链拼接）
- Modify: `pyproject.toml` 加入：

```toml
"openai>=1.40",
"llama-index-core>=0.11",
"tiktoken>=0.8",   # 按 token 切块 + 与 text-embedding-3-small 的分词一致
```

> **为什么用 tiktoken 不用 sentence-transformers 的 tokenizer**：`text-embedding-3-small` 的 tokenizer 是 `cl100k_base`（tiktoken 官方）。用 tiktoken 切块 → 送 embedder API 的 token 数完全一致。sentence-transformers（Step 7 rerank 才拉入）用 bge 自己的 BPE，与 embedder 分词不匹配，长度估算会飘。而且 tiktoken 是 Rust wheel ~2MB，无重依赖；sentence-transformers 会拉 torch ~500MB，ingest 层不该反向依赖 rerank 层的重依赖。

## Interfaces

```python
# parser.py
def read_markdown(path: str) -> str:
    """Return UTF-8 text. Raise FileNotFoundError / ValueError if not .md."""


# chunker.py
@dataclass(frozen=True)
class ChunkPiece:
    content: str  # 已包含父级 heading 链前缀（见下），可直接送去 embed
    heading_path: list[str]  # 例：["请假制度", "病假"]；根 chunk 无 heading 时为 []
    token_count: int  # 用 tiktoken 数出来的实际 token 数


def split_markdown(
    text: str,
    *,
    max_tokens: int = 400,
    overlap_tokens: int = 100,
    encoding_name: str = "cl100k_base",
) -> list[ChunkPiece]:
    """
    Split by heading tree first (H1→H2→…), preserving the parent chain in each chunk's content.
    If a section exceeds max_tokens, split on sentence boundaries by tiktoken counts.
    Between adjacent chunks, prepend the previous chunk's tail (aligned to sentence boundary,
    at most overlap_tokens tokens) as recap.
    Drop empty / whitespace-only pieces.
    Preserve original order.
    """


# embedder.py
class Embedder:
    def __init__(self, client: openai.AsyncOpenAI, model: str, dim: int): ...

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Call embeddings API. Every vector length must == dim."""


# pipeline.py
class IngestPipeline:
    def __init__(
        self, repo: Repository, embedder: Embedder, chunker=split_markdown
    ): ...

    async def ingest_markdown(
        self,
        path: str,
        *,
        owner_id: str,
    ) -> uuid.UUID:
        """read → split → embed → repo.create_document(status=ready)."""
```

> **本步 / 以后**：`ChunkPiece.heading_path` 和 `token_count` **本步只在内存里传递**；`NewChunk` / `chunks` 表还是老结构（只存 `content` / `chunk_index` / `embedding` / `page`）。等未来做 Step 2 schema 升级（加 `chunks.token_count` 列 + `chunks.extra_metadata JSONB`），只在 `IngestPipeline` 里把 `ChunkPiece.token_count`/`heading_path` 映射到 `NewChunk` 的新字段——**chunker 接口不用再动一次**。这符合 norms「升级只改一处」。

## 切块规则（写进测试）

`split_markdown` 内部可以用 LlamaIndex 的 `SentenceSplitter` / 自己 regex，但测的是这个函数的**输出**，不是内部 API。

### 规则

1. **按 heading 树切**：识别 `\n#{1,6} .+`，构造 heading 层级栈。每个 chunk 都带**父级 heading 链**（例如 H1 `请假制度` 下的 H2 `病假` 段，chunk content 是：
   ```
   # 请假制度
   ## 病假

   {正文}
   ```
   ）。`ChunkPiece.heading_path = ["请假制度", "病假"]`。第一段无 heading 的正文，`heading_path = []`，content 就是纯正文。
2. **token 度量**：用 `tiktoken.get_encoding(encoding_name)` 数 token 数，不用 `len(str)`。
3. **超长分裂**：一个 section 的 `token_count > max_tokens` 时，先按句子边界（`[。！？.!?]\s*`）切。相邻句子拼进同一 chunk，直到快到 `max_tokens` 为止，再新起 chunk。单句就超 `max_tokens`：按 token 硬切（罕见，通常是没有标点的整段代码/URL）。
4. **overlap**：相邻 chunk 之间，把**上一 chunk 尾部对齐到最近句子边界后的最多 `overlap_tokens` 个 token** 拼到下一 chunk 的正文开头（**放在 heading 链之后、正文之前**）。overlap 不切断句子/词。
5. **空输入**：`text.strip() == ""` → 返回 `[]`；pipeline 见 `[]` 抛 `ValueError("no chunks")`，不写空 document。
6. **默认值**：`max_tokens=400 / overlap_tokens=100`（overlap ≈ 25%，语义边界够，同时给 8 条 chunk 塞 prompt 时留足空间）。

### `fixtures/sample.md` 建议

必须有 ≥ 2 级 heading，让父级链效果能被测试验证：

```markdown
# 请假制度

员工请假需提前一天在系统提交。

## 病假

病假超过三天需要医院证明。

## 事假

事假一年不得超过十天。
```

预期 chunk（示意，实际按 token 边界；heading 链示例用短横线简化展示）：

- `ChunkPiece(content="# 请假制度\n\n员工请假需...", heading_path=["请假制度"], token_count=…)`
- `ChunkPiece(content="# 请假制度\n## 病假\n\n{overlap 尾巴}病假超过三天需要医院证明。", heading_path=["请假制度", "病假"], token_count=…)`
- `ChunkPiece(content="# 请假制度\n## 事假\n\n{overlap 尾巴}事假一年不得超过十天。", heading_path=["请假制度", "事假"], token_count=…)`

## Embedding 规则

```python
resp = await client.embeddings.create(
    model=settings.embedding_model,  # 必须来自 config，不要写死第二种模型
    input=batch,
)
```

- 批量：每批最多 64 条（与常见 API 限制对齐）。
- 返回顺序必须与输入 texts 顺序一致。
- 校验 `len(vec) == settings.embedding_dim`，否则 raise。
- 空字符串不要发给 API：chunker 已经丢掉空块。

**单测不要打真实 OpenAI。** 注入 fake：

```python
class FakeEmbeddings:
    async def create(self, model, input):
        assert model == "text-embedding-3-small"

        class Item:
            def __init__(self, index):
                self.embedding = [float(index)] * 1536

        class Resp:
            data = [Item(i) for i in range(len(input))]

        return Resp()
```

把 fake 接到 `Embedder(client=SimpleNamespace(embeddings=FakeEmbeddings()), ...)`。

## Pipeline 事务

`ingest_markdown` 只调用一次 `repo.create_document`。embedding 失败则不写库。不要先插 document 再逐条 update embedding。

## 测试清单

`tests/ingest/test_chunker.py`

```python
import tiktoken
from rag.ingest.chunker import split_markdown

_ENC = tiktoken.get_encoding("cl100k_base")


def _n_tokens(s: str) -> int:
    return len(_ENC.encode(s))


def test_split_markdown_keeps_order_and_drops_empty():
    text = "# A\n\nhello\n\n# B\n\nworld\n\n"
    chunks = split_markdown(text)
    assert any("hello" in c.content for c in chunks)
    assert any("world" in c.content for c in chunks)


def test_split_markdown_respects_max_tokens():
    """每个 chunk 的 token_count 都不超过 max_tokens（除非单句超长硬切的情况）。"""
    text = "这是一句话。" * 500  # 中文压力测试
    chunks = split_markdown(text, max_tokens=100, overlap_tokens=20)
    assert len(chunks) >= 2
    for c in chunks:
        assert c.token_count <= 100
        assert c.token_count == _n_tokens(c.content)


def test_split_markdown_preserves_heading_path():
    text = "# 请假制度\n\n总则。\n\n## 病假\n\n病假需医院证明。"
    chunks = split_markdown(text)
    # 找 "病假需医院证明" 所在的 chunk，heading_path 必须是父级 + 本级
    hit = next(c for c in chunks if "病假需医院证明" in c.content)
    assert hit.heading_path == ["请假制度", "病假"]
    # content 头部必须拼上父级链
    assert hit.content.startswith("# 请假制度\n## 病假")


def test_overlap_aligns_to_sentence_boundary():
    """overlap 部分只能从句子边界开始，不切断句子。"""
    text = "第一句子内容。第二句子内容。第三句子内容。" * 30
    chunks = split_markdown(text, max_tokens=50, overlap_tokens=15)
    assert len(chunks) >= 2
    # 从第二 chunk 开始，前缀 overlap 必须是完整句子，不是「...第二句子内容」这种切一半
    for c in chunks[1:]:
        first_line = c.content.split("\n", 1)[-1]  # 剥掉可能的 heading 前缀
        # overlap 部分不能以词/字中间开头——最简单的守规：以完整句子结束符前的字符起
        # 具体断言依实现，但不能切成 "容。第一句子..." 这种词中间开头
        assert not first_line.startswith("容")  # 反例守卫


def test_empty_input_returns_empty():
    assert split_markdown("") == []
    assert split_markdown("   \n\n") == []


def test_no_heading_yields_empty_heading_path():
    chunks = split_markdown("just plain text without heading.")
    assert chunks[0].heading_path == []
```

`tests/providers/test_embeddings.py`：断言 model 名、输出条数、维度。

`tests/ingest/test_pipeline.py`：fake embedder + 真实测试库，读 `fixtures/sample.md`，`get_chunks_by_document` 能拿到「医院证明」。

## 手工（可选，证明真 API）

```bash
python -c "
import asyncio
from rag.ingest.pipeline import ...
asyncio.run(pipeline.ingest_markdown('fixtures/sample.md', owner_id='u1'))
"
```

然后 `SELECT id, length(content), vector_dims(embedding) FROM chunks;` 应全是 1536。

## 常见坑

- 自己用 hash 当向量「先跑通」：第 4 步语义检索会假绿。测试可以用 fake；手工验收必须真模型。
- 把整篇 md 当成 1 个 chunk：检索粒度太粗。样例文件必须切出 ≥ 2。
- `input` 传入超长列表导致 API 4xx：必须分批。
- **用 char 而不是 token 切**：中文/代码/混合文本里 char ≠ token；chunk 塞满 prompt 时可能超 context window，是硬故障不是软下降。
- **overlap 硬截 char/token**：把句子/词切一半，检索命中的是残句，LLM 看到「...里需要医院证明」上下文缺失。overlap 必须对齐**句子边界**。
- **heading 只保留本级**：`## 病假` chunk 里丢了 `# 请假制度`，LLM 不知道属于哪个制度、有无适用范围前提。父级链必须拼进 content。
- **多级 heading 用 `#{1,6}` 简单 regex 后自己拼**很容易漏 setext 风格（`=====` 一级 / `-----` 二级）。若不接 LlamaIndex `MarkdownNodeParser`，测试里就固定用 ATX 风格（`# ## ###`），并在文档里注明「setext 风格不支持」——不要装作支持。

## RAGFlow 对照

RAGFlow 有自研 `rag/nlp/rag_tokenizer.py`（jieba + 自研词表），`rag/nlp/__init__.py` 的 `naive_merge` 系列做切块。命名叫 `chunk_token_num` 但实现里其实还是按 char 数——他们的 tokenizer 用于分词质量，不用于 chunk 长度度量。

- **采纳**：切块要有明确的"父级 heading 上下文"（RAGFlow 有 `title_tks` / `title_sm_tks` 存段落上下文）
- **不采纳**：「叫 token 实际 char」的语义漂移——我们直接用 tiktoken 数官方 token，不留误会
- **不采纳**：自研 tokenizer——`text-embedding-3-small` 的分词是官方 BPE，用 tiktoken 与 embedder API 端到端一致，比自研分词更可靠
- **栈差异注明**：RAGFlow 是 Peewee + 手写 SQL 存 chunk metadata；我们是 SQLAlchemy + JSONB (`extra_metadata`) 存 heading_path，都可用

## Commit

```bash
git commit -m "$(cat <<'EOF'
Ingest Markdown into chunk embeddings.

EOF
)"
```

## 下一步

[04-vector-qa.md](./04-vector-qa.md)：用向量把问题变成答案。这是你第一次摸到完整 RAG。
