# 文档解析和可追溯引用

2026-12-29 · [Step 11](../spec/11-parsers.md) · [后续研究与设计](document-evidence.md)

## 为什么要保留结构

把两页 PDF 直接拼接后切块，可能让第二页的例外条款被标成第一页。DOCX 如果先导出段落、最后导出表格，会把表格和相邻说明分开。严格摘录只能核验存下来的文本，不能修复解析阶段丢失的条件。压缩后很小的文件也可能占用大量解析内存。

## 研究与源码对照

| 工作 | 方法 | 采用和取舍 |
| --- | --- | --- |
| [OmniDocBench](https://arxiv.org/abs/2412.07626) · [开源评测](https://github.com/opendatalab/OmniDocBench) | 将正文、表格、版面与阅读顺序分开评估。 | 将句子回读、页码、表格行列与段落先后分别断言。简单样例不能代表复杂版式的准确率。 |
| [Docling 技术报告](https://arxiv.org/abs/2408.09869) · [代码](https://github.com/docling-project/docling) | 版面、表格结构和 OCR 组合生成结构化文档。 | 采用先分段再切块的接口。对双栏、跨页表格和图文混排，需先评测额外模型的吞吐、许可和冷启动成本。 |
| RAGFlow v0.20.5 [PDF](https://github.com/infiniflow/ragflow/blob/v0.20.5/deepdoc/parser/pdf_parser.py) 和 [DOCX](https://github.com/infiniflow/ragflow/blob/v0.20.5/deepdoc/parser/docx_parser.py) | DeepDoc 集成 OCR、布局和表格识别，该版 Word 解析器分别遍历正文与表格。 | 沿用 PDF 页级来源信息，Word 则按正文子元素顺序输出。简单表格保留行列分隔，避免编造不存在的页码。 |
| [pypdf 文本提取说明](https://github.com/py-pdf/pypdf/blob/main/docs/user/extract-text.md) | 提取可读文字层，页面内容流展开时可能大量占用内存。 | 按页提取、限制资源与输出，不能仅依赖 HTTP 上传字节上限或协程超时。 |

## 能验证的差异和限制

以已授权的原文件为起点，在同一入库路径上保留幂等、权限与撤回检查。验收应覆盖同一句在不同页出现、页边界、简繁文字、带表头的行、正文穿插表格、解析中断和同键重试。关注错误页码率、整份拒绝率、表格单元格是否位于正确行列、阅读顺序倒置数、P95 和峰值内存。生产样本按文档类型分组，独立统计正确与失败，避免只在成功解析的文件上打分。

这里解决了轻量同步服务中来源绑定与整份失败的一致性。没有证据表明其他框架无法提供类似组合。当前对照来自作者说明与开源代码，未复现论文分数。页面定位不能等同于 PDF 框坐标，DOCX 的分页还依赖字体与渲染器。
