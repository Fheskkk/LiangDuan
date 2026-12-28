"""数据库连接池。所有查询返回 dict 行。"""
from psycopg_pool import AsyncConnectionPool
from psycopg.rows import dict_row

from .config import settings

pool: AsyncConnectionPool | None = None


async def open_pool() -> None:
    global pool
    pool = AsyncConnectionPool(settings.database_url, min_size=1, max_size=10, open=False,
                               kwargs={"row_factory": dict_row})
    await pool.open()


async def close_pool() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None


def connection():
    """用法：async with db.connection() as conn: ..."""
    assert pool is not None, "连接池未初始化"
    return pool.connection()


async def one(conn, sql: str, params=()):
    cur = await conn.execute(sql, params)
    return await cur.fetchone()


async def all_(conn, sql: str, params=()):
    cur = await conn.execute(sql, params)
    return await cur.fetchall()


async def init_schema(conn, schema_sql: str) -> None:
    """首次启动时建表。已有表则跳过。"""
    row = await one(conn, "SELECT to_regclass('public.projects') AS t")
    if row and row["t"]:
        return
    await conn.execute(schema_sql)
