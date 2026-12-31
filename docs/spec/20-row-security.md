# Step 20 · 业务数据库行安全

依据[部门授权设计](../architecture-decisions/11-department-access.md)和[研究记录](../research/authorization-consistency.md)。

- 对 documents、chunks 分别启用 PostgreSQL RLS。保留现有应用谓词。直接读块也必须经过当前文档可见性。
  缺主体、主体失效、资料隔离、文档未就绪或已删均不可见。只有授权的单轮请求可扩展到同租户直接部门。
- 解析可信网关标识后，在请求会话的每个新业务事务用事务局部参数绑定不可复用主体和共享范围。
  提交、异常回滚和连接复用均不得把身份带到下一请求。主库 READ COMMITTED 复核撤权。
- 仅允许本人新建文档和写入本人文档的块。业务角色不得直接更新、硬删、清空资料或写目录关系。
  软删封装为固定搜索路径的受限函数。重试遇到不可见的已删键仍返回 409，不得触发向量调用。
- RLS 防止应用漏写过滤条件。受信服务仍能设置事务参数，不能将数据库连接开放给调用者。
  迁移与离线维护独立授权，不对超级用户提供隔离保证。

## 账号与迁移

先停写并排空旧进程。使用持有表的迁移角色执行 `alembic upgrade head`。受限函数必须由
可信表主拥有，固定搜索路径。不要为业务进程提供迁移凭据。不要在数据库或登录角色级别设置
rag.principal、rag.department 默认值。数据库主连接使用 READ COMMITTED。

示例以新建的独立登录 rag_api 为例，口令或证书由部署系统提供。既有角色须清理继承权限、
列级写权限和不必要的角色成员资格。特别检查旧版删除接口所需的 UPDATE 权限。
`DEPARTMENT_SHARING_ENABLED` 开启时，启动检查拒绝表主、可绕过行安全的角色、目录写权限、
管理函数权限及缺少必要读写或函数权限的账号。私有部署仍需自行核验，不应以迁移账号运行。

```sql
CREATE ROLE rag_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO rag_api;
GRANT SELECT, INSERT ON public.documents, public.chunks TO rag_api;
GRANT SELECT ON public.principals, public.legacy_bindings TO rag_api;
GRANT EXECUTE ON FUNCTION
    public.rag_actor(), public.department_documents(uuid),
    public.lock_active_principal(uuid), public.upload_withdrawn(text[]),
    public.withdraw_document(uuid) TO rag_api;
```

部署时分别为 Alembic 和 API 进程注入各自的 DATABASE_URL。部门集合函数出现在读取策略中，
即使未开启共享也需要执行权限。部门关系表不授予直接权限。目录读取和任意 SQL 执行仍属于
受信应用边界。自定义事务参数可由数据库客户端设置，不能防止数据库凭据被盗或任意 SQL 执行。
通过独立连接和受限网络保护这条边界。启动检查也不能代替对后续权限变更的持续审计。

用业务登录验证 `SELECT row_security_active('public.documents'), row_security_active('public.chunks')`
两项均为真，未绑定身份时两表计数均为零。验证上传、删除、相同键重放和私有追问后再恢复流量。
降级 0011 会移除两表策略及三个函数，必须先排空业务流量并确认回退版本、旧角色与删除权限；
不能仅降数据库继续运行新 API。

## 测试边界

测试使用本机隔离的 ragforge_test，建库和迁移账号需要创建临时登录的权限。
真实 API 集成测试以临时受限账号连接，结束后释放其授权并删除该账号。
复用同一 PostgreSQL 后端验证提交、回滚与未绑定读操作。重放以读文档和块数的单条语句为准。
若删除随后提交，当前重放可能返回原成功结果，后续重试必须冲突。
