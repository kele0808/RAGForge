# 怎样把一次检索的观测用于发布和成本决策

2026-12-30 · [线上诊断](../architecture-decisions/21-incident-diagnosis.md) · [发布判断](../architecture-decisions/22-release-decisions.md) · [缓存与成本](../architecture-decisions/23-cache-and-cost.md)

## 先看检索过程能留下什么

[RAGFlow v0.20.5 的检索代码](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py#L347-L424)分别保留综合、向量和词项相似度。分析某一候选为什么胜出时，分路信息比一个最终分有用。同一内部结果还包含文档名、文本和向量，不能直接序列化进普通日志。这里讨论返回结构，并不表示上游会记录这些数据。

RAGForge 的 [RRF](../../src/rag/retrieve/fusion.py)按名次融合。更适合为获准复盘的候选分别保留词法与向量名次、融合后名次、是否因编号优先被保留、精排是否执行，以及装入后是否仍可选。只比较最终 score 会混淆模型输出和回退分数。普通线上指标只按阶段汇总，减少额外存储和敏感关联。

[OpenTelemetry Collector 的 Redaction Processor](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/redactionprocessor/README.md)对属性使用允许列表和按值遮盖。借鉴默认拒绝未知字段的设计。它发生在采集之后，不能阻止 SDK 已经生成的请求正文或其他出口先写日志。应先约束应用输出，再在采集端做补充过滤。接入前逐项核对日志正文、异常、事件属性及所用组件版本的支持范围。

## 为什么裁判给了高分仍不能发布

[RAGAS 论文](https://arxiv.org/abs/2309.15217)与[Faithfulness 实现](https://github.com/explodinggradients/ragas/blob/main/src/ragas/metrics/_faithfulness.py#L152-L215)提供了比整段打分更细的做法。该实现把回答拆成陈述，拼接检索上下文后逐项判断支持程度，再计算支持比例。当没有可判断的陈述时，必须识别无有效评分的情况。

这条路径适合检查材料是否支持回答。若系统检索到甲、乙两份合同，裁判从乙找到了数值，仍须独立确认用户问的是谁、角标指向哪份材料。严格摘录还存在一个特殊风险：原话本就来自上下文，逐句核对很容易通过，漏掉限制条件却不会自动产生一条供裁判否定的陈述。因此要从问题和人工依据独立列出必需事实，不能只从回答反推检查清单。

[Argo Rollouts 的分析结果](https://github.com/argoproj/argo-rollouts/blob/master/docs/features/analysis.md)区分成功、失败与结果不确定，分别驱动继续、终止或暂停。借鉴三种结果，暂不引入新的部署平台。持续监测能及时发现超时、费用和容量异常，但人工确认的错答有延迟。未完成复核的关键业务切片不能因技术指标正常就自动升级。

## 消除重复请求与复用答案的边界

| 项目与源码 | 能省掉什么 | 本项目必须补充的约束 |
| --- | --- | --- |
| [Go singleflight](https://github.com/golang/sync/blob/master/singleflight/singleflight.go#L72-L115) | 相同键同时在途时，等待者共享一个计算结果，避免集中失效时重复执行 | 只借鉴并发协调。Python 异步请求需要分离每个等待者的取消、身份和时限。一个进程内的合并不能代替集群配额 |
| [GPTCache 适配器](https://github.com/zilliztech/GPTCache/blob/main/gptcache/adapter/adapter.py#L145-L178) | 候选经相似度评估与阈值过滤后可复用答案，适合同义表达较多的稳定场景 | 候选筛选无法证明票规适用。该代码路径的调试语句还会传入用户问题与缓存问题，启用时需确认日志策略。当前拒绝将普通私有资料放进共享答案缓存 |

具体选择取决于重复出现的位置。短时间集中查询相同内容时优先评估同一安全范围的在途合并。隔天再次访问同一制度的主要风险是版本与授权变化。若重复输入很少，维护缓存的查询、验证和失效成本可能高于节约费用，应保留直接路径。

以上为机制调研，除标有版本的链接外，上游分支可能变化。没有接入外部追踪服务、调用裁判或重跑性能基准。

## 接入记录

[Step 23](../spec/23-filtered-retrieval.md) 采用 RAGFlow 分路诊断思路，仅记录阶段数量与状态，未保存排名明细。[Step 24](../spec/24-model-usage.md) 将用量采集放在授权后的模型调用点，覆盖有计费可能但最终未产生答案的请求。保留应用侧字段允许列表，避免导出原文。独立评审指出 SDK 超时类型和用量合计不一致问题，已加入反例与修正。模拟并发分批验证归属与计价，仍须按真实合同对账后才能据此作放量决策。

## Step 32 为什么要分别看两类队列

当服务只允许本地处理时，仅查证入库仍可能成功，普通任务却没有可用执行者。借鉴 [Prometheus 对离线处理的建议](https://prometheus.io/docs/practices/instrumentation/#offline-processing)关注积压和滞后，结合上文 OpenTelemetry 的字段允许列表，只在应用内生成固定用途的聚合。相比逐任务追踪，无法单靠报告找到具体文件，减少了身份外泄与标签基数风险。相比仅看工作进程是否存活，可以发现进程仍在工作但某类资料未被处理。

[本轮](../spec/32-queue-health.md)使用 PostgreSQL 单语句读取已提交状态，避免把同一个过期租约先算作运行中又算作过期。用列级只读授权验证更新事务提交前后两次采样。采集耗时接近语句时限或历史回执显著增加时，评估针对活跃状态的部分索引和按时间归档。暂未量化大表的采集负载。

## Step 33 取消不等于没有成本

[PostgreSQL 事务](https://www.postgresql.org/docs/16/tutorial-transactions.html)可以让文档和发布凭据共同回滚，无法撤销已经离开进程的外部请求。[Stripe 的幂等请求](https://docs.stripe.com/api/idempotent_requests)由接收端保存首次请求结果，适合对支持该契约的服务安全重试。当前检索项目的上传键只约束本地任务，不能据此推断模型供应商也提供相同保证。沿用 [OpenTelemetry 的低基数指标思路](https://opentelemetry.io/docs/specs/otel/metrics/sdk/#cardinality-limits)，把任务明细留在独立的受控查询里。

[真实取消流程](../../tests/api/test_ingestion_jobs.py)在模拟嵌入调用期间取消，旧监控显示正常，修复后触发告警且不会再调用模型。相比所有取消都报警，排除了零预留的取消。相比只按已确认的供应商用量计费，保留了响应丢失的风险，代价是可能包含已预留但未发出的请求。若供应商、企业网关或账务系统能提供可验证的逐批关联凭据，再评估自动核对。当前不能证明每批实际收费。

## Step 34 为什么在预留时分配编号

[OpenTelemetry 日志模型](https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields)将日志关联到具体操作。沿用关联思路，避免在请求参数中传播内部业务标识。[OpenAI Python SDK](https://github.com/openai/openai-python#request-ids)提供响应请求编号，但未收到响应时不保证能取得编号，且当前计量不保存供应商标识。依据 [PostgreSQL RETURNING](https://www.postgresql.org/docs/16/dml-returning.html)，同一语句能读取触发器生成的值，避免额外查询和并发时查错最后一条记录。

本项目在任一模型请求发出前持久化预留编号，日志侧保留成功、失败或超时结果。两者可以一一查找，不能证明供应商扣款。16 批上限让数组大小有界，节省独立表与额外写入。若需要按时间跨任务查找、逐批状态变化或独立保留周期，再评估单独的事件表。[回归](../../tests/api/test_ingestion_jobs.py)用模拟调用验证 65 段文档第二批超时，保留第一批成功记录，未对接真实账单。

## Step 37 同一种拒答的不同原因

沿用上文 RAGFlow 分阶段观察和 OpenTelemetry 属性白名单思路。由 [QA 层](../../src/rag/qa/diagnostics.py) 在已有权限检查后记录操作结果，[HTTP 边界](../../src/rag/api/boundary.py) 只拼接固定状态和计数。比保存所有候选更难复盘具体名次，但日志无须保存问题、资料、目标或身份。拒答诊断在必要时重新遍历可读组，不做额外检索和推理。

[并发 HTTP 对照](../../tests/api/test_department_sharing.py) 中缺目标、预算不足、模型空选三次请求均返回 no_evidence，诊断能区分三者，仅模型空选调用了一次生成。另覆盖生成期间撤权与无证据。[图回归](../../tests/qa/test_multi_turn_acl.py) 复查实际替换后的块、超时及成功路径。仍需在隔离环境核算观测开销和日志保留量。日志含字节数和请求号，应按受限运维数据管理。可将 rag.api.boundary 日志级别调至 WARNING 停止 INFO 输出，同时失去请求摘要。此处未部署独立采集服务。
