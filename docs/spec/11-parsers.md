# Step 11 · PDF / DOCX 解析

> [Step 13B](13-evidence-pipeline.md) 已替换默认切块器，新文档按页执行父子切分。原始文件解析与准入契约继续有效。

**Goal:** 除 Markdown 外，`.pdf` 和 `.docx` 也能变成文本，然后走**同一套** chunker → embedder → repository。解析可以换，切块和 embedding 不许分叉。

**Prerequisites:** Step 3 的 `split_markdown`/`Embedder`/`IngestPipeline`；Step 10 的 `/documents`。

## 为什么放最后

脏 PDF 是 RAG 效果的天花板，但不是你理解 RAG 的第一块积木。先用 Markdown 学会检索，再在解析层加 LlamaIndex/Docling。解析差时，回到这一层改 parser，不要改 RRF。

## 完成标准

- [x] `parse_file(path) -> str` 按后缀分发 md/pdf/docx
- [x] 不支持的后缀 `ValueError`
- [x] PDF、DOCX 各有一个最小 fixture，解析结果包含已知句子
- [x] `IngestPipeline.ingest_file` 替代只 ingest markdown；md 行为与 Step 3 兼容
- [x] `POST /documents` 接受 `.md`、`.markdown`、`.pdf`、`.docx`
- [x] 解析失败：document 不要写成 `ready`；要么不插入，要么 `status=failed`（推荐整笔不插入，与 Step 3 事务一致）

## 本轮验收补充

- [x] PDF 每个非空页独立调用原有切块器，页码从 1 开始，全局 chunk_index 连续，引用能回读正确页码。DOCX 原生段落和简单表格按出现顺序输出，列用制表符分隔，行用换行分隔，不推测页码。原文件字符偏移继续为 None。
- [x] 保留 parse_file、ingest_file 和原有 Markdown 接口。HTTP 和本地路径共用格式处理、切块、embedding 与写库逻辑，上传只依据已验证的后缀分派，再检查实际文件结构。保持 Step 10 统一错误响应。
- [x] 同步上传只接受受限文档。解析进程限制内存、CPU、墙钟时间、并发和提取文本，DOCX 限制 ZIP 成员与展开体积。不得把用户文件名作为临时路径，不读取远端资源。
- [x] 加密、损坏、格式错配、解析超限、无法读取正文必须在 embedding 前终止，回滚原上传事务。失败后同键可重试。已成功重放不重复解析和计费。
- [x] 评审确定 PDF 和 DOCX 默认 5 MiB，PDF 最多 100 页。Markdown 默认 256 KiB。整包还允许 16 KiB multipart 开销。无可读文字但含图像或绘制内容的 PDF 页使整份返回 422 ocr_required。无内容的空白页跳过并保留原页号。加密返回 422 encrypted_document，格式损坏返回 422 invalid_document，预算超限 413。本轮不执行 OCR。

## 实现契约

[parser.py](../../src/rag/ingest/parser.py) 暴露同步 `parse_file(path) -> str` 供本地使用，PDF 的非空页之间以两个换行分隔。异步路径使用 `parse_upload(source, raw)` 返回含正文和可选页码的 Section 列表。[pipeline.py](../../src/rag/ingest/pipeline.py) 在成功重放检查之后解析上传。新文件全部通过校验后才调用 embedding。调用方提供的本地路径必须可信。

[formats.py](../../src/rag/ingest/formats.py) 用 pypdf 严格读取文字层。如果空文字页有可见批注外观、图片或绘制指令，拒绝整份。内容流过滤器发出恢复警告时拒绝入库。Word 仅处理文档主体中的段落和简单表格，ZIP 预检拒绝重复条目、越界路径、宏、加密和不安全 XML。拒绝并不能代替病毒检测。

| 边界 | 默认行为 |
| --- | --- |
| 文件 | Markdown 256 KiB，PDF 与 DOCX 5 MiB，按真实字节计数 |
| 结构 | PDF 100 页，DOCX 最多 1024 个 ZIP 成员和 32 MiB 展开量 |
| 文本 | 二进制文档最多 409600 字符，统一最多 512 个切块 |
| 工作进程 | Linux 每个应用进程最多并行 2 个解析子进程。每个子进程 512 MiB 地址空间、8 秒 CPU 软限、9 秒硬限、默认 10 秒等待上限 |
| 错误 | 不支持后缀 400，过大 413，内容错误 422，解析名额耗尽 503，主动超时 504。沿用 Step 10 的 code 和 request_id |

## 质量边界和验证

- [解析测试](../../tests/ingest/test_parser.py) 动态生成中英文文字、空白页、内嵌图片、批注、异常容器和表格。验证超时和调用方取消均清理子进程。
- [端到端测试](../../tests/api/test_document_formats.py) 使用真实 PostgreSQL 与模拟模型，验证同键失败重试、撤销部分结果、正确页码和原文回读。
- 文字层本身可能有错。含少量可读文字的图片页、双栏阅读顺序、跨页表格、Word 的修订和文本框无法保证完整性。复杂文档应与原文件核对。详见[研究对照](../research/document-parsing.md)。

## 交付

提交信息 `Parse PDF and DOCX through the same ingest pipeline.`。下一步 [Step 12](12-eval.md) 建立可复现的检索评测。
