# 多轮查询何时需要分路

2026-12-29 · [Step 14](../spec/14-query-planning.md)

## 从 PostgreSQL 16 复现出发

- 历史 personal leave，当前 sick leave。simple 的 plainto_tsquery 会把拼接问句编译成四项 AND，单独写着 sick leave notice 的制度无法通过。中文已分隔的事假、病假也能复现。
- 完整编号 ADX-157 被拆成 adx 和 -157。正文“订单ADX-157已退款”两边紧贴中文时漏掉，正文“ADX-156 和 XYZ-157”却同时含两个词项，造成伪命中。仅调高候选数不能纠正词项含义。
- 一个比较问题可需要两份互不包含对方工单号的材料。只看任意命中会掩盖第二份缺失。引用真实也可能引用错对象。

## 读过哪些实现，采用什么

| 对照 | 机制 | 本轮决定 |
| --- | --- | --- |
| [RAGFlow v0.20.5 query.py](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/query.py) | 关键词、同义词、匹配比例与加权字段 | 采纳查询按目的拆分。宽松匹配可以改善一般文本召回，不能用于证明精确编号。另建可索引的完整编号集合 |
| [LangChain MultiQueryRetriever](https://github.com/langchain-ai/langchain/blob/a561b67a812d4c5d4fb6fc2a108e7da8d6a1c68e/libs/langchain/langchain_classic/retrievers/multi_query.py) | 可选保留原问，生成多个视角并取并集 | 始终保留当前问题。利用已审核的用户历史构造第二个视角，限制输入来源和向量费用 |
| [LlamaIndex QueryFusionRetriever](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/retrievers/fusion_retriever.py) · [RRF](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf) | 可在多个查询和检索器之间做倒数排名融合 | 保留排名融合。每类路由先内部合并，让新增的编号分支不增加全文一侧在最终融合中的票数。分摊行数会减少单路深度，应测拥挤语料下的回退 |
| [HyDE 论文](https://arxiv.org/abs/2212.10496) · [作者实现](https://github.com/texttron/hyde/blob/a2fd8734307612cb0225d71ffbf26e0d225986b8/src/hyde/hyde.py) | 生成假设文档，编码问题及假设文本并平均向量 | 适合进一步研究词汇鸿沟。现有故障需要精确的目标约束。假设文本可能带入错误编号、数值，需要额外生成和外发，本轮不接入 |
| [IBM MTRAG 与 MTRAG-UN](https://github.com/IBM/mt-rag-benchmark) · [ACL Findings 2026](https://aclanthology.org/2026.findings-acl.503/) | 单独研究多轮、信息不足与不可回答问题 | 单独检查漏召回与应拒答两类错误。合成反例只验证机制，业务检索质量仍需企业标注的多轮留出集 |

上述差异来自 PostgreSQL 索引、外发预算、引用和权限契约。没有证据表明其他框架无法实现同样的方案。

## 配对实验 · 2026-12-30

运行 `uv run --locked python scripts/evaluate_query_views.py`。使用 [Step 12 数据](../../fixtures/NOTICE.md) 的 24 道原题和 120 段资料。摘要 d465168bd71a39ed628441950ad479903755308e282f650c09c83dc9d3199c6d。PostgreSQL 16 临时表、字符向量、精确扫描，候选上限 50，关闭精排。跳过轮次选择器，强制制造两类场景。第一类将上一题原文当作错误历史，首题以前一轮末题为历史。第二类按 Unicode 长度向下取整，前半题充当历史，后半题充当当前问题。没有生成新金标。控制组仅传拼接文本，实验组分别传当前问句和历史。样本不含编号，确保控制组不会触发新增编号路由。

| 条件 | 截断 | 拼接命中 | 分路命中 | 新增 | 丢失 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 无关历史 | 1 | 9 | 14 | 5 | 0 |
| 无关历史 | 8 | 19 | 21 | 2 | 0 |
| 拆分问题 | 1 | 16 | 13 | 1 | 4 |
| 拆分问题 | 8 | 21 | 22 | 2 | 1 |

原问保留有助于抵御主题干扰，孤立的后半句也可能把弱相关结果推到首位。两组 Top 8 覆盖均有净增，拆分组的首位退化必须保留在报告中。保持完整组合问句做精排，待真实多轮留出集验证首位、误拒答、延迟和费用。两个场景复用同一批问题，不能当作 48 道独立样本，也不代表自然对话或生产向量效果。

另行复跑固定段落评测，Hit@1/5/10 仍为 16/21/23 题，MRR@10 为 0.7611。Step 13 的 32 KiB 结构切分实验仍为子块 22 题、展开 23 题。编号策略由 [SQL 对照](../../tests/retrieve/test_identifiers.py)、[选择覆盖](../../tests/generate/test_identifier_coverage.py) 和 [端到端撤权](../../tests/api/test_document_formats.py) 验证，未用这两组公开样本估计编号检索质量。
