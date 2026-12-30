# Step 12 · 可复现检索评测

[Step 11](11-parsers.md) 之后，通过实际 RetrieveService 观察最终排名。只测检索，不调用生成或模型裁判。

## 评审决定与完成标准

- [x] 取公开人工标注的中文数据 20–50 题，记录版本、授权、取样和局限。禁止模型生成金标。问题和语料独立存放，固定片段 ID，不依赖业务库中的随机 UUID。
- [x] 默认在 PostgreSQL 临时表使用隔离字符向量和 RRF，生产配置不变。显式传入 `--openai` 才允许把全部评测片段和问题发送给生产向量模型 text-embedding-3-small。可选 `--rerank` 使用已缓存的本地精排模型。两项独立开关。
- [x] 分别报告标准 Recall、Hit 和 MRR。固定 CSV 一次一行，包含代码版本、数据摘要、模型、候选预算和请求级回退次数。提交一份可复现的离线基线，其他实验不入库。
- [x] 单测覆盖多证据、边界和空返回。小型数据库测试验证隔离、稳定排序和异常退出。完整评测只在本地显式运行。更新双语 README 和研究记录，独立评审。

## 输入与失败契约

运行 `uv run python scripts/evaluate.py --golden fixtures/eval.jsonl --corpus fixtures/eval-corpus.jsonl --user-id evaluator --top-k 10 --recall-k 50 --out reports/eval.csv`。每行 JSON 对象，问题包含 question、非空 expected_chunk_ids 数组和可选 notes，语料包含 chunk_id、content。空输入、重复问题或 ID、未知目标、空白身份、预算不满足 10 ≤ top_k ≤ min(recall_k, rerank_candidates) 均失败。每次只用独立会话和临时表，同分按稳定 UUID 排序。检索异常整次失败，回滚且不追加报告。精排异常、超时或满载按 Step 7 回退并计数，每题至多一次。候选不足和主动关闭精排不计入。

## 指标与 CSV

对每个问题选最终前 k 名，k 取 1、5、10。Hit 为是否命中任意标注。Recall 为命中不同标注数除以全部标注数。RR 为首个命中的排名倒数，前十未命中记零。各项按问题宏平均，包含空结果。重复命中占用排名但只算一个正例。

```csv
timestamp,git_sha,dataset_sha256,embedding_model,rerank_model,rerank_candidates,han_bigram_enabled,recall_k,top_k,n_questions,n_passages,hit_at_1,hit_at_5,hit_at_10,recall_at_1,recall_at_5,recall_at_10,mrr_at_10,fallback_count
```

Step 15 起增加 han_bigram_enabled。原 baseline.csv 对应关闭状态，历史文件保持不变，新实验写入新的报告文件。报告不记录原文、用户或密钥。数据摘要为两个原始文件各自 SHA-256 二进制摘要按问题、语料的顺序拼接后再次计算 SHA-256。比较时固定语料和标注，控制其他变量，单独检查精排降级。旧版把 Hit 叫作 Recall，两版 CSV 不可混写。重新切块后要同步更新标注和语料，原 ID 不自动迁移。

提交信息 `Add small offline eval harness with Recall@k and MRR.`。详见[调研](../research/retrieval-evaluation.md)和[计划](../superpowers/plans/2026-12-29-retrieval-evaluation.md)。
