"""事件流：只追加。每次改数据的动作写恰好一条。"""
from psycopg.types.json import Jsonb

from .util import jsonable

from .service_types import Actor


async def append_event(conn, type_: str, project_id, work_item_id, actor: Actor, payload: dict) -> int:
    cur = await conn.execute(
        """INSERT INTO events (project_id, work_item_id, type, actor_kind, actor_id, payload)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (project_id, work_item_id, type_, actor.kind, actor.id, Jsonb(jsonable(payload))),
    )
    return (await cur.fetchone())["id"]


async def list_events(conn, project_id, work_item_id, since_id: int, type_: str | None, limit: int):
    sql = """SELECT e.id, e.project_id, e.work_item_id, e.type, e.actor_kind, e.actor_id, a.name AS actor_name,
                    e.at, e.payload
             FROM events e LEFT JOIN agents a ON a.id = e.actor_id AND e.actor_kind = 'agent'
             WHERE e.id > %s"""
    params: list = [since_id]
    if project_id is not None:
        sql += " AND e.project_id = %s"
        params.append(project_id)
    if work_item_id is not None:
        sql += " AND e.work_item_id = %s"
        params.append(work_item_id)
    if type_:
        sql += " AND e.type = %s"
        params.append(type_)
    sql += " ORDER BY e.id LIMIT %s"
    params.append(limit)
    cur = await conn.execute(sql, params)
    rows = await cur.fetchall()
    for r in rows:
        r["actor_name"] = r["actor_name"] or ("你" if r["actor_kind"] == "human" else "系统")
    return rows


async def latest_event_id(conn) -> int:
    return (await (await conn.execute("SELECT coalesce(max(id), 0) AS id FROM events")).fetchone())["id"]
