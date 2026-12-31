# Step 16 · 返回前复核实际披露的资料

[计划](../superpowers/plans/2026-12-30-response-visibility.md) · [研究取舍](../research/authorization-consistency.md) · [部门与在途撤权](../architecture-decisions/11-department-access.md)

Step 13 在生成前复查父段。生成耗时或精排等待期间仍可能发生已提交的删除或换主。参考 [RAGFlow v0.20.5](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py#L347-L365) 的检索可用性过滤，保留首次 SQL 过滤，利用同库查询在出口额外核验一次。当前仅覆盖所有者、就绪状态、软删及证据字段一致性，不承诺部门目录或网络发送与撤权原子化。

- [x] HTTP 使用主库 READ COMMITTED。非空快照用一条 SQL 按 visible_clause 与块 ID 读取标量，核对每个块所属文档、内容、来源与页码。空集零查询。数据库故障沿用 Step 10，不能返回旧数据。
- [x] /retrieve 精排结束后核查最终候选。任一失效则整批返回空 hits，避免暴露部分排名。正常路径保序保分，不追加召回和模型调用。
- [x] /chat 只装入一次，模型返回后复核实际装入的全部块，包括未引用背景。任一失效整答 no_evidence，无旧原文和引文。超预算跳过的组不参与。严格与兼容模式均适用，澄清、无材料和非法选择保留原语义。无数据库的独立调用方需自行保障可见性。
- [x] 两个独立数据库事务复现撤权。覆盖查询数、元数据漂移、正常路径和错误脱敏。复查无法追回已送达模型的资料，也无法消除最终语句快照之后的发送窗口。
- [x] 将全部研究主题和 33 题关联到已交付证据或下一步与重评条件。默认 pytest 检查研究跟踪表覆盖、链接、状态与已实现条目的代码和测试依据。
