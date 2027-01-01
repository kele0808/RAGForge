# Step 25 可恢复的异步入库

依据[任务恢复](../architecture-decisions/16-ingestion-recovery.md)和[索引生命周期](../research/index-lifecycle.md)。保留 POST /documents 的同步契约。同步入口是否开放由 [Step 26](26-reviewed-ingestion.md) 决定，异步任务单独使用幂等键空间。禁止在 API、队列和日志中保存原件。

## 计划和验收

- [x] 新入口未配置时关闭，启用时强制受限数据库角色。受理返回 202，按当前主体隔离幂等、状态和取消。其他人不能通过部门阅读权限管理任务。原件定位由可信记录提供，禁止客户端传入 URL。
- [x] 独立工作进程通过 PostgreSQL SKIP LOCKED 领取任务，数据库时钟租约、接管代次、有限尝试次数。进程崩溃后仅自动接管尚未发起付费调用的任务，无法确定收费结果的任务隔离，禁止盲目重试。
- [x] 读取指定版本且复核摘要和文件预算，复用解析与切分，每批外发前重新检查处理资格。网络调用不持有数据库连接。仅当前有效代次可在一个事务发布全部文档、片段和成功凭据。取消、失权或过期不能发布。
- [x] 用真实 PostgreSQL 和模拟依赖验证重放、竞争、跨主体、撤权、超时接管、费用不明、原件变化与发布可见性。独立评审并更新部署和恢复说明。

## 已确认的版本与审批契约

独立审核角色登记不可修改的 S3 bucket、对象 key、非 null VersionId、原始文件名、SHA-256、Step 21 review_digest、不可复用主体和审批截止时间，允许单向撤销。API 仅接收 registration_id 和 Idempotency-Key。一个登记最多一个任务。工作进程凭独立只读身份拉取指定版本。审批限于本次入库，不赋予制度效力，已发布后撤回资料须走文档删除。

## 部署与最小授权

先用表主执行 `alembic upgrade head` 至 0018，先按 [Step 27](27-publication-visibility.md) 停写、排空旧工作进程并盘点。API、工作进程、审核人分别使用独立登录与私有网络。API 沿用 [Step 20](20-row-security.md) 的 rag_api 授权。仅审批模式必须去掉 documents 和 chunks 的 INSERT，另执行下列授权。审核人应使用具名账号，凭证由部署系统提供。启用前逐一核验实际权限，禁止非继承的隐藏角色成员关系。

```sql
GRANT EXECUTE ON FUNCTION public.accept_ingestion(uuid,text,text),
  public.ingestion_receipt(uuid,boolean) TO rag_api;

CREATE ROLE rag_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO rag_worker;
GRANT SELECT, INSERT ON public.documents, public.chunks TO rag_worker;
GRANT SELECT ON public.principals, public.legacy_bindings TO rag_worker;
GRANT EXECUTE ON FUNCTION public.lock_active_principal(uuid), public.rag_actor(),
  public.department_documents(uuid), public.reviewed_source(uuid,uuid,text) TO rag_worker;
GRANT SELECT(id,bucket,evidence_only) ON public.ingestion_sources TO rag_worker;
GRANT SELECT, UPDATE(state,attempt,lease_until,batches,document_id)
  ON public.ingestion_jobs TO rag_worker;

CREATE ROLE rag_reviewer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO rag_reviewer;
GRANT INSERT(principal_id,bucket,object_key,version_id,source,raw_digest,review_digest,expires_at,evidence_only),
  SELECT(id), UPDATE(revoked_at) ON public.ingestion_sources TO rag_reviewer;
```

1. 存储负责人为专用私有桶开启版本控制和对象保留，禁止工作进程修改或删除版本。仅工作进程获得指定前缀的 s3:GetObjectVersion 和必要的解密权限，API 不持有云凭证。不使用 VersionId 为空或 null 的原件。VersionId 本身不能防止版本被永久删除。
2. 审核人从可信渠道核对主体、版本和原文件名，对该版本运行 [Step 21](21-document-review.md) 并核对提取文本。raw_digest 是原件字节的 SHA-256 小写十六进制，review_digest 为 --verify 的输出。通过受控管理连接参数化执行以下语句，将返回的登记号交给所属主体。版本、权限范围或解析结果变化时重新审核。登记和撤销应纳入企业审计，拒绝审核人兼任业务应用账号。

```sql
INSERT INTO public.ingestion_sources
  (principal_id,bucket,object_key,version_id,source,raw_digest,review_digest,expires_at)
VALUES (:principal_id,:bucket,:object_key,:version_id,:filename,:raw,:review,:expires_at)
RETURNING id;
-- 撤销一次处理授权，已发出的请求不可追回
UPDATE public.ingestion_sources SET revoked_at=clock_timestamp() WHERE id=:registration_id;
```

3. API 和工作进程设置相同 INGESTION_BUCKET，分别注入对应的 DATABASE_URL。仅查证登记见 [Step 31](31-evidence-only.md)。处理普通资料的工作进程独立配置 AWS 区域、工作负载身份、OPENAI_API_KEY 和 MODEL_EGRESS_ALLOWED='["document_embedding"]'。保持当前生产模型、维度和解析版本一致。执行 `uv sync --locked --extra worker` 后以进程管理器运行 `uv run --no-sync python -m rag.ingest.job_worker`。配置为空时禁止受理。不得使用 SDK 调试日志记录对象路径或模型载荷。

## 客户端与故障恢复

POST /ingestion-jobs 要求单一 Idempotency-Key，JSON 仅含 registration_id。返回 202 及 job_id、state、document_id。相同主体同键同登记重放当前状态，同键换登记 422，同登记换键 409。GET /ingestion-jobs/{job_id} 返回当前状态，非所有者 404。DELETE 同路径仅取消排队和执行中的任务，重复取消幂等，其他终态 409。发布先完成时必须使用原文档删除接口。资料删除后凭据只显示 withdrawn。授权到期和取消都不能追回已经发送的内容。

| 状态 | 运维处理 |
| --- | --- |
| queued / running | 单工作进程一次处理一件，空闲轮询 2 秒。数据库租约 120 秒，处理时限 110 秒，阻塞下载取消后等待线程退出。存储异常暂停 30 秒，未付费的过期任务最多领取 3 次。关注最老待处理时间、过期租约和存储失败 |
| cancelled / failed | 取消或校验失败不发布。纠正来源后重新登记，禁止手工重置旧任务。取消并不表示没有产生费用 |
| uncertain | 已预留至少一个模型批次但未确认发布。禁止自动重试，先按供应商账单核查。分片和语义切分共用最多 16 个批次，每批最多 64 个输入。没有金额预占或跨系统恰好一次计费保证 |
| ready / withdrawn | 成功凭据与文档及片段原子提交。删除后不重复发布。原件、备份和审批记录的保留清理由各自管理方负责 |

停用时先从网关阻止新受理，保留状态与取消，排空或处置在途任务后停工作进程，在网关封锁同步与异步上传后再按 [Step 26](26-reviewed-ingestion.md) 调整配置。保留表与凭据。非空表禁止降级删除。首次接入先使用隔离桶、小流量及独立审核记录，验证角色、费用、撤销和告警，再进行容量验收。
