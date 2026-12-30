# 企业 RAG 的 33 个架构取舍

本目录按问题查阅。每篇先说明 **RAGForge 今天能做到什么**，随后对照开源实现与论文，列出两边的收益、代价和采用条件。题号与原问题一致。

基于 [RAGForge 6d0a091](https://github.com/kele0808/RAGForge/tree/6d0a09188c0addb6722702e79143d7ca4775062d) 核对，整理于 2026-12-30。当前范围是私有网关下的所有者隔离、PostgreSQL 混合检索与严格摘录。尚不能把这套组合称作已完成的多租户知识治理系统。

## 已评审的业务口径与配套提案

**制度办理按最新已批准且适用于业务日的规定取证，审计回放当时系统已知版本，两者都看当前权限。** 普通上传只产生资料，正式制度由独立受权发布者核验后签发。这两项业务选择已确认，配套实现尚未落地。

- [制度何时生效，追溯更正后该引用哪一版](09-policy-lifecycle.md)用 7 月差旅、8 月更正、9 月办理说明为什么同一笔费用会有两个不同的合规答案。
- [制度发布怎样接入现有检索链路](10-policy-integration.md)说明发布批次、版本竞争、冲突冻结、生成前后撤权和历史回放如何衔接现有代码。
- [时效、追溯更正与知识冲突的技术依据](../research/temporal-knowledge.md)对照 RAGFlow、XTDB、PostgreSQL、Iceberg、StreamingQA 与 ConflictBank 等工作。

**共享范围已确认**　默认私有，仅受权管理员可向同租户部门授权只读，禁止转授和跨租户共享。当前实现仍为所有者隔离。

- [同租户部门共享与在途撤权](11-department-access.md)按员工调岗的时间顺序说明历史、检索、生成和引用何时必须停用。
- [部门授权如何与检索保持一致](../research/authorization-consistency.md)比较 PostgreSQL、OpenFGA、SpiceDB 与 pgvector，解释权限新鲜度与近似召回的取舍。

## 检索质量与证据完整性

- [编号都命中仍可能答错](12-evidence-sufficiency.md)用两家客户、两款产品与日本配送例外串起第 16、20、25、27 题。说明何时补查，何时先澄清，以及为什么满 K 仍要拒答。
- [过滤后找得全，能否证明答得对](../research/filtered-evidence.md)对照 pgvector、ACORN、SciFact、ALCE 和 Trust-Align，区分索引损失、证据漏项与回答错误。

## 从用户问题到完整交付

下列口径已经确认，运行时仍按 Step 13 和 Step 14 执行。章节编号与工程 Step 分开使用。

| 业务问题 | 已确认的边界与后续设计 |
| --- | --- |
| [追问、比较与排除](13-query-routing.md) | 只有范围和排除关系都明确的受控目录允许区分目标与排除项。其他场景继续严格保护编号 |
| [跨文档计算与全局覆盖](14-computation-and-coverage.md) | 严格正文保持原句，派生数字单独展示并可复算。必需输入缺失整答拒绝。完整枚举与主题概览分别定义范围 |
| [多源检索与超时](15-source-orchestration.md) | 建议先声明哪些来源不可缺，再共享截止时间与费用上限。当前未接入外部检索 |
| [论文与开源方案](../research/query-orchestration.md) | 对比 Adaptive-RAG、IRCoT、Haystack、FinQA、GraphRAG 与 gRPC 的适用范围 |

## 从入库到索引退役

**已确认未来迁移边界**　同一 PostgreSQL 内按代独立建表，受控并存并全量重算目标模型，每次请求只用一个匹配的编码器与索引组合。当前运行时仍为单模型。

- [上传重试、工作进程接管与删除](16-ingestion-recovery.md)追踪删除提交后两个旧任务相继返回的处理过程。
- [向量索引换代与回滚](17-index-generations.md)从现有非空向量列推导结构迁移、增量捕获、发布和回退次序。
- [在线重建的开源机制与容量依据](../research/index-lifecycle.md)比较 RAGFlow、pg_repack、Qdrant 和 Debezium，并估算千万块的空间与追赶时间。

## 从页面到可信引文

以下方案保留当前文字版接入边界。复杂版面识别、视觉检索与隔离审核均为设计建议。

- [跨页表格和单元格来源](18-document-evidence.md)从淡旺季补贴案例解释怎样绑定金额、表头与例外。
- [图表定位和严格引文](19-visual-retrieval.md)区分找到页面、回读原句和推断图形关系。
- [不可信内容与间接注入](20-untrusted-content.md)追踪一份可疑报价单从入库、模型外发到展示和撤回的处理过程。
- [版面、视觉和安全方案对比](../research/document-evidence.md)核对 DeepDoc、Docling、ColPali 等实现，估算视觉索引的额外成本。

## 上线后的诊断、发布与费用

以下为运营设计。当前只有部分请求日志与离线评测，尚无自动发布、私有答案缓存或请求级费用账本。

- [昨天答对，今天为什么拒答](21-incident-diagnosis.md)按证据首次丢失的位置划分排查责任，说明不记录问题全文时能定位到哪一步。
- [平均分提高后是否放量](22-release-decisions.md)用仓库已有的中文检索结果说明为何要看逐题得失，并区分继续、暂停和阻断。
- [缓存命中与成本核算](23-cache-and-cost.md)从航线、票种、政策追溯和调岗推演错误复用，估算不同优化的增量收益。
- [开源运营方案对比](../research/operating-rag.md)对照 RAGFlow、OpenTelemetry、RAGAS、Argo Rollouts、singleflight 和 GPTCache。

## 先看会改变架构的决定

| 当前建议 | 选择依据 | 何时值得升级 |
| --- | --- | --- |
| **先做受信身份、文档版本与有效期** | 精排不能纠正越权、过期或客户归属错误，共享、缓存和全局摘要都会放大它们 | 部门共享、合同问答或制度换版之前，先确定授权边界、业务日期、替代关系和撤权语义。见 [02](01-ingestion-and-access.md#q02)、[03](01-ingestion-and-access.md#q03)、[22](06-trust-and-abstention.md#q22)、[27](07-retrieval-boundaries.md#q27) |
| **保留单库，先定位候选损失** | 事务、权限、父段和索引在一个数据源维护，可减少同步故障。HNSW 与过滤并存时仍会少召回 | 当精确基准证明问题来自近似扫描，先比较事务级迭代、授权子集精确排序和分区，再决定是否拆库。见 [05](02-retrieval-and-ranking.md#q05)、[16](05-vector-and-content.md#q16)、[31](08-scale-and-orchestration.md#q31) |
| **保留严格摘录，单独处理语义风险** | 可核对原句和位置，但无法单凭逐字一致判定主体、否定、例外或冲突 | 对金额、产品枚举、跨表计算补结构化约束及证据完整性，无法裁决时澄清或拒答。见 [09](03-evidence-and-diagnosis.md#q09)、[12](03-evidence-and-diagnosis.md#q12)、[20](05-vector-and-content.md#q20)、[25](06-trust-and-abstention.md#q25) |
| **按问题范围决定是否走普通检索** | “某个条款在哪里”能靠局部相关性解决。“全部条款”“九格对比”“实时状态”分别需要遍历、计算和权威数据 | 先定义缺页、缺格和必需源超时的返回语义，再决定是否采用摘要树、图或多源编排。见 [14](04-computation-and-cost.md#q14)、[30](08-scale-and-orchestration.md#q30)、[33](08-scale-and-orchestration.md#q33) |

## 如何阅读证据

- **当前边界** 依据仓库代码、迁移和默认配置。部署时可覆盖的参数不构成服务等级承诺。文中外部项目描述针对链接所指的实现，不代表其所有部署都采用同一策略。
- **外部方案与取舍** 区分论文研究的问题、开源项目提供的机制及本项目的工程判断。链接到源码的比较以相应文件为准，未固定版本的链接可能随上游变化。没有在相同语料和硬件上对同行做性能排名。
- **何时采用、建议做法、责任与结果** 属于设计建议。责任角色指决策所需职责，实际归属由组织指定。数字示例用于推导，已有观测注明来源，未实施的改进不计作现有能力。
- **已有数据的边界** [公开中文子集](../../fixtures/NOTICE.md)只有 24 题、120 段。[上下文实验](../research/evidence-pipeline.md)、[追问实验](../research/query-planning.md)和[中文词法实验](../research/chinese-retrieval.md)使用离线字符代理向量。它们可以暴露失败机制，无法预测生产模型、全量业务文档或并发流量下的收益。

[研究记录](../research/README.md)按技术专题保留具体数据与实验条件，[工程规格](../spec/README.md)记录已交付切片。本目录按企业场景解释选择及改选条件。

## 按题号查阅

### 解析、版本与访问范围

- [01 PDF 跨页表格、Word 合并单元格和双栏排版怎样保留表头？](01-ingestion-and-access.md#q01)
- [02 查 2026 年最新报销标准，为什么高分结果全是 2024 年旧制度？](01-ingestion-and-access.md#q02)
- [03 文档只改第三段，增量更新和删除怎样避免残留旧切片？](01-ingestion-and-access.md#q03)
- [04 多租户 ACL 为什么不能检索 Top-K 后再过滤权限？](01-ingestion-and-access.md#q04)

### 召回、融合、精排与追问

- [05 BM25 和向量分数怎样融合，RRF 有什么局限？](02-retrieval-and-ranking.md#q05)
- [06 Cross-Encoder 精排让首字延迟 TTFT 增加一秒怎么办？](02-retrieval-and-ranking.md#q06)
- [07 精确错误码 ERR_50219、产品型号和缩写检索不到怎么办？](02-retrieval-and-ranking.md#q07)
- [08 多轮追问“那它超过 7 天呢”如何避免指代改写跑偏？](02-retrieval-and-ranking.md#q08)

### 生成、引用、冲突与归因

- [09 正确原文已进提示词，为什么仍会把 A 公司数字安到 B 公司？](03-evidence-and-diagnosis.md#q09)
- [10 如何核验引用角标和逐字摘录，防止模型伪造出处？](03-evidence-and-diagnosis.md#q10)
- [11 怎样在十分钟内定位切片、Embedding、精排还是生成故障？](03-evidence-and-diagnosis.md#q11)
- [12 旧公告说免运费，客服手册说满 99 免运费，依据谁？](03-evidence-and-diagnosis.md#q12)
- [13 如何用金标评测判断切分或 Embedding 换版是否更好？](03-evidence-and-diagnosis.md#q13)

### 跨文档计算与成本

- [14 如何跨三份财报比较 A、B、C 三款产品近三年的毛利率？](04-computation-and-cost.md#q14)
- [15 如何把 API 成本减半且 P95 延迟不上升？](04-computation-and-cost.md#q15)

### 向量索引、异构内容与否定

- [16 HNSW 数据增十倍，过滤后返回条数不足 Top-K 怎么办？](05-vector-and-content.md#q16)
- [17 千万切片升级 Embedding 模型和维度怎样不停服迁移？](05-vector-and-content.md#q17)
- [18 父子切分为什么让上下文 Token 暴涨或答非所问？](05-vector-and-content.md#q18)
- [19 短 FAQ 与五万字制度长文如何避免互相挤占排名？](05-vector-and-content.md#q19)
- [20 “哪些产品不支持海外配送”怎样检索否定与排除条件？](05-vector-and-content.md#q20)

### 缓存、隔离、注入与拒答

- [21 语义缓存为什么把北京到上海的退票答案给了去深圳的人？](06-trust-and-abstention.md#q21)
- [22 如何防止提示词诱导和检索探测导致跨部门泄密？](06-trust-and-abstention.md#q22)
- [23 PDF 隐藏文字触发间接提示词注入怎么办？](06-trust-and-abstention.md#q23)
- [24 LLM 裁判给编造数字打满分，如何验证忠实度？](06-trust-and-abstention.md#q24)
- [25 知识库没有答案时怎样拒答，避免近邻硬凑？](06-trust-and-abstention.md#q25)

### 检索扩展、模板、重叠与多语言

- [26 私有知识与最新事件为何会让 HyDE 检索漂移？](07-retrieval-boundaries.md#q26)
- [27 高度相似的 SLA 合同怎样避免混入其他客户的条款？](07-retrieval-boundaries.md#q27)
- [28 Chunk Overlap 增大为何让精排和答案变差？](07-retrieval-boundaries.md#q28)
- [29 中文提问、英文文档和代码混排，怎样做跨语言检索？](07-retrieval-boundaries.md#q29)

### 全局汇总、同步、多模态与编排

- [30 如何汇总三百页手册的全部安全条款或年报的全部风险？](08-scale-and-orchestration.md#q30)
- [31 业务库删除成功但向量库删除失败，怎样防止知识复活？](08-scale-and-orchestration.md#q31)
- [32 PPT 架构图、扫描件和复杂图表，OCR 与 ColPali 怎么选？](08-scale-and-orchestration.md#q32)
- [33 Wiki、Web 和业务 API 延迟相差十倍，怎样并发和降级？](08-scale-and-orchestration.md#q33)
