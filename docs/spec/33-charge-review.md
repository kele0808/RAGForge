# Step 33 取消后的费用告警与只读核对

[队列观测](32-queue-health.md)按任务终态筛选，遗漏了模型请求发起后取消的任务。[异步入库](25-ingestion-jobs.md)先预留批次再发请求。即使文件没有发布，供应商也可能已经执行。预留不能证明已扣费，取消也不能证明免费。

## 计划与验收

- [x] 用现有取消 API 与模拟模型复现漏报。保持 cancelled 回执和停止发布语义。队列报告新增 cancelled_with_reservations 和 cancelled_reserved_batches，原 uncertain 与 reserved_batches 保持原口径。取消前从未预留的任务不告警。
- [x] 只读核对函数仅返回指定桶的 uncertain 与有预留的 cancelled，输出任务 UUID、原始状态、预留批次数和任务创建时间。专用登录须被授权执行函数并按登录名和角色 OID 登记到指定桶。无权限不可见，不向日常监控、HTTP 或 worker 自动授权。
- [x] 按任务 UUID 严格递增分页，单页最多 100 条。聚合与明细按数据库快照读，失败关闭。验证跨桶、撤权、错误角色绑定、分页和无副作用。禁用自动重试、账单外发、财务结论写入和清除告警。核对凭据和后续核销方式另行评审。
- [x] 迁移演练、评审、研究取舍、使用及回退说明、质量门禁。

## 使用示例

一次入库分三批发给模型，第三批等待响应时用户取消。文档不会发布，已发出的请求仍可能收费。此时 cancelled_with_reservations 增加 1，cancelled_reserved_batches 增加 3，命令退出 1。三次预留中可能有请求没有实际发出，不能据此计算应付金额。未提交任何模型批次的取消不影响告警。

迁移至 0019 后再部署使用受控入库的 API 和工作进程。新版本会拒绝带对账函数权限或审核人登记表读写权限的业务登录。旧版监控仍可能漏报取消费用，需要同步更新。监控的列权限不变。

如需核对单个任务，由管理员为具名对账人员配置独立登录。该人员能看到**整个获准桶**的任务编号、状态、预留数及创建时间，包括该桶内不同租户的记录。只向确实可跨这些租户核对账单的人员授权。没有此类授权则保持关闭。禁止使用共享登录或将权限授予 API、工作进程和监控。

```sql
GRANT USAGE ON SCHEMA public TO rag_billing_reader;
GRANT EXECUTE ON FUNCTION public.pending_ingestion_charges(text,uuid,integer)
    TO rag_billing_reader;
INSERT INTO public.charge_reviewers(bucket, login, login_oid)
SELECT :'bucket',rolname,oid FROM pg_catalog.pg_roles
WHERE rolname='rag_billing_reader' AND rolcanlogin;
```

授权登录使用 READ COMMITTED 只读会话，每页单独提交，按任务 UUID 顺序翻页。每页重新检查授权，默认 50 条，上限 100 条。下一页使用本页最后一个 job_id。请勿导出到公共日志。

```sql
SET statement_timeout='5s';
SELECT * FROM public.pending_ingestion_charges(:'bucket');
SELECT * FROM public.pending_ingestion_charges(:'bucket', :'last_job_id', 50);
```

查询按单条语句快照读取。分页期间有新任务进入核对范围时可能排在已读游标之前，每轮从第一页重新开始。空页也可能表示未授权，由管理员单独核实。created_at 是任务创建时间，不能用作供应商扣费时间。job_id 是内部编号，不能直接与供应商账单逐行关联。没有可靠关联证据时保留未知状态。此次没有接入供应商账单、发起扣款、写入核销结论或恢复任务。

管理员提交撤权后，在下一条独立查询中生效。已打开的游标、运行中的语句和已交付数据不能追回。函数拒绝固定旧快照的隔离级别。数据库降级前要先停用新版本运行程序并清理授权，存在登记行时迁移拒绝回退。降级不删除任务，但旧版监控不再报告中途取消的费用风险。

```sql
DELETE FROM public.charge_reviewers WHERE bucket=:'bucket' AND login='rag_billing_reader';
-- Revoke function access when this login no longer reviews any bucket.
REVOKE EXECUTE ON FUNCTION public.pending_ingestion_charges(text,uuid,integer)
    FROM rag_billing_reader;
```

待核对任务可按 [Step 34](34-batch-correlation.md) 另行授权查询逐批本地调用编号。
