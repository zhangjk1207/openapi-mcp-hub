"""pg 老内核（PostgreSQL 9.2 系 / GaussDB 9.1）兼容性单测：纯假对象，不需要真实库。

覆盖三处已在审查中确认的兼容坑：
1. 内省主键列序不用 array_position()（pg 9.5+ 才有的函数）
2. WITH（CTE）查询不外包 `SELECT * FROM (...) AS _a2m_sub`（9.2 系不允许 WITH 在括号子查询里）
3. CTE 走服务端游标取行，仍严格带上限（多取 1 行判定 truncated）
"""

import asyncio
from typing import Any

import pytest

from openapi_mcp_hub.db import DbExecutor, _introspect_pg, _validate_readonly_sql
from openapi_mcp_hub.models import DbSourceConfig, ToolDef


class FakeCursor:
    def __init__(self, conn: "FakeConn") -> None:
        self._conn = conn

    async def __aenter__(self) -> "FakeCursor":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    async def fetch(self, n: int) -> list[dict[str, Any]]:
        self._conn.cursor_fetches.append(n)
        return self._conn.rows[:n]


class FakeTx:
    def __init__(self, conn: "FakeConn", readonly: bool) -> None:
        self._conn = conn
        self._readonly = readonly

    async def __aenter__(self) -> "FakeTx":
        self._conn.tx_readonly.append(self._readonly)
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class FakeConn:
    """asyncpg Connection 的最小替身：记录抓到的 SQL 与取行方式。"""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.fetched: list[str] = []
        self.cursor_sqls: list[str] = []
        self.cursor_fetches: list[int] = []
        self.tx_readonly: list[bool] = []

    def transaction(self, readonly: bool = False) -> FakeTx:
        return FakeTx(self, readonly)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.fetched.append(sql)
        return self.rows

    def cursor(self, sql: str, *args: Any) -> FakeCursor:
        self.cursor_sqls.append(sql)
        return FakeCursor(self)


class FakeAcquire:
    def __init__(self, conn: FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakeConn:
        return self._conn

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class FakePool:
    def __init__(self, conn: FakeConn) -> None:
        self.conn = conn

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.conn)


def _executor(dialect_dsn: str, max_rows: int = 3) -> DbExecutor:
    cfg = DbSourceConfig(url_env="OMH_TEST_DB_URL", schema="public", max_rows=max_rows)
    ex = DbExecutor(cfg, dialect_dsn)
    return ex


def _query_tool() -> ToolDef:
    return ToolDef(
        name="query",
        description="q",
        input_schema={"type": "object", "properties": {"sql": {"type": "string"}}},
        db_action="query",
    )


def _run_query(sql: str, dsn: str = "postgresql://u:p@h:5432/db", rows=None):
    ex = _executor(dsn)
    conn = FakeConn(rows if rows is not None else [{"v": 1}] * 5)
    ex._pool = FakePool(conn)
    res = asyncio.run(ex.invoke(_query_tool(), {"sql": sql}))
    return res, conn


# --------------------------------------------------------------- 1. 内省主键

def test_introspect_pk_avoids_array_position():
    """pg 9.2 没有 array_position()，主键列序必须用 generate_subscripts 取下标。"""
    conn = FakeConn()
    # 第一次 fetch 返回表清单，后两次（列、主键）返回空
    async def fake_fetch(sql: str, *args: Any) -> list[dict[str, Any]]:
        conn.fetched.append(sql)
        if "relkind" in sql:
            return [
                {
                    "name": "t1",
                    "kind": "table",
                    "comment": "",
                    "est_rows": 1,
                }
            ]
        return []

    conn.fetch = fake_fetch  # type: ignore[method-assign]
    asyncio.run(_introspect_pg(FakePool(conn), "public"))

    pk_sql = next(s for s in conn.fetched if "indisprimary" in s)
    assert "array_position" not in pk_sql
    assert "generate_subscripts(i.indkey, 1)" in pk_sql
    assert "ORDER BY k.pos" in pk_sql


# ----------------------------------------------------------- 2/3. WITH 与行数上限

def test_with_on_pg_not_wrapped_and_capped_by_cursor():
    sql = _validate_readonly_sql("WITH c AS (SELECT 1 AS v) SELECT * FROM c")
    res, conn = _run_query(sql)
    assert res.ok
    # 没被塞进括号子查询
    assert not conn.fetched
    assert conn.cursor_sqls == [sql]
    # 游标取 max_rows+1 行判定截断
    assert conn.cursor_fetches == [4]
    assert conn.tx_readonly == [True]
    assert res.payload["truncated"] is True
    assert res.payload["row_count"] == 3


def test_with_in_parens_on_pg_goes_through_cursor():
    """首 token 是 "(WITH ..." 时同样不该外包子查询。"""
    sql = _validate_readonly_sql("(WITH c AS (SELECT 1 AS v) SELECT * FROM c)")
    _, conn = _run_query(sql)
    assert not conn.fetched
    assert len(conn.cursor_sqls) == 1


def test_plain_select_on_pg_still_wrapped():
    sql = _validate_readonly_sql("SELECT 1 AS v")
    _, conn = _run_query(sql)
    assert conn.cursor_sqls == []
    assert conn.fetched == [f"SELECT * FROM ({sql}) AS _a2m_sub LIMIT 4"]


def test_explain_not_wrapped():
    sql = _validate_readonly_sql("EXPLAIN SELECT 1 AS v")
    _, conn = _run_query(sql)
    assert conn.fetched == [sql]
    assert conn.cursor_sqls == []


def test_with_on_mysql_still_wrapped():
    """MySQL 8 允许 WITH 出现在派生表里，保持原有外包 LIMIT 行为。"""
    sql = _validate_readonly_sql("WITH c AS (SELECT 1 AS v) SELECT * FROM c")
    ex = _executor("mysql://u:p@h:3306/db")
    seen: list[str] = []

    async def fake_query_mysql(s: str) -> list[Any]:
        seen.append(s)
        return [{"v": 1}] * 5

    ex._query_mysql = fake_query_mysql  # type: ignore[method-assign]
    ex._pool = FakePool(FakeConn())
    res = asyncio.run(ex.invoke(_query_tool(), {"sql": sql}))
    assert res.ok
    assert seen == [f"SELECT * FROM ({sql}) AS _a2m_sub LIMIT 4"]


@pytest.mark.parametrize("head_sql", ["SELECT 1", "with c as (select 1) select * from c"])
def test_readonly_head_whitelist_still_allows_select_and_with(head_sql):
    assert _validate_readonly_sql(head_sql)
