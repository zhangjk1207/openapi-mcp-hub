# openapi-mcp-hub

[![CI](https://github.com/zhangjk1207/openapi-mcp-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangjk1207/openapi-mcp-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![README-English](https://img.shields.io/badge/README-English-blue.svg)](README.md)

将任意 **OpenAPI 3.0 / 3.1 或 Swagger 2.0 规范**，或在线 **PostgreSQL / MySQL 8+ 数据库**，一键发布为生产可用的 **MCP 服务端点**。单进程、单端口、零代码。

<p align="center">
  <img src="https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/demo.gif" alt="openapi-mcp-hub demo" width="840" />
</p>

---

## 核心定位

无需为每个内部 REST API 或数据库单独维护一个 MCP Server 进程。`openapi-mcp-hub` 以单进程网关将所有服务统一挂载在 `/mcp/{name}` 下，集中管理鉴权凭据、SSRF 防护、工具裁剪与调用可观测性：

```mermaid
flowchart LR
  Clients["MCP 客户端<br/>(Claude Code / Cursor / Codex / stdio bridge)"]
  Hub["openapi-mcp-hub (:20033)<br/>/mcp/{name} · /services · Web 控制台"]
  Store[("FileStore 或 PgStore")]
  APIs["上游 REST API<br/>(OpenAPI 3.0/3.1 · Swagger 2.0)"]
  DBs[("PostgreSQL / MySQL 8+<br/>(6 层只读防护)")]

  Clients -->|"Streamable HTTP / SSE / X-Api-Key 或 JWT"| Hub
  Hub --> Store
  Hub -->|"凭据注入 + SSRF 白名单"| APIs
  Hub -->|"list_tables · describe_table · query"| DBs
```

---

## 快速开始

### 方式 1：60 秒 Docker Compose 体验

一键启动网关、PostgreSQL 16（`PgStore`）与 Petstore Mock API，并自动注册 `/mcp/petstore`：

```bash
git clone https://github.com/zhangjk1207/openapi-mcp-hub.git
cd openapi-mcp-hub
docker compose up -d
```

- **Web 控制台**：`http://localhost:20033`（管理员 Token：`demo-admin-token`）
- **预注册 MCP 端点**：`http://localhost:20033/mcp/petstore`（`X-Api-Key: psk-demo-petstore-key`）

### 方式 2：`pip` / `uvx` 直接运行

```bash
pip install openapi-mcp-hub
# 或免安装直接运行：
uvx openapi-mcp-hub

OPENAPI_MCP_HUB_ADMIN_TOKEN=change-me openapi-mcp-hub
```

### 方式 3：独立 Docker 容器

```bash
docker run -d --name openapi-mcp-hub -p 20033:20033 \
  -e OPENAPI_MCP_HUB_ADMIN_TOKEN=change-me \
  -v "$PWD/data:/app/data" \
  ghcr.io/zhangjk1207/openapi-mcp-hub:latest
```

---

## 接入 MCP 客户端

| 客户端 | 传输协议 | 接入方式 |
| --- | --- | --- |
| **Claude Code** | Streamable HTTP | `claude mcp add --transport http petstore http://localhost:20033/mcp/petstore --header "X-Api-Key: psk-demo-petstore-key"` |
| **Cursor / Windsurf / Cline** | Streamable HTTP | URL 填 `http://localhost:20033/mcp/petstore`，附加 Header `X-Api-Key: psk-...` |
| **旧版 SSE 客户端** | SSE | `GET /mcp/{name}/sse` + `POST /mcp/{name}/message?session_id=...` |
| **仅支持 stdio 的客户端** | 内置 `bridge` | `openapi-mcp-hub bridge --url http://localhost:20033/mcp/petstore --header X-Api-Key=psk-...` |

`mcpServers` 配置示例（通过内置 stdio 桥接器）：

```json
{
  "mcpServers": {
    "petstore": {
      "command": "openapi-mcp-hub",
      "args": [
        "bridge",
        "--url", "http://localhost:20033/mcp/petstore",
        "--header", "X-Api-Key=psk-demo-petstore-key"
      ]
    }
  }
}
```

---

## 核心特性

### OpenAPI → MCP
- **多版本规范接入**：支持 OpenAPI 3.0、OpenAPI 3.1 与 Swagger 2.0（自动规范化为 OAS 3.0），支持内联 JSON（`spec`）、原始 JSON/YAML 文本（`spec_text`）或远程 URL（`spec_url`，最多 5 跳手动重定向并逐跳校验 SSRF 白名单；规范上限 10 MiB，`$ref` 最大深度 64）。
- **面向 Agent 优化的工具生成**：
  - 自动推断 `ToolAnnotations`（`readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint`）。
  - 描述与 Schema 精简（剥离 HTML/Markdown 噪音，工具描述上限 320 字符、字段描述上限 160 字符）。
  - 严格的 `jsonschema` 入参校验与默认值自动填充。
  - **渐进式工具发现**：当服务暴露工具数 `>= 8`（或超过 `--advertise-limit`，默认 `50`）时，自动注入零依赖 BM25 `search_tools` 工具（支持英文分词与中文双字切分），避免撑爆模型上下文。
- **上游鉴权与响应模板**：支持 `bearer`、`api_key`（Header/Query）、`basic` 与 `oauth2` Client Credentials（自动缓存 Token、提前 60 秒续期、401 自动重试一次），凭据一律通过环境变量名间接引用、绝不落盘；支持 `{{response.a.b || fallback}}` 响应模板裁剪。

### 数据库 → MCP（PostgreSQL & MySQL 8+）
通过 `db.url_env`（指向 `postgresql://` 或 `mysql://` 连接串环境变量）注册数据库后，自动生成 3 个只读工具（`list_tables`、`describe_table`、`query`），内置 **6 层只读安全防护**：

1. **词法白名单**：仅允许单条 `SELECT` / `WITH` / `EXPLAIN`，拒绝 `EXPLAIN ANALYZE`、SQL 注释（`--`、`/* */`）与多语句 `;`。
2. **数据库级 `READ ONLY` 事务**：PostgreSQL `readonly=True` 事务 / MySQL `START TRANSACTION READ ONLY` + `ROLLBACK`。
3. **外层行数截断**：自动包裹 `LIMIT {max_rows + 1}`（默认 `max_rows=200`）并返回 `truncated` 标记。
4. **语句超时**：PostgreSQL `statement_timeout` / MySQL `max_execution_time`（默认 `15.0s`）。
5. **独立连接池**：按服务隔离连接池（`min=1, max=5`）。
6. **表级白/黑名单**：`include_tables` / `exclude_tables` 过滤（系统表始终排除）。

### 安全治理与可观测性
- **数据面鉴权（`authn`）**：支持每服务独立 `X-Api-Key`（SHA-256 存储，`/rotate-key` 无重启热轮换）、内置短期 HS256 JWT（`/token`），或外部 IdP JWKS（`RS256`/`ES256`，支持 RFC 9728 `/.well-known/oauth-protected-resource/mcp/{name}` 发现）。
- **SSRF 防护**：可选 `--host-allowlist`（CIDR/IP/域名/子域名），覆盖 `spec_url` 重定向、`base_url`、OAuth2 `token_url` 与数据库主机，并校验 DNS 解析后的全部 IP；运行时请求禁用重定向与环境代理。
- **工具投毒漂移检测**：`PUT /services/{name}` 与 `POST /services/{name}/refresh` 返回结构化 `tool_changes` 变更摘要，并在工具描述变化时给出显式告警。
- **调用日志与持久化**：每服务内置内存环形日志（**最近 200 条**）及 p50/p95 耗时与成功率统计；支持原子文件存储（`FileStore`）或 PostgreSQL 存储（`PgStore`，空表时自动一次性迁移本地 JSON）。

---

## CLI 参数与环境变量

### 服务端（`openapi-mcp-hub` / `python -m openapi_mcp_hub`）

| CLI 参数 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--host` | `OPENAPI_MCP_HUB_HOST` | `0.0.0.0` | 监听地址 |
| `--port` | `OPENAPI_MCP_HUB_PORT` | `20033` | 监听端口 |
| `--data-dir` | `OPENAPI_MCP_HUB_DATA_DIR` | `./data` | `FileStore` 数据目录 |
| `--database-url` | `OPENAPI_MCP_HUB_DATABASE_URL` | *(空)* | 启用 `PgStore` 的 PostgreSQL DSN |
| `--host-allowlist` | `OPENAPI_MCP_HUB_HOST_ALLOWLIST` | *(不限制)* | 逗号分隔的主机/CIDR 白名单 |
| `--advertise-limit` | `OPENAPI_MCP_HUB_ADVERTISE_LIMIT` | `50` | `tools/list` 最大返回工具数（`0` 不限制） |
| `--docs` | `OPENAPI_MCP_HUB_DOCS` | 关闭 | 启用 FastAPI `/docs` 与 `/openapi.json` |
| `--log-level` | — | `info` | 日志级别（`critical` ~ `trace`） |
| `--print-config` | — | — | 打印脱敏后的生效配置并退出 |
| `--version` | — | — | 打印版本号（`0.6.1`）并退出 |

其他环境变量：
- `OPENAPI_MCP_HUB_ADMIN_TOKEN`：`/services/*` 管理接口的 Bearer Token（必填）。
- `OPENAPI_MCP_HUB_JWT_SECRET`：内置 HS256 JWT 签发与校验密钥。
- `OPENAPI_MCP_HUB_DEMO=1` / `OPENAPI_MCP_HUB_DEMO_API_URL`：自动注册演示服务 `petstore`。

### stdio 桥接器（`openapi-mcp-hub bridge`）
- `--url` *(必填)*：目标 `/mcp/{name}` 端点地址。
- `--header K=V` *(可重复)*：透传请求头（如 `X-Api-Key=psk-...`）。
- `--timeout` *(默认 `60.0`)*：单次请求超时时间（秒）。

---

## 管理 API 速查

所有 `/services/*` 接口均需携带 `Authorization: Bearer <OPENAPI_MCP_HUB_ADMIN_TOKEN>`。

| 方法与路径 | 说明 |
| --- | --- |
| `POST /services` / `POST /services/preview` | 注册 REST 或 DB 服务 / 干跑预览（支持 `sample_response` 验证模板） |
| `GET /services` / `GET /services/{name}` | 列出已注册服务 / 查看服务详情与工具注解 |
| `GET /services/{name}/tools` | 获取完整工具定义、输入 Schema 与响应模板 |
| `GET /services/{name}/health` | 探测上游 API（`HEAD`/`GET`）或数据库（`SELECT 1`）与凭据环境变量 |
| `GET /services/{name}/calls?limit=50` | 查看最近调用记录（内存保留最近 200 条/服务） |
| `GET /services/{name}/stats` | 调用总量、成功率、p50/p95 延迟与热门工具统计 |
| `PUT /services/{name}` / `POST /services/{name}/refresh` | 更新配置或重拉 `spec_url`，返回 `tool_changes` 变更对比 |
| `POST /services/{name}/rotate-key` / `POST /services/{name}/token` | 热轮换静态 `X-Api-Key` / 签发短期 HS256 JWT |
| `DELETE /services/{name}` | 卸载 MCP 路由并删除服务 |

---

## 内置 Web 控制台

单文件零构建管理界面，默认挂载在 `/`：

| 服务列表 | 服务详情与调用日志 |
| --- | --- |
| ![服务列表](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-list.png) | ![服务详情](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-detail.png) |

| 注册 REST API | 注册数据库 |
| --- | --- |
| ![注册 REST](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-register-rest.png) | ![注册数据库](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-register-db.png) |

---

## 开发、测试与文档

```bash
pip install -e ".[dev]"
pytest tests/ -q
make lint   # ruff 检查
```

- **当前版本**：`v0.6.1`（渐进式 BM25 工具发现、内置 `stdio` 桥接器、PostgreSQL & MySQL 8+ 只读 MCP、JWT/JWKS + RFC 9728、`PgStore`、单文件 Web 控制台），完整变更见 [CHANGELOG.md](CHANGELOG.md)。
- **更多文档**：[English README](README.md) · [详细使用手册 (USAGE.md)](USAGE.md) · [DB→MCP 设计文档](docs/PLAN-DB-MCP.md) · [安全策略](SECURITY.md) · [贡献指南](CONTRIBUTING.md)。
- **许可证**：[MIT License](LICENSE)。
