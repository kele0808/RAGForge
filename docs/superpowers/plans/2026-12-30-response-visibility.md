# Step 16 实施计划

[规格](../../spec/16-response-visibility.md) · 开发分支 feat/cross-encoder-rerank

1. 在 tests/api/test_response_visibility.py 中让独立事务在检索后、模型响应前提交变更，先观察旧结果泄露。tests/retrieve/test_context.py 验证批量检查、空集与字段变化。
2. 在 src/rag/retrieve/context.py 复用可见谓词。api/deps.py 明确隔离级别，api/retrieve.py 核验候选。graph/rag_graph.py 保留实际装入快照，generate/answer.py 复用同一生成流程。生成层不访问数据库。
3. 先写 tests/architecture/test_research_coverage.py 让缺少跟踪记录时失败，再将研究落实表和优先级写入 docs/research/README.md。关联规格、决策、代码与测试，区分部分实现和待落实项。
4. 运行针对性测试、默认全量 pytest 与差异检查，独立评审，记录结果后提交。禁止向模型发送测试材料。

## 执行记录

- 红灯阶段运行 pytest -q tests/api/test_response_visibility.py tests/retrieve/test_context.py tests/architecture/test_research_coverage.py，6 失败、3 通过。旧接口泄露过期命中、换主后仍答复，研究索引缺少跟踪字段。
- 绿灯阶段复用同一批装入材料并批量核对。针对 API、检索与图的首轮回归 58 通过，研究表单测独立通过。兼容模式另核验超预算组不会被复查。
- 独立评审未发现阻断项。按建议将检索模拟替换为真实 PostgreSQL 混合检索，在同一请求已读取后通过独立会话删除文档。强化后 API 回归 4 通过。
- 最终 Python 3.13、PostgreSQL 16.10 与 pgvector 环境，python -m pytest -q 得到 346 通过，1 个真实模型慢测未启用。改动 Python 文件通过 Ruff 检查与格式校验。未调用付费模型。
