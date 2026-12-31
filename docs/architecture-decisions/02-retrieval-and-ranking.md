# 召回、融合、精排与追问

[返回决策索引](README.md)

先保证候选包含必要证据，再决定哪些候选值得花推理预算。

<a id="q05"></a>

## 05 BM25 和向量分数怎样融合，RRF 有什么局限？

BM25 与余弦相似度量纲不同，余弦也可能为负，直接相加会让一侧主导。

**当前边界**　采用 PostgreSQL 全文与向量 RRF，未部署 BM25，也没有自适应融合上线数据。

[服务](../../src/rag/retrieve/service.py)先合并同类查询，再让词法与向量各投一次票，[RRF](../../src/rag/retrieve/fusion.py)默认 k=60。保留不同量纲、免去权重校准，也放弃了原始分差。[词法分数](../../src/rag/retrieve/lexical.py)来自 PostgreSQL 全文和可选双字覆盖，不应被当成 BM25 或概率。

**外部方案**　[RAGFlow](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py)有加权检索和模型重排，能利用分差，但权重依赖检索器及数据分布。[LlamaIndex](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/retrievers/fusion_retriever.py)支持相对分数与 RRF。归一化对极值、并列和短列表敏感。[Qdrant](https://github.com/qdrant/qdrant/blob/master/lib/segment/src/common/reciprocal_rank_fusion.rs)默认从零计位、常数为 2，等权时相当于本项目 k=1，更突出单路头部，也更怕该路首项错排。

**为什么这样选**　保留现有常数。两路第 20 名的票数为 2/80，高于单路第一的 1/61，改为 k=1 则 2/21 低于 1/2。[中文实验](../research/chinese-retrieval.md)前十总命中不变却丢了“黑死病”一题，提醒我们检查弱匹配干扰。该算例解释可能机制，尚不能证明调小 k 一定修复这题。

**何时采用**　若一种检索器的弱重合反复挤掉另一种的高质量首位，才值得比较较小的 k 或经过校准的分数融合。

**建议做法**　每路对同一块只计首次出现，名次从 1 起算，跨路累加 1/(k+名次)，同类查询先合票，精排统一比较候选，保留明确编号。

**责任与结果**　检索团队决定融合方式，业务方决定哪些错误代价最高。若首位收益以丢失必需条款为代价，保留原配置并先检查候选来源。

延伸阅读 · [RRF 原论文](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf)

<a id="q06"></a>

## 06 Cross-Encoder 精排让首字延迟 TTFT 增加一秒怎么办？

逐对编码有计算和排队成本，长段填充、模型冷启动也会放大尾延迟。

**当前边界**　默认 50 个候选，每进程 2 个任务、2 秒超时，尚无首字达标证明。

[服务与推理池](../../src/rag/retrieve/service.py)限制每进程在途推理，超时后底层任务仍占名额。[模型](../../src/rag/retrieve/rerank.py)延迟加载，整批调用 predict。这样能限制积压并保住检索结果，却无法终止卡死的原生推理。增加进程还会复制模型并放大设备并发。

**外部方案**　[Passage Re-ranking with BERT](https://arxiv.org/abs/1901.04085)和 [Sentence Transformers](https://github.com/huggingface/sentence-transformers/blob/main/examples/sentence_transformer/applications/retrieve_rerank/README.md)只联合编码有限候选，交互更细，代价随候选数量和长度增加。[FlagEmbedding](https://github.com/FlagOpen/FlagEmbedding)有分层、压缩重排器，能降低计算量，但换模型需要重新确定截断与质量边界。

**为什么这样选**　先区分冷启动、推理与请求排队。[聊天端点](../../src/rag/api/routes/chat.py)一次返回整答，无法从 HTTP 整答时间推导模型 TTFT。高并发多副本共享 GPU 时优先独立推理进程、全局配额和有界微批。直通必须以错过例外条款的代价来校准，不能只看 RRF 分差。

**何时采用**　精排名额用尽或等待超时时回退 RRF，后台推理真正结束才释放并发名额。

**建议做法**　固定语料比较 20 与 50 个候选，按长度组批，预热模型，对照关闭精排时的正确率，只有经校准的简单请求才考虑直通。

**责任与结果**　推理团队管设备容量，服务团队管时间预算。持续回退会隐藏设备故障，应把降级流量与正常精排的效果和延迟分开解释。

<a id="q07"></a>

## 07 精确错误码 ERR_50219、产品型号和缩写检索不到怎么办？

向量可能混淆编号，普通分词可能拆掉下划线和前导零。

**当前边界**　精确编号校验仅支持字母、连字符和数字的组合，未覆盖该下划线错误码。

[编号语法](../../src/rag/domain/identifiers.py)、[提取函数](../../alembic/versions/0006_identifier_extraction.py)、[表达式索引](../../alembic/versions/0007_identifier_index.py)和[查询规划](../../src/rag/retrieve/planning.py)共同保护 ASCII 字母、单连字符和数字。保留前导零，最多两路额外探测，最终引文仍核验全部目标。这个窄语法易审计，ERR_50219 即使被普通全文召回也没有同样保证。

**外部方案**　[Lucene KeywordAnalyzer](https://github.com/apache/lucene/blob/main/lucene/analysis/common/src/java/org/apache/lucene/analysis/core/KeywordAnalyzer.java)将整个字段视作一个词，[Elasticsearch term](https://github.com/elastic/elasticsearch/blob/main/docs/reference/query-languages/query-dsl/query-dsl-term-query.md)对精确字段查值。专用字段定位稳定，无法自动找到埋在正文中的编号。[RAGFlow 词项扩展](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/query.py)能缓解别名漏召回，也会引入歧义。

**为什么这样选**　建议先定义企业编号命名空间，再扩展两端语法。错误码与型号按原串强匹配，缩写按业务别名表弱扩展，两者不要共用一种强制规则。否则普通带数字的词会误触整答拒绝。历史数据需新表达式索引和截断边界复核。

**何时采用**　扩展语法时同步更新索引、查询、切片和引用校验。

**建议做法**　用明确边界提取原串并建精确倒排，查询保留原串，别名按产品和版本限量扩展，歧义先澄清，严格答案逐个验证证据和引文中的目标。

**责任与结果**　产品团队批准编号和别名规范，检索团队同步更新索引和校验器。启用新语法后，ERR_502190 不能充当 ERR_50219 的依据，缺码则拒绝对应结论。

<a id="q08"></a>

## 08 多轮追问“那它超过 7 天呢”如何避免指代改写跑偏？

[查询理解方案](13-query-routing.md)进一步区分多轮继承、比较对象和排除范围。

只有追问会丢产品名，自由改写又可能改变数字、否定和退款条件。

**当前边界**　已实现受限选择，带用户历史的独立问题仍可能调用模型。

[改写器](../../src/rag/generate/rewrite.py)只允许选择一个用户轮次，服务端拼接原话。[检索服务](../../src/rag/retrieve/service.py)保留当前问句与组合问句。优势是数字、型号和否定不会被自由重写，代价是选错轮仍会漂移，长历史可能引入多余限定，两个向量输入仍分别计费。

**外部方案**　[RAGFlow 的 refine_multiturn](https://github.com/infiniflow/ragflow/blob/v0.20.5/api/db/services/dialog_service.py)可生成完整问题，表达更自然，但需要控制历史助手回答的影响。[QReCC](https://arxiv.org/abs/2010.04898)把改写、检索和阅读拆开研究。[IBM MTRAG](https://github.com/IBM/mt-rag-benchmark)还覆盖依赖历史和不可答场景，适合分析误澄清，不能替代中文退款规则的业务数据。

**为什么这样选**　维持受限选择和默认 5 秒主动超时。无历史时已省掉一次模型调用，有历史时先不采用“足够长就跳过”。[配对结果](../research/query-planning.md)显示分路在干扰历史时首位由 9 增至 14，在拆分追问时从 16 降到 13。只有意图切换可可靠识别时再启用轻量路由。

**何时采用**　无历史直接查询，多对象不明确就澄清，超时或非法选择明确报错，禁止静默回退。

**建议做法**　只让模型选择一轮用户原话，保留当前问句，分别检索原问和加上 A 产品退款政策的组合问，同批向量化，助手回答不作证据。

**责任与结果**　会话服务负责历史归属。若上轮同时提到 A 与 B，先问清产品，无须为猜测的对象支付后续向量和生成费用。
