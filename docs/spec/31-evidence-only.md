# Step 31 仅查证登记

参照[授权一致性](../research/authorization-consistency.md)、[受控登记](25-ingestion-jobs.md)及[财务查证](30-financial-evidence.md)。资料能否进入模型和当前主体能否读原文是两个独立问题。首期作为可选登记用途提供，不自动迁移历史资料，不替管理员启用。

## 计划与验收

- [x] 审核人登记时显式指定 evidence_only，原登记默认 false，提交者不能改用途。旧工作进程不能通过原审批函数读到受限对象。无模型凭据的工作进程只领取仅查证任务，不消耗普通任务重试次数。
- [x] 读取同一不可变版本，核验原件和解析摘要。强制本地结构切分，禁止语义分段和向量化，零外发批次发布，不写向量和全文 tsv。禁止普通文档缺失向量。沿用取消、失权、超时与租约接管保护。
- [x] 受限文档随审批发布原子落库。普通检索、聊天和邻块读取由 SQL 可见性谓词和行安全同时隔离。专用查证事务仍需签发、当前权限和原文校验。验证连接复用、审计回放、所有者删除和停用。
- [x] 独立评审、升级降级演练、回归、记录限制。不会阻止授权人另行复制内容，开启前须由管理员审核旧副本。

## 切换与撤回

先停新受理、排空工作进程，在测试库演练 0018。迁移需取得表锁，分配停写窗口并设置锁等待上限。沿用 [Step 25](25-ingestion-jobs.md) 的角色隔离。已有部署增加以下列权限。工作进程不应获得审批表全文读取权限。

```sql
GRANT SELECT(evidence_only) ON public.ingestion_sources TO rag_worker;
GRANT INSERT(evidence_only) ON public.ingestion_sources TO rag_reviewer;
```

部署新 API 和工作进程，再允许审核人登记。API 开启仅审批模式和签发查证。旧工作进程虽不能通过审批函数读取受限对象，但仍可能抢到任务并标记失败。禁止新旧混跑。登记示例使用受信审核工具绑定参数。

```sql
INSERT INTO public.ingestion_sources
(principal_id,bucket,object_key,version_id,source,raw_digest,review_digest,expires_at,evidence_only)
VALUES (:principal_id,:bucket,:object_key,:version_id,:filename,:raw,:review,:expires_at,true)
RETURNING id;
```

客户端仍只提交登记号。普通资料继续需要获准的模型工作进程。无密钥或禁止文档外发的工作进程仅领取受限任务。两类共用队列，监控时分别看最老排队时间。受限任务即使由具备模型权限的工作进程处理也只使用本地结构切分。成功后由签发人按 [Step 28](28-policy-evidence.md) 发布，登记本身不赋予制度效力。

运维人员可用受控维护账号核对以下聚合，正常应为零。不得把原件标识和正文写入监控。

```sql
SELECT count(*) AS violations
FROM public.ingestion_jobs j JOIN public.ingestion_sources s ON s.id=j.registration_id
LEFT JOIN public.documents d ON d.id=j.document_id
WHERE s.evidence_only AND (j.batches<>0 OR (j.state='ready' AND
  (d.evidence_only IS NOT TRUE OR EXISTS (
    SELECT FROM public.chunks c WHERE c.document_id=d.id
    AND (c.embedding IS NOT NULL OR c.tsv IS NOT NULL)))));
```

异常时停止新受理和工作进程，冻结关联范围，核实已外发记录与旧副本。保留数据库隔离策略，存在受限登记时禁止降级。原有普通资料仍按原用途处理。迁移敏感资料前先停用旧副本、排查重复上传、审核对象存储和备份，再登记新版本。不能追回历史外发。

## 安全边界

独立用途只保护本次登记的资料。不能阻止另一次普通登记、用户自行粘贴原文或数据库管理员直接读取。事务标记是受信服务内部的用途选择，不能将运行时数据库凭据交给最终用户。向量为空，不进入 HNSW，全文 tsv 为空。同库保留原文，编号、汉字表达式索引仍可能包含词项。要求物理隔离时应使用独立部署、专属桶和独立密钥。审批函数与存储版本读取仍需内部网络，禁止模型外发不等于完全离线。
