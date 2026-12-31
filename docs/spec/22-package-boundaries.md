# Step 22 · 包边界与代码风格

按职责定位实现，保留 src/rag 包名与外部契约。取代早期步骤中的目录示例。

- 根目录只保留包标识与兼容 ASGI 入口。配置在 config，跨模块数据契约与编号规则在 domain，
  模型出域与通用向量客户端在 providers。检索不再依赖入库。
- API 组装、资源生命周期、依赖注入、路由各自独立。store 管理引擎工厂和 ORM 注册，
  将组织主体、文档、切片与声明基类分开。单轮问答、多轮编排和状态归 qa。
- 保持 rag.main:app、rag.config 的公开导入、rag.qa.ask、rag.graph.run_rag、HTTP 路径、
  环境变量、数据库结构、解析子进程及离线核验命令可用。内部模块迁移提供对照表。
- 测试按职责归档，根目录只保留 conftest.py。检查静态依赖、空占位注释、命名、导入排序、
  格式和文档证据链接。仓库不跟踪个人 IDE 文件。保持已有迁移标识、顺序和 DDL。
- 对照 RAGFlow 的 api/db/db_models.py 和 api/db/services。采用持久层集中注册与服务分工，
  SQLAlchemy 通过模型包统一注册表，不把多个业务实体堆进同一模型文件。

## 内部模块迁移对照

下表路径相对 src/rag。公开入口保留，直接引用旧内部模块的调用方需要同步更新。

| 旧位置 | 新位置 | 职责 |
|---|---|---|
| main.py | api/app.py、api/routes/health.py | 创建应用和健康检查，main.py 只导出旧入口 |
| api/deps.py | api/dependencies.py、api/lifespan.py | 请求依赖与进程级资源分别管理 |
| api/ingest.py、api/retrieve.py、api/chat.py | api/routes/documents.py、retrieval.py、chat.py | 按 HTTP 资源组织路由 |
| config.py | config/runtime.py | 设置和用途类型仍从 rag.config 导入 |
| types.py | domain/answers.py、domain/retrieval.py | 回答和检索契约从 rag.domain 导入 |
| identifiers.py | domain/identifiers.py | 索引与检索使用同一编号语法 |
| ingest/embedder.py、egress.py | providers/embeddings.py、providers/egress.py | 共享的向量调用和模型外发许可 |
| qa.py、graph/rag_graph.py、graph/state.py | qa/single_turn.py、qa/multi_turn.py、qa/state.py | 统一从 rag.qa 导入 ask 和 run_rag，保留 rag.graph.run_rag |
| models/document.py、models/chunk.py | store/models/ 下的 base、principal、legacy_binding、document、chunk | 从 rag.store.models 导入模型及注册表 |
| store/db.py | store/database.py | 移除未使用的缓存工厂。应用用 create_runtime_engine 创建引擎并在退出时释放 |

测试分别归入 tests/config、providers、qa、store 与 architecture。共享文档样本生成器放在
tests/support。增加新业务包时先在 [边界检查](../../tests/architecture/test_package_boundaries.py)
中声明允许的依赖。规则检查静态导入，不解析动态加载。

## 验收

Python 3.13 下运行以下命令。完整测试需要隔离的 PostgreSQL 16 与 pgvector，见
[测试边界](20-row-security.md#测试边界)。测试会清空专用库中的业务表并创建临时角色。

```bash
uv sync --locked --extra dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pytest -q
uv build --wheel
```
