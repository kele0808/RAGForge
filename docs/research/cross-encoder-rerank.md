# 有限候选上的跨编码器精排

调研日期 2026-12-28 · [Step 7](../spec/07-rerank.md)

## 为什么需要第二阶段

RRF 只看到名次。两个都含“医院证明”的片段可能分别规定“须提供”和“无需提供”。联合编码问题与片段能利用上下文，但每个候选都要推理一次，也无法找回召回阶段遗漏的证据。长文截断、专业术语和跨语言迁移仍可能导致误排。

## 论文和开源实现如何处理

| 工作 | 机制 | 本项目的选择 |
| --- | --- | --- |
| [Passage Re-ranking with BERT](https://arxiv.org/abs/1901.04085) · [Sentence Transformers](https://www.sbert.net/examples/sentence_transformer/applications/retrieve_rerank/README.html) | 对每个问题和段落联合打分，限制昂贵推理的范围 | [BGE 模型卡](https://huggingface.co/BAAI/bge-reranker-base)对应的中英单分数模型，参见 [FlagEmbedding 的模型清单](https://github.com/FlagOpen/FlagEmbedding#model-list)。每路默认召回 50，融合去重后最多给模型 50 对，取前 8。相同分数保持融合顺序。 |
| [Qwen3 Embedding 技术报告](https://arxiv.org/abs/2506.05176) · [作者实现](https://github.com/QwenLM/Qwen3-Embedding#usage) | 指令描述相关性任务，根据 yes/no 的相对概率排序。0.6B 版本支持 32K 上下文。 | 可研究多语言长条款。须单独实现提示模板和评分适配器，不能直接替换模型名。先测显存、延迟及截断收益。 |
| RAGFlow v0.20.5 [后端](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/llm/rerank_model.py) · [检索](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py) | 多个后端实现 similarity。rerank_by_model 合并词项、排序特征与模型分数。 | 采纳可替换后端。当前仅传正文，省去供应商工厂与权重校准。代价是精排可能压低精确编号命中。 |

## 企业部署与验证

单 PostgreSQL 环境可在同一数据源里先按所有者和 ready 状态过滤，再在本地精排，无需另建搜索索引或向外部排序 API 发送正文。向量查询仍可能向外部 embedding 服务发送问题。这个部署组合解决了索引同步和排序数据外发约束，现有证据无法证明其他系统无法做到。

固定授权用户、语料快照、模型版本与候选，按编号、中文否定、长尾证据、多语言分组。先检查未授权候选数为零，再对比纯 RRF、本地 BGE 和故障回退的 Recall@8、MRR@8、P95、峰值内存与回退率。单列 Recall@50 以定位漏召回。相同候选下回退的 ID 和分数应与纯 RRF 一致。只在已标注业务集上确认收益且满足部署预算后推广。

[服务测试](../../tests/retrieve/test_service.py)验证顺序和故障语义。假模型只做子串判断，不能证明语义质量。论文原站访问受限，Qwen 接入细节依据作者仓库，RAGFlow 对照依据上述版本源码。尚无本项目真实模型评测数据。

## Step 35 重复条款的推理成本

[Sentence Transformers 的 CrossEncoder](https://www.sbert.net/docs/package_reference/cross_encoder/cross_encoder.html#sentence_transformers.cross_encoder.CrossEncoder.predict) 逐对预测。我们的输入只包含问题、原文。同一批里的重复对可以共享分数。相比 [MMR](https://doi.org/10.1145/290941.291025) 通过相关性与新颖性选取不同材料，这里只减少计算，保留不同页码、权限和相邻例外。若加入标题或改用列表联合评分，此假设失效，应关闭复用。

[固定打分对照](../../tests/retrieve/test_rerank.py) 中 50 个来源、5 种正文，模型输入对从 50 降到 5，排名与全部来源相同。[服务回归](../../tests/retrieve/test_service.py) 覆盖多编号和无效分数。这里只量化输入对。真实批次的填充、浮点误差和吞吐仍需在目标硬件验证。按请求比较 fused_hits 和 distinct_passages 估计机会，另看精排耗时、超时、排名变化。无精排时也统计候选，计数差不能当成实际节省量。退化时设 RERANK_REUSE_EXACT_SCORES=false 后重启。
