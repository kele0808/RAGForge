# Step 24 模型调用计量

依据[出域规则](17-model-egress.md)和[费用核算](../architecture-decisions/23-cache-and-cost.md)。借鉴 [OpenTelemetry GenAI 指标](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-metrics/)的调用时长与输入输出分计。保留本地允许列表，不采集消息内容，不接入外部采集服务。

- [x] 每个通过用途许可的实际 SDK 调用独立记录。API 传入服务端生成的请求号，不继承外部追踪上下文。无调用的分支无费用事件。独立调用和评测没有 HTTP 请求号。
- [x] 在解析业务结果前读取供应商用量。错误、取消、缺失或不合法用量不得算成零费用。记录不含载荷、账户、供应商标识或异常详情。SDK 返回成功与业务成功分开。
- [x] 按请求模型精确查配置。每百万 Token 的美元单价用十进制，区分输入、缓存输入、输出。未定价、缺少必要明细或不支持的响应只报未知。每笔估算关联价格版本。没有自动重试、外部账单对账或持久配额承诺。
- [x] 测试模拟调用、跨阶段关联、拒绝外发、并发与超时，评审并全量回归。

## 配置和排障

部署管理员按供应商合同校准 MODEL_PRICES。下面是测试数字，不能用作供应商报价。
每个键是请求所用的精确模型名称。版本仅用非敏感的价格表编号，可用字母、数字、点、下划线和连字符。单价至多六位小数。

```json
{
  "example-chat": {"version":"fixture-chat-v1","input_usd":"2","cached_usd":"1","output_usd":"5"},
  "example-embedding": {"version":"fixture-embed-v1","input_usd":"2"}
}
```

启用 rag.providers.usage 的 INFO 级别，按 request_id 关联 rag.api.boundary。多批嵌入会有多条事件。result=returned 仅表示 SDK 返回，后续仍可能因为响应校验失败而拒答。超时、取消或错误时保留未知金额。取消可能来自外层超时。输入 Token 数包含缓存部分。估算为普通输入、缓存输入与输出各自乘单价后求和除以百万，嵌入仅按输入计。用量合计冲突、非文本计费、缺少必要的缓存明细或单价时不估价。

将 MODEL_PRICES 恢复为空并重启即可关闭估价，记录用量仍可用。关闭对应日志级别可停用输出。没有逐用户归账、税费、阶梯定价、折扣、服务等级或供应商重试对账。统计时单列未知笔数，日志丢失或进程崩溃可能漏记，不能用作财务账本。

[Step 34](34-batch-correlation.md) 为异步入库的每次批次预留生成本地 request_id，仅与工作进程日志关联。同步 API 继续按 HTTP 请求号关联。
