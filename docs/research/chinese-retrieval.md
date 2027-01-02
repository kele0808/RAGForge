# 中文召回的缺口与索引代价

调研于 2026-12-30，关联 [Step 15](../spec/15-chinese-retrieval.md)。开源代码用于比较设计，未复制实现。

## 先定位失败层

PostgreSQL 16 用 simple 把“病假超过三天需要医院证明”当作一个词。问“病假需要什么证明？”时，连“病假”和“证明”都无法单独命中。在仓库的 XQuAD 中文样本上，单独运行词法检索，24 问的前 50 名均无对应标注段。混合检索的 Hit@10 却有 23/24。只看融合结果会掩盖词法通道失效，继续调 RRF 常数也无法恢复缺失候选。

## 同行怎么做，哪些条件可以迁移

- [RAGFlow v0.20.5 的 FulltextQueryer.question](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/query.py) 对中文细分、扩充同义词、限制关键词扩展，并向检索引擎传最小匹配参数。采纳有限扩展和部分匹配。这里没有其词权重与同义词库，直接复制 0.6 会把问句虚词计入覆盖要求。
- [Lucene CJKBigramFilter](https://github.com/apache/lucene/blob/main/lucene/analysis/common/src/java/org/apache/lucene/analysis/cjk/CJKBigramFilter.java) 在相邻 CJK 字符间产生重叠双字，也能处理独立单字。我们只支持两个汉字区间，单字沿用 simple，以控制常见字的候选量。双字能处理新术语，会引入跨词的偶然重合。Lucene 的位置和短语能力没有随双字一起迁入。
- [jieba 0.42.1](https://github.com/fxsjy/jieba/tree/v0.42.1) 用词频选路径，搜索模式再细切长词。行业词典能表达别名与长术语，但需跟踪词典版本、查询与入库一致性及历史重建。[zhparser](https://github.com/amutu/zhparser) 可在库内接入 SCWS，要求额外原生扩展。本机可用扩展中有 vector，缺 zhparser、pg_jieba 和 pg_search。先保留单一数据库部署边界。没有实测这些引擎的优劣。
- [Robertson 与 Zaragoza 2009](https://doi.org/10.1561/1500000019) 的 BM25 将稀有度、词频饱和和长度归一结合。[Lucene BM25Similarity](https://github.com/apache/lucene/blob/main/lucene/core/src/java/org/apache/lucene/search/similarities/BM25Similarity.java) 和 [ParadeDB pg_search](https://github.com/paradedb/paradedb/tree/dev/pg_search) 提供实现。先解决词项缺失，再验证稀有词能否改善长文偏差。全库 IDF 会让无权限语料影响可见排名，采用前需明确统计范围、租户隔离与更新代价。当前用无位置的去重双字集合衡量覆盖，不宣称实现 BM25。
- [PostgreSQL 16 全文检索](https://www.postgresql.org/docs/16/textsearch-controls.html) 中 ts_rank_cd 需要位置信息。用 array_to_tsvector 生成无位置索引，绑定双字 OR 查询。原型在排序时通过 ts_rank 重算全文双字向量，词法 P95 达 34.102 ms。最终版只用 strpos 检查最多 32 个不同双字，分数为命中对数除以查询对数，simple 全匹配另加 2 分。COST 3000 是正则提取函数给规划器的相对成本估值，不代表毫秒，也不强制用索引。

## 为什么暂不联动 HNSW

[pgvector 0.8.1](https://github.com/pgvector/pgvector/tree/v0.8.1#filtering) 提醒近似搜索对扫描所得结果做过滤。在一次隔离探针中，1,000 个三维向量为 (1, i/1000, 0)，i 从 1 到 1,000，所有者为 i mod 10。仅查所有者 0，按与 (1,0,0) 的余弦距离取十条。精确扫描得到 10 条。强制使用 HNSW、ef_search=40、迭代关闭时得到 4 条。strict_order 迭代得到 10 条。这是合成样本的一次观测，条数相同也不能证明排名等价。保持现有向量路径。未来切换需按授权选择率测精确近邻重合率、扫描上限和尾延迟。

## 配对结果和上线判断

使用 [XQuAD 中文固定样本](../../fixtures/NOTICE.md)，24 问、120 段，摘要 `d465168bd71a39ed628441950ad479903755308e282f650c09c83dc9d3199c6d`。每题只有一个标注，Hit 和 Recall 相同。使用本地字符散列代理向量，RRF 每路 50 条，关闭精排。在 PostgreSQL 16 会话临时表内建两种 GIN，执行 ANALYZE，预热每路一次，交替先后顺序。计时含客户端往返和结果转换，不含向量和融合。每路仅 24 个观测，P95 取第 23 小值。索引体积为临时表构建后的主文件大小。

| 指标 | simple | simple 加双字 |
| --- | ---: | ---: |
| 单路词法 Hit@50 | 0/24 | 23/24 |
| 混合 Hit、Recall@1 | 16/24 | 19/24 |
| 混合 Hit、Recall@5 | 21/24 | 22/24 |
| 混合 Hit、Recall@10 | 23/24 | 23/24 |
| 混合 MRR@10 | 0.761111 | 0.853175 |
| 词法中位数 / P95，ms | 1.199 / 1.584 | 2.481 / 4.207 |
| 两类词法索引合计 | 304 KiB | 976 KiB |

按 eval.jsonl 的一基行号，首位新增 2、13、18。前五新增 2、6，丢失 11。前十新增 16，丢失 11。第 11 问含“黑死病”，标注段描述“瘟疫”，缺乏对应双字。融合会让同时出现在两路的干扰段排到只有向量支持的正例之前。不能凭这一题直接把两个词写成通用同义词。

复跑 Step 13，原子块覆盖均为 22/24，父段扩展均为 23/24，扩展后平均输入从 24,649 增至 24,970 字节。Step 14 使用保留原问的多路计划，干扰历史组 Hit@8 从 21/24 升至 22/24，拆分追问组从 22/24 降至 21/24。增强模式下拆分组直接拼接为 23/24，多路计划损失两题。模拟追问不代表真实会话。仅靠单轮平均值会看漏此问题。

### 高频词与写入探针

单独构造临时表，单用户单文档，所有块均由“病假需要医院证明，员工请假申请材料须提交至部门负责人，特殊情况按实际情况审核。”重复四遍加行号组成。建索引后批量插入，ANALYZE，查“病假需要什么证明”限 50 行。1,000 行时一次写入从 68.9 ms 增至 238.9 ms，5,000 行从 216.3 ms 增至 1,268.7 ms。临时表不含持久化 WAL、向量写入或并发，不能直接推算线上吞吐量。

在另一轮用 EXPLAIN ANALYZE 检查带权限和排序的实际查询。全命中时两种规模都出现了顺序扫描，1,000 行耗时约 299 ms，5,000 行约 909 ms，后者扫描块表约占 874 ms。预热后执行计划可能变化。GIN 仅在选择性合适时有利，优化器也可能重算每行双字。LIMIT 控制返回量，无法限制扫描或匹配后的逐行评分。索引测试关闭顺序扫描和嵌套循环，仅验证带权限的生产 SQL 可使用索引。

**决策**　默认保持 simple。新增索引占原 simple 索引的 2.21 倍，关闭查询开关也会维护它。开启前按租户可见比例、词项频率和追问类型分组，对比生产向量的金标覆盖、写入吞吐、并发 P95/P99 和查询超时。先在预发布评估预计算双字列与在线回填的锁、WAL 和存储代价，以及常见词的降权策略。当前没有验证生产服务等级或企业语料泛化。

### 复现

在独立测试库完成迁移，并将 DATABASE_URL 指向该库。以下命令不需要 OpenAI 密钥。

```bash
uv run --locked python scripts/evaluate_chinese.py
for mode in false true; do
  HAN_BIGRAM_ENABLED=$mode uv run --locked python scripts/evaluate.py --out reports/step15.csv
  HAN_BIGRAM_ENABLED=$mode uv run --locked python scripts/evaluate_context.py
  HAN_BIGRAM_ENABLED=$mode uv run --locked python scripts/evaluate_query_views.py
done
```

[检索和索引测试](../../tests/retrieve/test_chinese.py)覆盖 SQL 及 Python 词项一致性、旧词更新、权限、顺序和预算。[配对评测测试](../../tests/eval/test_chinese_comparison.py)覆盖实验隔离、得失行号和异常清理。高频探针和 HNSW 探针属于独立诊断，未包含在配对脚本内。

## Step 42 扩大公开标注对照

延续上文对 RAGFlow 分词和 Lucene CJKBigramFilter 的比较，重点检查提高词法覆盖后融合名次是否同步改善。运行 `uv run python scripts/evaluate_chinese.py --xquad-holdout /path/to/xquad.zh.json`。[来源与许可](../../fixtures/NOTICE.md) 和 [分区规则](../spec/41-public-context-holdout.md) 与预算实验相同，但检索单位是原始段落。数据已经观察过，不能作为未来调参的独立验收集。564 题、120 个段落，每题只标出来源段落。保留所有段落内部换行，不按照空行回拆。报告行号按排除重复问句后的原始顺序，从一开始。

| 本地观测 | simple | 加入双字 | 新增 / 丢失 |
| --- | --- | --- | --- |
| 词法 Hit@50 | 0 / 564 | 560 / 564 | 560 / 0 |
| 混合 Hit@1 | 434 / 564 | 507 / 564 | 81 / 8 |
| 混合 Hit@5 | 536 / 564 | 554 / 564 | 19 / 1 |
| 混合 Hit@10 | 548 / 564 | 560 / 564 | 12 / 0 |
| MRR@10 | 0.8459 | 0.9327 | — |
| 词法 P95 | 1.799 ms | 4.403 ms | — |

[原始报告](../../reports/chinese-holdout.json) 使用 PostgreSQL 临时表、离线字符向量、RRF 和交替执行次序，不含精排、生成或并发负载。simple 索引 245760 字节，新增索引 679936 字节。数字仅适用于本次小表。第 238 和 245 题的技术词紧接“是什么”，双字分支只有通用问法，没有技术词。先验证中英边界和退化原因，再考虑分词调整。保留按需启用，未证明业务 P95 与真实模型效果。若退化，关闭 HAN_BIGRAM_ENABLED 后重启，索引仍有写入成本。

## Step 43 术语定义不能只召回“是什么”

复现时 PostgreSQL simple 将 DECnet是协议 合成一个词，双字只剩“是什”和“什么”。[PostgreSQL 的前缀词项](https://www.postgresql.org/docs/16/datatype-textsearch.html#DATATYPE-TSQUERY) 可匹配词首，但 DECnet2 也会命中。相比引入上文的完整中文分词词典或重建拉丁词项索引，当前只在受限语法下利用已有 tsv，再在同一 SQL 内对原文做 ASCII 边界核验。边界复查只看存储块。硬切分可能隐藏后缀，且 ts_rank_cd 会计入同块其他前缀命中。词首不匹配、连续中英文、缩写标点和复杂版本仍可能漏召回或误排。前缀可能命中大量候选，LIMIT 不保证扫描成本。不得用词法命中证明主体适用性。

运行 `uv run python scripts/evaluate_chinese.py --definition-terms --xquad-holdout /path/to/xquad.zh.json`。[同批诊断](../../reports/chinese-definition-terms.json) 只有三题触发，首位命中 507 → 509，修复第 238、245 题，没有新增首位丢失。前五和前十逐题命中不变。词法 P95 在此次交替执行中为 6.019 和 5.75 ms，不能把全体延迟差归因于三次触发，更不能与其他运行直接比较。样本已用于发现问题，不能证明泛化。只在两个开关同时开启时启用，监测术语子集精度和尾延迟，异常关闭 HAN_DEFINITION_TERMS_ENABLED 后重启，不涉及索引迁移。
