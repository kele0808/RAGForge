# Step 23 授权范围内的向量召回与诊断

依据[过滤研究](../research/filtered-evidence.md)、[扫描预算](../architecture-decisions/12-evidence-sufficiency.md)与[故障诊断](../architecture-decisions/21-incident-diagnosis.md)。

- [x] 默认不启用。配置向量扫描总毫秒数后要求 pgvector 0.8+。全部向量分路共用一次数据库阶段时限，保留更短的数据库超时，失败向上传递。扫描设置在退出时恢复。
- [x] 在同一 SQL 快照下物化至多上限加一条可见候选。全集装得下才精确排序，否则走带相同可见性谓词的严格迭代。每路只交付一次结果，禁止扩大 Step 14 预算。零向量不参加余弦比较。离线评测保持原有路径。
- [x] 对照固定合成语料的默认、迭代及精确结果，核对计划与同距处理。分开报告返回量、近邻重合和耗时。验证越权、刚好超限、事务设置与超时。
- [x] 两个在线接口记录请求级分路、扫描策略、数量不足、精排结果、耗时和回答状态。禁止采集输入输出、身份、文件名、向量、SQL、异常详情。测试并发隔离与回滚。
- [x] 评审、回归并更新研究证据。未完成业务必要证据、外部追踪与生产容量验收前不声称具备这些能力。

## 运维与回退

先在隔离库复跑[对照实验](../research/filtered-evidence.md#step-23-实测)，再按实际并发和服务目标设置 VECTOR_SCAN_TIMEOUT_MS（1–30000）。仅扫描阶段共享此预算，外层请求时限仍有效。HNSW_MAX_SCAN_TUPLES 默认 5000，是 pgvector 迭代访问近似上限，不限制初次搜索、顺序扫描和物化探测。ef_search 取最大分路限额，限制在 40–1000。迭代内存倍率为 1，物化、排序和并发另计。

VECTOR_EXACT_LIMIT 默认 0 跳过探测，正值最多 4096。探测限制物化行数，找到足够可见行之前仍可能遍历大表。按受限账号的真实计划对照启用前后的 P95、short_routes、重合率和资源用量。退化时先关闭探测，或将超时设回 0 后重启。数据库异常或主动超时后终止请求并关闭会话，客户端取消可能使连接失效，不得继续查询。

启用 rag.api.boundary 的 INFO 日志。scan 记录策略，不能证明执行器实际使用了索引。adaptive_empty 表示探测模式无返回，不能断言实际分支。short_routes 只计算少于各自限额的向量分路，空库也会计入。rerank 的 timeout、capacity、error 分别表示超时、并发已满与其他失败。按请求号关联 outcome，区分无证据、撤权与请求异常，聊天撤权仍可能归入 no_evidence。

## 版本兼容评审

[pgvector 1.0.0](https://github.com/pgvector/pgvector/blob/v1.0.0/CHANGELOG.md#100-2026-12-08) 默认启用 HNSW 迭代。关闭本应用扫描预算沿用部署设置。验收在 PostgreSQL 16 上覆盖 pgvector 0.8.7 和 1.0.0，预置 off 与 relaxed_order，验证返回后恢复调用方值。两套配置都执行完整测试与构建。
