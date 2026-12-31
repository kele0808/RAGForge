# Step 18 · 不可复用的组织主体与旧资料隔离

先排空旧服务。网关只传唯一 X-Authenticated-User，值为当前组织专用的稳定、不复用的标识。
管理员在 PostgreSQL 主库预置标识、全局唯一主体 UUID 和租户 UUID。一个主体只绑定一个租户，
跨组织另建主体。身份记录只允许一次停用，不可删除、转租户或恢复。业务角色只读目录。
本地提交即生效。不接受自报租户、自动注册或按邮箱推断。

- 四个 HTTP 业务操作均先查有效主体。未知或已停用统一 403，数据库异常按现有错误处理。
- 新文档绑定主体外键，租户由不可变主体唯一确定。SQL 召回、父段、响应复核与删除同时检查主体有效性。
  上传重放检查有效性，提交前锁定并复核主体。停用期间已发送数据无法撤回。
- 历史文档外键为空，HTTP 不可见。受信管理员在停写时以旧 owner、目标主体、完整文档 UUID 清单
  显式绑定，必须包含删除记录。清单不符、已停用、已写入新文档、归属混杂则保持隔离。
  保留旧键摘要并兼容重放，删除键仍冲突。未核验不得开放该主体的写流量。
- 直接 Python 旧接口只用于可信离线数据和隔离评测，不能作为业务入口。禁止新旧服务混跑。
  本步不开放部门共享、跨组织历史、自动目录同步或 RLS。

## 运维切换

1. 先停写、排空请求、备份并验证恢复。关闭旧服务和所有在线旧 SDK 入口。迁移角色执行
   `alembic upgrade head`。0010 创建部分索引并取得表锁，先用相同数据量测量维护窗口。
   外键为空的存量资料不会进入 HTTP 检索、删除和重放。禁止用旧程序回滚，已登记主体时降级会失败。
2. 使用独立的非表主运行角色，禁止超级用户、目录写权限、建表和变更函数权限。
   除原业务表的必要权限外，按下例授权。将 rag_api 替换为实际角色。
   锁函数由受控迁移角色拥有，固定搜索路径，仅对有效主体持有共享行锁到事务结束。
   业务角色不能直接使用 FOR SHARE，因为 PostgreSQL 要求目标表至少一列的更新权。

```sql
GRANT SELECT ON public.principals, public.legacy_bindings TO rag_api;
GRANT EXECUTE ON FUNCTION public.lock_active_principal(uuid) TO rag_api;
```

3. 身份管理员核验网关映射后用参数化 SQL 登记。下列 :变量 由操作工具绑定。
   不使用邮箱、可复用工号或其他组织的 subject。目录作为本地权威来源，未接人事系统自动同步。
   旧资料须在首次使用前逐件核对来源、内容、已删除记录和归属，保留审批记录。
   下列绑定仅用于一个旧所有者完整对应一个新主体的情况。无旧资料时省略绑定调用。
   不能只凭旧库查出的清单自动批准。混合归属保持隔离，禁止通过删行凑齐清单。

```sql
BEGIN;
INSERT INTO public.principals (id, tenant_id, subject)
VALUES (:principal_uuid, :tenant_uuid, :gateway_subject);
SELECT public.bind_legacy_documents(:old_owner, :principal_uuid, :approved_uuid_array);
COMMIT;
```

4. 核对主体、文档数、删除标记、重放结果与异租户不可见性再恢复流量。暂停访问时执行
   `UPDATE public.principals SET active=false WHERE id=:principal_uuid AND active` 并确认提交。
   如需重新入职，用新主体重新审批，不继承旧资料。异常绑定立即停用并保留现场。
   不授予运行角色 UPDATE(principal_id)、TRUNCATE 或旧库映射函数权限。

网关头在请求体读取前验证，目录在 FastAPI 业务依赖中检查。非法 JSON 可先返回 422。
每批向量请求复查成员，生成前及返回前通过证据查询复查。模型请求与数据库检查之间仍有时间差。
未实现跨进程排空、逐租户外发策略或历史来源验证。共享功能保持关闭。
