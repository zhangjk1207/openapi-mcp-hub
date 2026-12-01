# openapi-mcp-hub

[![CI](https://github.com/zhangjk1207/openapi-mcp-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangjk1207/openapi-mcp-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![README-中文](https://img.shields.io/badge/README-%E4%B8%AD%E6%96%87-red.svg)](README.zh-CN.md)

Turn any **OpenAPI 3.0 / 3.1 or Swagger 2.0 spec** — or a live **PostgreSQL / MySQL 8+ database** — into production-ready **MCP endpoints**. One process. One port. Zero code.

<!-- mcp-name: io.github.zhangjk1207/openapi-mcp-hub -->

<p align="center">
  <img src="https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/demo.gif" alt="openapi-mcp-hub demo" width="840" />
</p>

---

## Why openapi-mcp-hub

Instead of maintaining a separate MCP server process for every internal API and database, run a single stateless gateway that mounts each service at `/mcp/{name}` and keeps credentials, SSRF boundaries, and tool schemas under one control plane:

```mermaid
flowchart LR
  Clients["MCP Clients<br/>(Claude Code, Cursor, Codex, stdio bridge)"]
  Hub["openapi-mcp-hub (:20033)<br/>/mcp/{name} · /services · Web Console"]
  Store[("FileStore or PgStore")]
  APIs["Upstream REST APIs<br/>(OpenAPI 3.0/3.1 · Swagger 2.0)"]
  DBs[("PostgreSQL / MySQL 8+<br/>(6-Layer Read-Only)")]

  Clients -->|"Streamable HTTP / SSE / X-Api-Key or JWT"| Hub
  Hub --> Store
  Hub -->|"Auth Injection + SSRF Guard"| APIs
  Hub -->|"list_tables · describe_table · query"| DBs
```

---

## Quick Start

### Option 1: 60-Second Docker Compose Demo

Starts the gateway, PostgreSQL 16 (`PgStore`), a mock Petstore API, and auto-registers `/mcp/petstore`:

```bash
git clone https://github.com/zhangjk1207/openapi-mcp-hub.git
cd openapi-mcp-hub
docker compose up -d
```

- **Web Console**: `http://localhost:20033` (admin token: `demo-admin-token`)
- **Pre-registered MCP Endpoint**: `http://localhost:20033/mcp/petstore` (`X-Api-Key: psk-demo-petstore-key`)

### Option 2: Install via `pip` / `uvx`

```bash
pip install openapi-mcp-hub
# or run without installing:
uvx openapi-mcp-hub

OPENAPI_MCP_HUB_ADMIN_TOKEN=change-me openapi-mcp-hub
```

### Option 3: Standalone Docker Container

```bash
docker run -d --name openapi-mcp-hub -p 20033:20033 \
  -e OPENAPI_MCP_HUB_ADMIN_TOKEN=change-me \
  -v "$PWD/data:/app/data" \
  ghcr.io/zhangjk1207/openapi-mcp-hub:latest
```

---

## Connect Your MCP Client

| Client | Transport | Configuration |
| --- | --- | --- |
| **Claude Code** | Streamable HTTP | `claude mcp add --transport http petstore http://localhost:20033/mcp/petstore --header "X-Api-Key: psk-demo-petstore-key"` |
| **Cursor / Windsurf / Cline** | Streamable HTTP | URL `http://localhost:20033/mcp/petstore` + header `X-Api-Key: psk-...` |
| **Legacy SSE Clients** | SSE | `GET /mcp/{name}/sse` + `POST /mcp/{name}/message?session_id=...` |
| **stdio-only Clients** | Built-in `bridge` | `openapi-mcp-hub bridge --url http://localhost:20033/mcp/petstore --header X-Api-Key=psk-...` |

Example `mcpServers` JSON (using the built-in stdio bridge):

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

## Key Capabilities

### OpenAPI → MCP
- **Multi-spec ingestion**: OpenAPI 3.0, OpenAPI 3.1, and Swagger 2.0 (auto-normalized to OAS 3.0) via inline `spec`, raw JSON/YAML `spec_text`, or `spec_url` (manual 5-hop redirect checks against SSRF allowlist; 10 MiB spec limit, max `$ref` depth 64).
- **Agent-friendly tool generation**:
  - Automatic `ToolAnnotations` inference (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
  - Description & schema compaction (strips HTML/Markdown noise, caps tool descriptions at 320 chars and field descriptions at 160 chars).
  - Strict `jsonschema` input validation & schema default hydration.
  - **Progressive discovery**: When a service exposes `>= 8` tools (or exceeds `--advertise-limit`, default `50`), injects a zero-dependency BM25 `search_tools` tool (supporting ASCII + CJK bigrams) to keep client context compact.
- **Upstream auth & response templates**: Supports `bearer`, `api_key` (header/query), `basic`, and `oauth2` client credentials (cached with 60s early refresh & 401 retry) via env-var indirection — secrets are never stored in disk/DB. Optional `{{response.a.b || fallback}}` response templates.

### Database → MCP (PostgreSQL & MySQL 8+)
Register a live database with `db.url_env` (pointing to a `postgresql://` or `mysql://` DSN env var) to expose 3 read-only tools (`list_tables`, `describe_table`, `query`) protected by **6 layers of read-only enforcement**:

1. **Lexical SQL whitelist**: Allows only single `SELECT` / `WITH` / `EXPLAIN` statements; rejects `EXPLAIN ANALYZE`, comments (`--`, `/* */`), and multi-statement `;`.
2. **Server-side `READ ONLY` transactions**: PostgreSQL `readonly=True` transaction / MySQL `START TRANSACTION READ ONLY` with `ROLLBACK`.
3. **Outer row cap**: Wraps queries with `LIMIT {max_rows + 1}` (default `max_rows=200`) and reports `truncated`.
4. **Statement timeout**: PostgreSQL `statement_timeout` / MySQL `max_execution_time` (default `15.0s`).
5. **Isolated connection pool**: Per-service pool (`min=1, max=5`).
6. **Table allow/deny globs**: `include_tables` / `exclude_tables` enforced at introspection and `describe_table` (system schemas always excluded).

### Security & Governance
- **Data-plane auth (`authn`)**: Static per-service `X-Api-Key` (stored as SHA-256, hot-rotatable via `/rotate-key`), built-in short-lived HS256 JWT (`/token`), or external IdP JWKS (`RS256`/`ES256`, RFC 9728 `/.well-known/oauth-protected-resource/mcp/{name}` discovery).
- **SSRF protection**: Optional `--host-allowlist` (CIDR/IP/domain/subdomain) enforced on `spec_url` redirects, `base_url`, OAuth2 `token_url`, and DB hosts with DNS resolution checks; runtime HTTP clients disable redirects and proxy env vars.
- **Tool-poisoning drift detection**: `PUT /services/{name}` and `POST /services/{name}/refresh` return structured `tool_changes` diffs and warn whenever tool descriptions change.
- **Observability & persistence**: In-memory ring call log (**last 200 calls/service**), p50/p95 latency & error stats, and atomic `FileStore` (`./data`) or `PgStore` (`OPENAPI_MCP_HUB_DATABASE_URL`, with automatic one-time migration from JSON files).

---

## CLI & Environment Reference

### Server CLI (`openapi-mcp-hub` / `python -m openapi_mcp_hub`)

| Flag | Environment Variable | Default | Description |
| --- | --- | --- | --- |
| `--host` | `OPENAPI_MCP_HUB_HOST` | `0.0.0.0` | Listen address |
| `--port` | `OPENAPI_MCP_HUB_PORT` | `20033` | Listen port |
| `--data-dir` | `OPENAPI_MCP_HUB_DATA_DIR` | `./data` | `FileStore` directory |
| `--database-url` | `OPENAPI_MCP_HUB_DATABASE_URL` | *(unset)* | PostgreSQL DSN for `PgStore` |
| `--host-allowlist` | `OPENAPI_MCP_HUB_HOST_ALLOWLIST` | *(unrestricted)* | Comma-separated host/CIDR allowlist |
| `--advertise-limit` | `OPENAPI_MCP_HUB_ADVERTISE_LIMIT` | `50` | Max tools in `tools/list` (`0` = unlimited) |
| `--docs` | `OPENAPI_MCP_HUB_DOCS` | off | Enable FastAPI `/docs` and `/openapi.json` |
| `--log-level` | — | `info` | `critical` / `error` / `warning` / `info` / `debug` / `trace` |
| `--print-config` | — | — | Print effective config (masked) and exit |
| `--version` | — | — | Print version (`0.6.1`) and exit |

Additional environment variables:
- `OPENAPI_MCP_HUB_ADMIN_TOKEN`: Required Bearer token for `/services/*` admin APIs.
- `OPENAPI_MCP_HUB_JWT_SECRET`: Secret for built-in HS256 JWT issuance & verification.
- `OPENAPI_MCP_HUB_DEMO=1` / `OPENAPI_MCP_HUB_DEMO_API_URL`: Auto-registers the demo `petstore` service.

### stdio Bridge CLI (`openapi-mcp-hub bridge`)
- `--url` *(required)*: Target `/mcp/{name}` endpoint.
- `--header K=V` *(repeatable)*: Custom request header (e.g., `X-Api-Key=psk-...`).
- `--timeout` *(default `60.0`)*: Per-request timeout in seconds.

---

## Admin API Quick Reference

All `/services/*` endpoints require `Authorization: Bearer <OPENAPI_MCP_HUB_ADMIN_TOKEN>`.

| Method & Path | Description |
| --- | --- |
| `POST /services` / `POST /services/preview` | Register a REST or DB service / dry-run preview (with optional `sample_response`) |
| `GET /services` / `GET /services/{name}` | List services / inspect service metadata and tool annotations |
| `GET /services/{name}/tools` | Full generated tool schemas, templates, and annotations |
| `GET /services/{name}/health` | Probe upstream API (`HEAD`/`GET`) or DB (`SELECT 1`) + auth env check |
| `GET /services/{name}/calls?limit=50` | Recent call log (up to 200 in-memory entries per service) |
| `GET /services/{name}/stats` | Call counts, success rate, p50/p95 latency, top tools |
| `PUT /services/{name}` / `POST /services/{name}/refresh` | Replace config or re-fetch `spec_url` with `tool_changes` drift diff |
| `POST /services/{name}/rotate-key` / `POST /services/{name}/token` | Hot-rotate static `X-Api-Key` / issue short-lived HS256 JWT |
| `DELETE /services/{name}` | Unmount MCP route and delete service |

---

## Built-in Web Console

Single-file zero-build admin UI served at `/`:

| Service List | Service Detail & Call Log |
| --- | --- |
| ![Console List](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-list.png) | ![Console Detail](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-detail.png) |

| Register REST API | Register Database |
| --- | --- |
| ![Register REST](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-register-rest.png) | ![Register DB](https://raw.githubusercontent.com/zhangjk1207/openapi-mcp-hub/main/docs/screenshots/console-register-db.png) |

---

## Development & Releases

```bash
pip install -e ".[dev]"
pytest tests/ -q
make lint   # ruff check
```

- **Current release**: `v0.6.1` (Progressive BM25 discovery, built-in `stdio` bridge, PostgreSQL & MySQL 8+ read-only MCP, JWT/JWKS + RFC 9728, `PgStore`, single-file Web Console). See [CHANGELOG.md](CHANGELOG.md) for full history.
- **Additional docs**: [Chinese README](README.zh-CN.md) · [Detailed Usage Guide (Chinese)](USAGE.md) · [DB→MCP Design](docs/PLAN-DB-MCP.md) · [Security Policy](SECURITY.md) · [Contributing](CONTRIBUTING.md).
- **License**: [MIT License](LICENSE).
