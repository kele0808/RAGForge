# Step 39 离线比较完整证据与拒答

[发布判断](../architecture-decisions/22-release-decisions.md) 要求同题报告得失。[Step 12](12-eval.md) 的非空检索标注无法表达不可回答，也无法表达“同时引规则和例外，或者引另一份完整说明”。[Step 38](38-full-parent-citations.md) 保证同父段展示，跨段遗漏仍需量化。

## 计划与验收

- [x] 独立离线 CLI，输入分别为人工金标、基线回放和候选回放。每行 JSON，无问题正文。以唯一 case_id 配对，每条绑定相同 scope（授权语料、主体范围及业务时间快照的本地代号）。标签 alternatives 为允许的完整证据集合列表，空列表明确表示应拒答。证据代号由评测方预先映射到不可变原文范围，不以切片排名作代号。
- [x] 只接受严格结果。expanded 为已授权扩展后的证据代号，packed 为装入，cited 为实际展示，逐级子集。状态 extracted 必须有引文，no_evidence 和 invalid_evidence 不得有引文，后者单列失败且不得获得正确拒答信用。多套证据任选完整一套，不能跨套凑数。可答题统计各阶段完整数和误拒，禁答题统计错误回答与正确拒答。给出两版净得失和双向变化。无分母时比例为空。
- [x] 重复键、重复题、缺题、错范围与非法输入整体失败，不回显输入或部分结果。只输出聚合与文件摘要，不访问数据库、不调用模型、不改旧 CSV。构造用例只验证算法，禁止当作人工业务金标。对照研究、独立评审并验证。

## 复现输入

运行 `uv run python scripts/compare_evidence.py gold.jsonl baseline.jsonl candidate.jsonl`。按顺序示意三个文件的首行，以下是格式示意，不作为金标提交。

```jsonl
{"case_id":"q1","scope":"s1","alternatives":[["rule","exception"],["notice"]]}
{"case_id":"q1","scope":"s1","expanded":["rule","exception"],"packed":["rule","exception"],"cited":["rule"],"status":"extracted"}
{"case_id":"q1","scope":"s1","expanded":["rule","exception"],"packed":["rule","exception"],"cited":["rule","exception"],"status":"extracted"}
```

示例应得 gained=1，lost=0。只有同一项人工证据对应的原文区间完整出现才记入相应数组。所有代号限 1–128 位 ASCII 字母、数字、点、下划线或连字符。禁用原始身份、标题、问题和正文。工具不会核验上游映射，也不会将日志反推为原文。应在获授权的隔离环境制作回放，保留映射审计，禁止直接提交真实样本。

false_refusal_rate 的分母是全部可答题，false_answer_rate 的分母是全部不可答题，invalid_evidence 只计 invalid，既不计误拒也不计正确拒答。partial_answers 包含回答完全不相关的可答题。正确性配对仅指完整展示至少一套标签或在不可答题明确拒答。多引、矛盾、错单位和语义适用性仍需业务审核。无分母返回 null。报告含三份文件的 SHA-256，需与运行代码版本及配置一起归档。格式错误退出 2，不生成部分报告。
