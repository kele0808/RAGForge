# 版面结构、视觉检索和不可信内容的取舍

2026-12-30 · [表格与原文](../architecture-decisions/18-document-evidence.md) · [图表定位](../architecture-decisions/19-visual-retrieval.md) · [内容审核](../architecture-decisions/20-untrusted-content.md)

## 一、解析器输出的结构能相信到哪一步

**RAGFlow DeepDoc**　v0.20.5 的 [PDF 解析器](https://github.com/infiniflow/ragflow/blob/v0.20.5/deepdoc/parser/pdf_parser.py#L677-L738)聚合表格区域，并根据标题阻断、相邻页与纵向距离等条件合并候选。这样能减少单页分割造成的断表，适合提出续表建议。观察到的合并分支没有证明两页单位、客户或生效范围相同。对正式金额再验证表号和完整列路径。源码还会处理“来源”一类文本，项目应另保留这些说明以便核验出处。

**Docling**　[技术报告](https://arxiv.org/abs/2408.09869)描述文档转换流程。[核心表格模型](https://github.com/docling-project/docling-core/blob/main/docling_core/types/doc/items/table/table_data.py#L21-L47)用半开区间描述行列，区分列标题、行标题与行组。[来源对象](https://github.com/docling-project/docling-core/blob/main/docling_core/types/doc/common/reference.py#L324-L334)提供页、区域框和字符区间。值得借鉴的是将逻辑位置与物理位置分开。单元格框可以为空，不能仅凭有表格对象就承诺精确高亮。核心类型定义能表示复杂结构，识别正确性仍取决于具体转换路径。

**原生库**　[pypdf 的说明](https://github.com/py-pdf/pypdf/blob/main/docs/user/extract-text.md)讨论 PDF 语义层缺失和 OCR 文本误差。保留原生文字有利于避免把清晰字符重新识别错。[python-docx 的行展开](https://github.com/python-openxml/python-docx/blob/master/src/docx/table.py#L410-L438)会沿纵向合并寻找上方单元格，也会按横向跨度重复返回单元格。该接口便于矩阵访问，直接按行计数可能重复汇总。建议保留简单材料的原生通道，复杂合同才增加格级来源映射。

## 二、为什么视觉命中需要额外校验

[ColPali 论文](https://arxiv.org/abs/2407.01449)与[作者的多向量评分](https://github.com/illuin-tech/colpali/blob/main/colpali_engine/utils/processing_utils.py#L134-L184)将文档页视为图像，对查询的每个向量寻找高匹配区域再聚合。这样可以找回文字提取遗漏的空间信息，同时允许不同查询词在页面不同区域获得高分。假设“日本”“禁运”分别出现在两种产品的两行，整页可能高度匹配，但无法证明日本属于所问产品的禁运地区。需要回读同一行与适用条件。

**资源推算**　假设某视觉方案每页 1,024 个向量、每向量 128 维、每维 2 字节，单页原始载荷为 262,144 字节。若文字方案平均每页 4 个 1,536 维 float32 向量，原始载荷为 24,576 字节。前者约为后者的 10.67 倍。十万页全走视觉约 24.41 GiB，仅给十分之一页面额外建视觉向量约增加 2.44 GiB。这里给出的是假设值，未计索引、压缩、图片、冗余和模型显存。实际向量数取决于分辨率、页型与模型，不能把倍率当作 ColPali 的固定部署成本。

**采用条件**　先判断原件缺失、识别错字、版面错序、检索漏页和读图错误分别造成多少损失。前两者应优先找更可靠的原始资料或改善识别。若文本已经找到正确页，继续增加视觉召回不能解决图例读错。只有视觉能新增获准且可核验的证据，才把它与额外的模型维护、存储、重建和撤回成本放在一起比较。

## 三、为什么模型前后都要设限制

[OWASP 指南](https://github.com/OWASP/CheatSheetSeries/blob/master/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.md)分别讨论间接注入、远程内容、输出校验和最小权限。[LLM Guard 的分类器](https://github.com/protectai/llm-guard/blob/main/llm_guard/input_scanners/prompt_injection.py#L78-L195)提供不同输入处理方式与阈值判定。分类器可以帮助人工排序，但截断可能漏掉中间段，正常培训文件也可能包含典型指令。不能把外部默认阈值当作中文制度的签发标准。

RAGForge 已把模型的严格输出限制为选择原文。其收益是可以回读模型究竟选中了哪句话。遗漏的风险包括材料自身被污染、原文中夹有伪角标、未获准的敏感内容在生成之前已进入外部嵌入服务。优先限制资料准入、出域和可执行操作，再考虑分类器。后续若加筛查模型，需按文种、语言和长度评估误隔离与漏判，记录策略版本，确保筛查服务本身有处理权限。

以上依据公开文档和所列代码路径。未固定版本的分支链接可能变化，集成之前应复核依赖版本、模型权重许可和数据处理条款。本轮没有运行视觉模型或复现论文性能数字。

## 2026-12-31 · 上传前后的外发边界

[Step 17](../spec/17-model-egress.md) 把语义切分和最终片段向量化都归入文档嵌入。
在上传完成后才审核会错过第一批外发。即便禁用文档嵌入，开放答案生成仍可发送已入库证据。
因此需要逐页审查的来源应暂停接入，直至具备隔离解析、审核记录和放行机制。
[部署级检查](authorization-consistency.md) 无法识别隐藏文字或消除间接注入。

## 2026-12-31 · 先让审核人看到实际提取结果

[Step 21](../spec/21-document-review.md) 面向审核人。原件相同也可能因解析版本不同而产生不同的模型输入。
只保存原件指纹无法发现提取顺序或单位丢失，只比较文本又不能识别同文本不同版面的文件。
因此摘要共同绑定文件名、原始字节指纹和有序的页码与文本。重新核验会比较整份报告，
防止只替换展示内容、保留旧摘要的错误通过。

参考上文 Docling 的来源对象，保留解析器实际提供的页码，避免为 DOCX 推测物理页。
RAGFlow DeepDoc 的版面模型可提供更细定位，但引入第二套提取结果需要解决与在用解析器的一致性。
本期复用生产路径，人工比对原件，代价是需要安全的审核环境和逐页人力。
本地试验覆盖 PDF 第二页中文、DOCX 表格顺序、扫描页失败和不可见方向控制符。
未测自动识别隐藏文字的准确率。人工核验材料与在线执行审批仍需分别验收。

## 受控入库如何防止绕开审核

[Step 26](../spec/26-reviewed-ingestion.md) 把审核要求放到网关后、正文读取前，再限制同步管线和 API 账号。借鉴 [PostgreSQL 权限检查函数](https://www.postgresql.org/docs/16/functions-info.html#FUNCTIONS-INFO-ACCESS-TABLE)，使用 has_any_column_privilege 核对任意列的写权。只撤销表级 INSERT 可能留下单列授权。相比只给上传页面增加审核按钮，这个边界覆盖旧客户端与直接管线调用。代价是部署需分离写入身份，混合模式仍需网关管控。解析器和审核人仍可能漏掉隐藏内容，审核凭据不证明业务结论正确。

## Step 31 用途隔离要早于分段

RAGFlow 的[检索可用性过滤](https://github.com/infiniflow/ragflow/blob/v0.20.5/rag/nlp/search.py#L58-L75)能缩小候选，但无法追回入库时已提交的模型请求。只跳过最终向量化也会遗漏语义边界的模型调用。采用 [PostgreSQL 限制性行策略](https://www.postgresql.org/docs/16/ddl-rowsecurity.html)与审批用途同时校验，入库时不给切分器模型客户端。按 [pgvector 的索引规则](https://github.com/pgvector/pgvector/blob/v0.8.0/README.md#why-are-there-less-results-for-a-query-after-adding-an-hnsw-index)，NULL 向量不进入 HNSW。这样保留原文、位置和历史授权关系，代价是放弃普通搜索并承担同库原文及表达式索引的保护责任。

[集成用例](../../tests/api/policies/test_evidence_only.py)对同一份文件验证签发后能回放，普通聊天无材料，删除后拒绝查证。测试使用真实数据库、模拟对象存储与模型，没有验证企业网络边界。若部署要求工作进程物理上无法联网，应分离对象存储及工作负载身份，再验收出站网络策略。
