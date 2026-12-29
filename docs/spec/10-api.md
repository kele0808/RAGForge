# Step 10 · 私有网关后的 FastAPI

[研究依据](../research/private-http-api.md) · 复用前九步的入库、检索和引用服务。HTTP 层不实现召回、排序或生成算法。

## 评审决策与信任边界

- [x] 业务入口仅接受显式 TRUSTED_GATEWAYS 列表中的直连 IP/CIDR。空列表默认拒绝，未知来源 403。网关验证凭据并覆盖 X-Authenticated-User，应用只读单一非空身份头（稳定 ID，1–128 位 ASCII 字母、数字或 `._:@-`），缺失或重复 401。禁止表单或 JSON 自报身份。禁止使用转发链决定身份。
- [x] 部署使用 Uvicorn --no-proxy-headers --no-access-log，应用拒绝 Forwarded 和 X-Forwarded-For。网关剥离外部身份及转发头，在独立私网经 TLS 或同机回环访问。业务路径默认不对公网开放。调用方和网关负责核实传入历史的归属。探针免认证免限流。
- [x] 每次上传强制 Idempotency-Key（1–128 个可见 ASCII 字符，不含空格）。按用户和键隔离，文件名和原始字节共同决定指纹。相同输入重放原 201，异内容 422，同键正在执行 409，已软删 409。键与文档同寿命，删除后禁止通过旧键复活。失败回滚释放键。保证持久化唯一，外部模型调用与数据库无法原子提交，失败重试仍可能再次付费。

## 路由与契约

| 接口 | 请求 | 成功 |
| --- | --- | --- |
| POST /documents | multipart/form-data，仅一个 file，安全文件名、UTF-8 Markdown、非空，默认最大 256 KiB，最多 512 个片段 | 201，document_id、status、chunk_count。同步成功 ready，响应模型预留 pending 和 failed |
| DELETE /documents/{id} | UUID，按 owner 和未删条件原子更新 deleted_at | 204 无正文。外人、已删、不存在均 404 |
| POST /retrieve | query 1–2000 字，top_k 严格整数 1–20，默认 8 | 200，hits 列表，不生成答案 |
| POST /chat | question 与 history 复用 Step 9 输入限制 | 200，Answer 含 text、citations、status，保留 needs_clarification |
| GET /health | 无外部调用 | 200，status 为 ok |
| GET /ready | 限时查询 PostgreSQL | 200 或 503，不泄露连接信息 |

- [x] 先验证身份和请求预算，再解析正文。整包字节上限包括无 Content-Length 的流式传输。拒绝额外表单字段和重复文件，不使用客户端路径写文件。扩展名错误 400，过大 413，数据无效 422。
- [x] 进程内按身份限流，默认每分钟 60 次，超额 429 带 Retry-After。有限用户桶，网关承担跨副本总配额。所有错误只给稳定代码与请求 ID，日志不含正文、模型异常文本、身份和密钥。上游输出无效 502，数据库不可用 503，等待超时 504。
- [x] 生命周期内创建共享模型客户端与精排器，按请求分配独立会话。停止时关闭客户端及连接池。配置不足不得伪造答案。模块导入不打开外部连接。禁止在请求中自动建表。
- [x] 通过 ASGI 依赖替换测试、PostgreSQL 并发与全链路测试、Uvicorn 真实探针、独立评审和全套回归。

本步不做 JWT 登录、异步队列、硬删、SSE 或 PDF/DOCX。下一步 [Step 11](11-parsers.md)。提交信息为 `Expose ingest, retrieve, and chat over FastAPI.`
