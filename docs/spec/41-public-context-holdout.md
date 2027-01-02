# Step 41 独立公开段落的预算复验

用户决定只用公开人工标注，不接企业材料。Step 40 的 24 题已用于调试。按 [原有许可与抽样](../../fixtures/NOTICE.md) 固定 XQuAD 中文版本，预先冻结以下口径。本步只评估生成前覆盖，不做自动调参。

- [x] 离线脚本新增 --xquad-holdout，仅读取固定 SHA-256 的本地公开文件，解析前拒绝不匹配的字节。无自动下载，无线上采样。保留默认入口与历史报告。
- [x] 取原文件中段落序号模十为 5 到 9 的全部段落，每五段按源顺序合为一篇。不与开发集共享原段、问题或 QA ID。排除所有去首尾空白后重名的问题，避免相同输入的多套答案混作单一金标。按每题第一个人工答案校验逐字区间，偏移修正包含前导空白和拼接换行。失败不出部分报告。
- [x] 同一检索快照，固定默认字符代理、Top-8、32 KiB、关闭语义切分和双字扩展。预设对比 4、8、12、16、20、24、28 KiB。关键判断为 16 KiB 能否保持默认逐题零损失，若有丢失，保留默认并报告丢失。记录摘要、抽样、限制，独立评审、回归。

## 复现与限制

从 [XQuAD 上游指定修订](https://raw.githubusercontent.com/google-deepmind/xquad/7d30520c717524000f0d9d2f9c10a069acd9d285/xquad.zh.json) 获取原始字节，不重排 JSON。使用已迁移的本地测试库，默认配置执行下列命令。仅首次复验视作留出观测，后续调整不得再宣称该数据未被观察。

```sh
CONTEXT_MAX_BYTES=32768 SEMANTIC_CHUNKING=false HAN_BIGRAM_ENABLED=false CONTEXT_REPACK_TARGETS=true RERANK_CANDIDATES=50 uv run python scripts/evaluate_context.py --xquad-holdout /path/to/xquad.zh.json --budgets 4096 8192 12288 16384 20480 24576 28672
```

24 个合成文档，同文档的题共享资料。未按文章隔离，不能把每题当作独立抽样。开发集每篇只选一个正例且轮换位置，此处保留原顺序并对多道问题分别计数，不能将两个集合的均值差解释为算法收益。公开材料没有不可答标签，禁止据此宣称误答率或拒答阈值达标。
