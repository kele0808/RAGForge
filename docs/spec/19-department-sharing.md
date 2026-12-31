# Step 19 · 同租户部门只读

依据[共享决策](../architecture-decisions/11-department-access.md)和[授权研究](../research/authorization-consistency.md)。

- 默认 DEPARTMENT_SHARING_ENABLED=false。开启后仅 /retrieve 和空历史 /chat 可检索私有及部门资料。
  带任意历史时保持私有，成功响应头 X-Retrieval-Scope 为 private 或 private-and-department，
  表示允许范围，不透露匹配与否。不得给严格正文添加非证据文字。
- 首期由可信数据库管理员维护本地权威目录和授权管理员范围。专用数据库登录只可在指定
  部门和指定所有者范围内签发、撤销。无 HTTP 管理入口。记录操作者、原因、起止及撤销。
  每份授权固定文档 UUID，重新上传不继承。分享只用于获准向部署模型外发的资料。
- 部门和主体同租户，只有有效直接成员能读。以主库每条语句开始时间判断半开有效期。
  所有者停用、删除、成员移除、读者停用或撤权后，新查询不可使用该路径。
  多部门不重复计分。删除和上传重放仅所有者可用。证据失权时整答丢弃。
- 先在受控部署启用。[Step 20](20-row-security.md) 已补充文档和切片行安全，自动同步、会话溯源、跨实例排空仍未实施。
  业务角色不拥有表，禁止写授权表，禁止对外暴露 SQL。停用开关后重启全部工作进程。

## 部署与撤权

1. 使用迁移角色执行 `alembic upgrade head`。0011 新建两项复合唯一约束，大表先测维护窗口和锁等待。
   沿用 [0010 的业务权限](18-principal-directory.md)。以下示例使用独立、非表主、非超级用户的数据库登录。
   rag_api 只查授权文档集合，rag_manager 只调用管理函数，不授予管理者正文读取权限。
   拒绝共享登录或以 SET ROLE 模拟管理员，函数读取实际 session_user。

```sql
GRANT EXECUTE ON FUNCTION public.department_documents(uuid) TO rag_api;
GRANT EXECUTE ON FUNCTION
    public.grant_department_read(uuid,uuid,timestamptz,timestamptz,text),
    public.revoke_department_read(uuid,text) TO rag_manager;
```

2. 受信目录维护者用绑定变量登记部门、直接成员和管理范围。禁止向上述两个登录授予关系表写权限。
   角色名及 OID 同时核对。重建角色、恢复备份后重新审核映射。若管理者只应管理部分资料，不授予整位所有者的范围。

```sql
BEGIN;
INSERT INTO public.departments(id,tenant_id) VALUES (:dept,:tenant);
INSERT INTO public.department_members(department_id,tenant_id,principal_id)
VALUES (:dept,:tenant,:reader);
INSERT INTO public.department_managers(department_id,tenant_id,owner_id,login,login_oid)
SELECT :dept,:tenant,:owner,rolname,oid FROM pg_catalog.pg_roles
WHERE rolname='rag_manager' AND rolcanlogin;
COMMIT;
```

3. 检查上一步每条插入恰好一行。管理者核实具体文档版本、部门、外发范围和时间窗口后，使用专用连接签发，
   保存返回的授权 UUID 供撤销。时间使用带时区的参数。撤销调用独立执行。

```sql
SELECT public.grant_department_read(:dept,:doc,:start_time,:end_time,:approval_ref);
```

```sql
SELECT public.revoke_department_read(:grant_id,:revocation_ref);
```

同一部门同一文档至多一条未撤销记录，到期后续签也要先撤销旧记录。签发结果丢失时由审计方查
department_grants 取回 ID。移除管理员权限不会自动撤回已发授权。调岗时目录维护者执行
`DELETE FROM public.department_members WHERE department_id=:dept AND principal_id=:reader`。
另有有效部门路径或本人所有权时仍可读取。紧急全面阻断采用 Step 18 主体停用。

4. 用隔离测试库的超级用户执行 `psql -X -f tests/store/department_roles.sql` 验证权限分离，
   验证单轮、带历史和撤权后结果，再在获批部署设置 `DEPARTMENT_SHARING_ENABLED=true` 并重启。
   客户端应将 private 显示为“仅检索个人资料”。网关须保留 X-Retrieval-Scope。
   多轮请求的历史仍可能按 Step 17 获准发送给模型，禁止传入无权处理的历史。
   业务数据库登录是受信服务边界，允许按主体查询可用授权 ID，不能交给最终用户。
   回退时关开关并排空旧实例。存在部门时 0011 拒绝降级，防止丢失授权记录。
