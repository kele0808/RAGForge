# 私有 HTTP 服务的身份与上传重试

2026-12-29 · [Step 10](../spec/10-api.md)

## 为什么

上传成功后响应丢失会触发重试，导致重复片段进入排名和重复向量费用。上传方声明的 owner_id 也无法证明身份。两者必须共享同一可信用户边界，否则不同用户可能读到他人的重放结果。

## 调研与采用

| 来源 | 机制 | 选择 |
| --- | --- | --- |
| RAGFlow v0.20.5 [认证](https://github.com/infiniflow/ragflow/blob/v0.20.5/api/utils/api_utils.py) 与 [上传](https://github.com/infiniflow/ragflow/blob/v0.20.5/api/apps/sdk/doc.py) | token_required 在处理上传前查令牌并注入租户 | 采纳服务端绑定身份。当前由私有网关认证，保留现有用户级 SQL 可见性。不在应用部署第二套令牌库。 |
| [IETF Idempotency-Key 草案](https://github.com/ietf-wg-httpapi/idempotency/blob/main/draft-ietf-httpapi-idempotency-key-header.md) | 以指纹区分重试与键误用，处理中冲突与内容冲突有不同状态 | 采用 409 和 422 区分，文件名和原始字节一起计算摘要。这里使用不含空格的普通头值，未实现草案的完整结构化字段语法。 |
| [PostgreSQL 事务级 advisory lock](https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS) | 事务完成自动释放，多进程共享 | 同键非阻塞准入，查询成功记录后才决定是否调用模型。冲突返回 409。唯一约束保护最终写入。代价是等待 embedding 时占用数据库连接，必须限制同步任务大小和超时。 |
| [Uvicorn 代理头配置](https://www.uvicorn.org/settings/#http) | 代理头可能改变 ASGI 对端地址 | 关闭代理头解析，直连白名单默认空，网关覆盖外部身份。私网 ACL 和网关的真实性仍是部署前提。 |

## 验证与局限

分别模拟并发重放、丢失响应、模型中断、文档已撤回、跨用户同键。断言成功文档数、模型调用次数、外人不可见和重放内容一致。应用只保护本库的事务结果，无法保证外部推理恰好收费一次。该组合适合已有统一网关和 PostgreSQL 的服务，尚无证据说明其他开源系统不能实现同样约束。

## 2026-12-31 · Step 18 兼容旧重试

旧摘要无法从新主体直接推导。管理员先按[完整清单](../spec/18-principal-directory.md)核验一个旧所有者，
新请求以组织主体和请求键加事务锁，再在同一主体内比较新摘要与旧所有者加原键的摘要。
旧软删键继续返回冲突。每次上传多一次映射查询，换取无需保存原始请求键的兼容性。
清单只能证明范围完整，归属真实性仍由管理员审核。多对一和拆分迁移暂不支持。
