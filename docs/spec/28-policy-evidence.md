# Step 28 受权签发与独立制度查证

依据[双时间线研究](../research/temporal-knowledge.md)与[业务口径](../architecture-decisions/09-policy-lifecycle.md)。查证按受信业务系统指定的范围 UUID 和业务日返回签发原文。一个范围代表一个租户下已规范化的制度、地区和人员类别组合。客户端声明的范围不能证明个人符合办理条件。普通 /chat 保持资料问答，不判断制度效力。

## 计划和验收

- [x] 重现追溯修订、未来生效、当前撤权和同范围并发发布。办理读取当前完整时间表，审计人员另按留存的批次号回放。禁止用时间戳猜测批次。
- [x] 管理员登记范围、独立数据库签发登录及 OID、可回放主体。受控 SQL 入口校验权限、幂等键、基线、审批摘要和有序块清单。按范围串行提交，禁止覆盖旧批次或跨租户绑定。每段一份原件，完整时间表按业务日左闭右开，不重叠、无内部空档。空表显式停用办理，安全冻结同时阻断回放。
- [x] 默认关闭。仅审批模式显式启用 POST /policies/lookup 和 POST /policies/replay。单条 SQL 固定批次和当前 ACL，不调用模型。缺项、失权、正文变化、未签发或冻结统一 404，不返回部分证据，不回落旧版本。响应包括范围、业务日、批次、适用区间和有序逐字原文与来源位置。
- [x] 独立评审、迁移演练、发布与回放样例、局限、全量回归与双版本 CI。

## 部署与签发演练

先升级至 0017，沿用[审批模式](26-reviewed-ingestion.md)与[存量隔离](27-publication-visibility.md)的低权限角色。仅在受信的业务调用端能确定范围及当地业务日时设置 POLICY_LOOKUP_ENABLED=true 和 INGESTION_MODE=reviewed。管理员维护租户内唯一的 scope_key，禁止复用范围或变更其含义。API 和 worker 不持有治理表权限。签发使用专属数据库登录，不可借共享连接池 SET ROLE 冒充。以下 psql 变量由管理员从受信目录取得。

```sql
GRANT EXECUTE ON FUNCTION public.resolve_policy(uuid,date,bigint) TO rag_api;
GRANT EXECUTE ON FUNCTION public.issue_policy(uuid,bigint,uuid,jsonb,text) TO rag_publisher;
INSERT INTO public.policy_scopes(id,tenant_id,scope_key)
VALUES (:'scope', :'tenant', 'lodging.standard.shanghai');
INSERT INTO public.policy_publishers
SELECT :'scope',rolname,oid FROM pg_roles WHERE rolname='rag_publisher';
INSERT INTO public.policy_auditors VALUES (:'scope', :'tenant', :'auditor');
```

审核人员在有权读取指定原件的环境中核对文件版本、登记摘要、正文与位置。下例按文档列出候选块。签发人须另行核实完整性，尤其是适用条件和例外。禁止向签发登录直接授予全库读取权限。

```sql
SELECT d.id AS document_id, s.review_digest, c.content,
       jsonb_build_object('id',c.id,'page',c.page,'chunk_index',c.chunk_index,
           'digest',encode(sha256(convert_to(c.content,'UTF8')),'hex')) AS proof
FROM public.documents d JOIN public.ingestion_jobs j ON j.id=d.publication_job_id
JOIN public.ingestion_sources s ON s.id=j.registration_id
JOIN public.chunks c ON c.document_id=d.id
WHERE d.id=:'doc' AND d.deleted_at IS NULL ORDER BY c.chunk_index;
```

签发人用独立连接提交。proofs 是按展示顺序组成的 JSON 数组。每段 1 至 16 个不重复的原子块，每块最多 8192 字节，时间表最多 64 段且 JSONB 文本不超过 256 KiB。以下初始批次从 1 月起无终止日。更正 7 月时，以基线 1 重新提交完整的三段数组，分别覆盖 1 月至 7 月、7 月至 8 月及 8 月以后。每次决策使用新的 UUID，网络重试保持原参数。基线冲突须重新审核，不能自动改基线重试。

```sql
SELECT public.issue_policy(:'scope',0,:'request_id',
  jsonb_build_array(jsonb_build_object('start','2026-01-01','end',NULL,
    'document_id',:'doc','review_digest',:'digest','evidence',:'proofs'::jsonb)),
  '年度住宿标准首次签发');
```

使用网关身份 POST /policies/lookup，提交
`{"scope_id":"10000000-0000-4000-8000-000000000001","business_date":"2026-07-18"}`。
保存返回的 scope_id、business_date 和 batch 作为业务查证凭据。POST /policies/replay 另需正整数 batch，仅已登记的审计主体可用。两者还需当前文档权限。evidence 按签发顺序保留 quote、chunk_id、page 和 chunk_index。无可用依据时 404，参数不合规时 422。不得用聊天补全缺项。

## 运行边界与回滚

- 业务撤销用当前基线签发空数组，允许按权限回放。安全事件由管理员执行 `UPDATE public.policy_scopes SET frozen=true WHERE id=:'scope'`，阻止后续查证、回放和签发。冻结仅针对制度接口，敏感原件另需撤销共享或删除，普通资料问答不会自动停用。
- 授权以单条查询的数据库快照为界，已返回的副本无法追回。回放要求原件及位置仍可核实。签发是数据库身份授权操作，不提供数字签名或防特权管理员篡改保证。备份恢复后先隔离流量，核对冻结、授权与最新批次。
- 观察两条路由的 404、422、5xx 和延迟，结合受控签发记录排查，禁止记录正文。紧急回退关闭 POLICY_LOOKUP_ENABLED 并重启，保留批次。存在治理范围时数据库拒绝直接降级。
