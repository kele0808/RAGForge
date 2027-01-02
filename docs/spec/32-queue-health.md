# Step 32 分用途入库队列观测

[仅查证登记](31-evidence-only.md)使无模型凭据的进程可持续处理受限资料。此时普通资料可能一直排队，数据库探针仍然健康。结合[运营研究](../research/operating-rag.md)与[任务恢复](../architecture-decisions/16-ingestion-recovery.md)，提供运维侧只读检查，保持公共存活和就绪探针独立。

## 计划与验收

- [x] 用真实 PostgreSQL 复现一个用途积压而另一个正常。限定当前 bucket，按 indexed 和 evidence_only 两组输出等待数、最老等待秒数、执行中数、租约过期数、待核销数及其预留批次，空组也输出。只展示固定字段，禁止输出身份、桶、对象、请求或文档标识。
- [x] 单语句快照以数据库时间计算，短只读事务与总超时。可指定排队告警秒数。达到阈值、过期或费用不确定时退出 1，正常 0，配置或读取失败 2。永不自动重试付费任务，错误不能伪装成空队列。
- [x] 提供最小权限、告警与处置说明，核查数据库权限、跨桶、并发读取、脱敏失败路径、回归和评审。首次不新增网络监听端口，不改变现有探针。

## 接入

迁移到 0018 后，由可信运维系统使用专用只读登录运行。凭据不下发给客户端。该角色能读同库各桶的指定元数据列，配置的桶仅限定报告范围，不能作为数据库租户隔离机制。只面向受权跨桶管理员。不要复用模型密钥或对象存储身份。

```sql
GRANT USAGE ON SCHEMA public TO rag_queue_monitor;
GRANT SELECT(id,bucket,evidence_only) ON public.ingestion_sources TO rag_queue_monitor;
GRANT SELECT(registration_id,state,created_at,batches,lease_until)
    ON public.ingestion_jobs TO rag_queue_monitor;
```

显式设置 DATABASE_URL 和 INGESTION_BUCKET，禁止使用开发库默认连接。运行 `uv run --no-sync python -m rag.store.queue_health --max-wait-seconds 300`。默认 300 秒是可调的初始观察值，不代表已有服务承诺。标准输出是两组固定字段 JSON。可由现有监控系统定时采集。专用登录无权读取正文、对象路径、用户身份和请求键。

| 信号 | 解释和动作 |
| --- | --- |
| queued / oldest_wait_seconds | 等待任务数及从创建时间起的最大整数秒数。普通任务持续积压时检查具有嵌入许可的进程、桶配置和上游可用性。仅查证积压先查存储与解析。合法但配错的空桶与空队列无法区分，上线前对照一次已知任务 |
| running / expired | 当前有效租约与已过期未处置租约分别计数。核对工作进程与数据库时钟，不手工清除租约 |
| uncertain / reserved_batches | 费用待核销任务及这些任务的预留批次数。预留并不证明已收费。由运维在受控渠道核对账单，不自动重放 |
| cancelled_with_reservations / cancelled_reserved_batches | [Step 33](33-charge-review.md) 单独统计已取消但有预留的任务和批次。任一此类任务触发退出 1，预留不代表收费 |
| 退出 2 | 检查配置、列权限和数据库。查询超时 3 秒，连接及查询事务整体超时 5 秒。不能按健康或零流量处理 |

这是瞬时存量，不能回答吞吐量、历史失败率或真实费用。费用未核销的旧任务仍会持续提示，后续需独立核销凭据。高频运行前先检查执行计划和数据库负载，采集失败时降低频率，保持数据面服务可用。停用只需移除调度和撤销监控角色授权。
