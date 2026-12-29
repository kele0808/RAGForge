# 多轮检索中何时继续、何时澄清

2026-12-29 · [Step 9](../spec/09-graph.md)

“那病假呢”可能继承上轮的提前申请时限。“那它呢”在两个制度并列时可能没有唯一的指代。历史中的答案即使曾经正确，相关文档也可能已被撤回。对话连贯性、可回答性和当前授权需要分别验证。

| 研究或代码 | 解决方法 | 当前采用方式与代价 |
| --- | --- | --- |
| [QReCC 论文](https://arxiv.org/abs/2010.04898) · [作者数据与评测](https://github.com/apple/ml-qrecc) | 拆分独立问题改写、段落检索和阅读理解。 | 分开断言改写文本、实际检索请求与引用结果，避免答案正确掩盖检索错误。英文开放域结论不能直接迁移到中文企业制度。 |
| [MTRAG 2025](https://doi.org/10.1162/TACL.a.19) · [MTRAG-UN 2026](https://arxiv.org/abs/2602.23184) · [IBM 代码与数据](https://github.com/IBM/mt-rag-benchmark#mtrag-un) | 在多轮上下文中区分缺信息、依赖历史、无法回答与不清楚的回复。后者含银行、电信等领域。 | 采用独立澄清状态。模型判断指代不唯一时先澄清，证据为空则走拒答。无历史按产品约定直查，不能保证识别单轮歧义。 |
| [RAGFlow v0.20.5](https://github.com/infiniflow/ragflow/blob/v0.20.5/api/db/services/dialog_service.py) · [full_question](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/prompts/prompts.py) | 多轮开启 refine_multiturn 时将 user/assistant 历史汇入模板，调用模型生成完整问题。 | 采纳按需改写。分离系统指令与不可信 JSON，并拒绝非法角色。无租户模型工厂，模型依赖由调用方注入。 |
| [LangChain history-aware retriever](https://github.com/langchain-ai/langchain/blob/master/libs/langchain/langchain_classic/chains/history_aware_retriever.py) | 无历史直接检索，有历史走模型、字符串解析与检索。 | 保留短路。用 LangGraph 分支表达暂停，结构化输出约束字段。增加一个模型请求和图依赖，换取可测的澄清与错误边界。 |

## 可验证的差异

应用控制每次重新查询的身份、软删除检查和逐字引文回读。只接收本轮检索结果作为证据。历史仍由调用方提供，无法仅凭文本判断属于哪个账户。旧资料若已进入历史，改写服务仍会读到它，调用方必须先执行历史归属和保留策略。没有证据说明其他框架无法实现相同策略。

## 验证建议

按省略、话题切换、多个指代对象、相似订单号、已撤回资料和无答案分组。固定授权和语料版本，在相同样本上比较直接检索与改写检索的 Recall@8、编号保留率、应澄清样本中的正确暂停率、可直接回答样本中的误暂停率及 P95。越权证据和未澄清的错误对象须另列。当前只核对作者仓库、源码与离线契约，没有复现实验或取得真实模型质量数据。
