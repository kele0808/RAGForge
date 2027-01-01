# Step 26 受控部署的入库边界

沿用 [Step 25 的审批登记](25-ingestion-jobs.md)和[用途许可](17-model-egress.md)。用户已确认有受控存储时默认禁止同步上传，过渡期显式选择混合模式。

| INGESTION_MODE | INGESTION_BUCKET 为空 | 已配置桶 |
| --- | --- | --- |
| auto（默认） | 仅同步 | 仅审批任务 |
| reviewed | 配置错误 | 仅审批任务 |
| mixed | 配置错误 | 审批任务与同步同时可用 |

## 计划和验收

- [x] 先复现绕过。验证网关检查优先、带前缀部署、尾斜杠和流式请求。仅审批模式在读取正文和调用依赖前返回 403 review_required，不能通过自报审核头或重放旧键绕过。直接调用同步管线也必须在读取文件、占用数据库或调用模型前拒绝。
- [x] 仅审批 API 角色不得对文档或切片持有表级或列级 INSERT，启动检验。工作进程保持独立发布能力。验证真实数据库登录、审批到发布、查询与删除。混合模式仍检查用途许可并给出启动告警。
- [x] 本步只限制新增。后续 [Step 27](27-publication-visibility.md) 在仅审批模式隔离未审核存量。验证非法配置、回退说明、独立评审、回归与双版本 CI。

## 部署与回退

1. 先在网关暂停上传，排空旧请求和旧进程。按 [Step 25](25-ingestion-jobs.md) 配置角色。建议生产固定 INGESTION_MODE=reviewed，遗漏桶时启动失败。auto 兼容旧部署，桶配置丢失时会恢复同步路径。
2. 仅审批 API 使用独立登录，保留 SELECT、撤回文档函数与受理任务的能力。执行下列语句后检查所有列级和继承授权。工作进程仍需写权限，严禁共用登录。

```sql
REVOKE INSERT ON public.documents, public.chunks FROM rag_api;
SELECT has_any_column_privilege('rag_api','public.documents','INSERT'),
       has_any_column_privilege('rag_api','public.chunks','INSERT');
```

3. 两列均须为假。重启 API，验证已认证的 POST /documents 返回 403 review_required。客户端改向 POST /ingestion-jobs 提交登记号。验证审批任务完成、检索与删除再开放流量。不要让旧版服务继续接收同步上传。
4. 临时兼容时显式设 mixed，在网关限制同步调用方，单独为过渡 API 恢复 Step 20 的 INSERT。检查启动告警和出域许可，过渡期结束后撤回权限。紧急停写应封锁网关并暂停工作进程，不要清空桶名使 auto 恢复同步入口。

本步骤约束新增路径。旧资料不会因此取得审核记录。生产切换前先盘点同步资料、待处理任务及仍可接收请求的旧实例。

评审修正了缺少桶名时配置异常可能包含其他环境变量的问题。校验异常不再打印输入，测试检查脱敏、混合模式告警和真实受限角色。存量隔离后续独立验证。
