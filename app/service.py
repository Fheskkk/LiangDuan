"""业务逻辑：状态机、事件、序列化。REST 和 MCP 都只调用这里的函数。"""
import time
import uuid

import psycopg.errors
from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation

from . import db
from .config import sign_material
from .errors import ApiError, invalid_state, not_found, validation
from .events import append_event, list_events
from .service_types import Actor

OPEN_STATUSES = ("confirm", "running", "review")
DOC_KINDS = ("overview", "config", "api", "contract", "convention", "decision", "experiment")
ITEM_TYPES = ("bug", "feature", "chore")
PERMISSIONS = ("read", "write")


def U(x):
    """uuid 字符串 → UUID 对象；非法值按不存在处理。"""
    if x is None or x == "":
        return None
    try:
        return uuid.UUID(str(x))
    except ValueError as e:
        raise not_found() from e


def label(project_name: str, number: int) -> str:
    return f"{project_name[:1].upper()}-{number:03d}"


# ---------------- 项目 ----------------
async def get_project(conn, project_id) -> dict:
    row = await db.one(conn, "SELECT * FROM projects WHERE id = %s", (U(project_id),))
    if not row:
        raise not_found("项目")
    return row


async def project_summary(conn, p) -> dict:
    counts = await db.all_(conn, """SELECT status, count(*) AS n FROM work_items
                                    WHERE project_id = %s AND status IN ('confirm','running','review') GROUP BY status""", (p["id"],))
    docs = await db.one(conn, "SELECT count(*) AS n FROM docs WHERE project_id = %s", (p["id"],))
    toks = await db.one(conn, """SELECT count(DISTINCT t.id) AS n FROM tokens t JOIN token_grants g ON g.token_id = t.id
                                 WHERE g.project_id = %s AND t.revoked_at IS NULL""", (p["id"],))
    return {**p, "open": {c["status"]: c["n"] for c in counts}, "docs_count": docs["n"], "tokens": toks["n"]}


async def list_projects(conn) -> list[dict]:
    rows = await db.all_(conn, "SELECT * FROM projects ORDER BY created_at")
    return [await project_summary(conn, p) for p in rows]


async def create_project(conn, name, description, repo_url, actor: Actor) -> dict:
    if not name.strip():
        raise validation("项目名不能为空")
    async with conn.transaction():
        p = await db.one(conn, """INSERT INTO projects (name, description, repo_url) VALUES (%s, %s, %s)
                                  ON CONFLICT (name) DO NOTHING RETURNING *""", (name.strip(), description or "", repo_url or None))
        if not p:
            raise validation("已有同名项目")
        await append_event(conn, "project.created", p["id"], None, actor, {"name": p["name"]})
    return p


async def update_project(conn, project_id, name, description, repo_url, actor: Actor) -> dict:
    async with conn.transaction():
        p = await get_project(conn, project_id)
        await conn.execute("UPDATE projects SET name = %s, description = %s, repo_url = %s WHERE id = %s",
                           (name.strip() or p["name"], description, repo_url or None, p["id"]))
        await append_event(conn, "project.updated", p["id"], None, actor, {"name": name.strip() or p["name"]})
    return await get_project(conn, project_id)


async def archive_project(conn, project_id, actor: Actor) -> int:
    async with conn.transaction():
        p = await get_project(conn, project_id)
        if p["status"] != "active":
            raise invalid_state(p["status"], "归档")
        cur = await conn.execute("DELETE FROM token_grants WHERE project_id = %s", (p["id"],))
        revoked = cur.rowcount if cur.rowcount is not None else 0
        await conn.execute("UPDATE projects SET status = 'archived', archived_at = now() WHERE id = %s", (p["id"],))
        await append_event(conn, "project.archived", p["id"], None, actor, {"name": p["name"], "revoked_grants": revoked})
    return revoked


async def restore_project(conn, project_id, actor: Actor) -> None:
    async with conn.transaction():
        p = await get_project(conn, project_id)
        if p["status"] != "archived":
            raise invalid_state(p["status"], "恢复")
        await conn.execute("UPDATE projects SET status = 'active', archived_at = NULL WHERE id = %s", (p["id"],))
        await append_event(conn, "project.restored", p["id"], None, actor, {"name": p["name"]})


async def purge_project(conn, project_id, actor: Actor, data_dir) -> None:
    async with conn.transaction():
        p = await get_project(conn, project_id)
        if p["status"] != "archived":
            raise invalid_state(p["status"], "彻底删除")
        for m in await db.all_(conn, "SELECT storage_path FROM materials WHERE project_id = %s", (p["id"],)):
            try:
                (data_dir / m["storage_path"]).unlink(missing_ok=True)
            except OSError:
                pass
        ids = [r["id"] for r in await db.all_(conn, "SELECT id FROM work_items WHERE project_id = %s", (p["id"],))]
        for t in ("tasks", "questions", "evidence"):
            for iid in ids:
                await conn.execute(f"DELETE FROM {t} WHERE work_item_id = %s", (iid,))
        await conn.execute("DELETE FROM work_items WHERE project_id = %s", (p["id"],))
        await conn.execute("DELETE FROM docs WHERE project_id = %s", (p["id"],))
        await conn.execute("DELETE FROM materials WHERE project_id = %s", (p["id"],))
        await conn.execute("DELETE FROM token_grants WHERE project_id = %s", (p["id"],))
        await conn.execute("DELETE FROM events WHERE project_id = %s", (p["id"],))
        await conn.execute("DELETE FROM projects WHERE id = %s", (p["id"],))
        await append_event(conn, "project.purged", None, None, actor, {"name": p["name"]})


# ---------------- 文档 ----------------
async def list_docs(conn, project_id) -> list[dict]:
    await get_project(conn, project_id)
    return await db.all_(conn, """SELECT d.*, a.name AS agent_name FROM docs d LEFT JOIN agents a ON a.id = d.actor_id
                                  WHERE d.project_id = %s ORDER BY d.kind, d.title""", (U(project_id),))


def _doc_out(d: dict) -> dict:
    by = "你" if d["actor_kind"] == "human" else (d.get("agent_name") or "agent")
    return {k: d[k] for k in ("id", "project_id", "title", "kind", "body", "repo_path", "created_at", "updated_at")} | {"by": by}


async def get_doc(conn, doc_id) -> dict:
    d = await db.one(conn, """SELECT d.*, a.name AS agent_name FROM docs d LEFT JOIN agents a ON a.id = d.actor_id
                              WHERE d.id = %s""", (U(doc_id),))
    if not d:
        raise not_found("文档")
    return d


async def create_doc(conn, project_id, title, kind, body, repo_path, actor: Actor) -> dict:
    if not title.strip():
        raise validation("标题不能为空")
    if kind not in DOC_KINDS:
        raise validation(f"类型必须是 {', '.join(DOC_KINDS)} 之一")
    async with conn.transaction():
        p = await get_project(conn, project_id)
        if p["status"] != "active":
            raise invalid_state(p["status"], "新建文档")
        try:
            d = await db.one(conn, """INSERT INTO docs (project_id, title, kind, body, repo_path, actor_kind, actor_id)
                                      VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                             (p["id"], title.strip(), kind, body or "", repo_path or None, actor.kind, actor.id))
        except UniqueViolation as e:
            raise validation("这个项目里已有同名文档") from e
        await append_event(conn, "doc.created", p["id"], None, actor, {"doc_id": d["id"], "title": d["title"], "kind": kind, "repo_path": repo_path or None})
    return await get_doc(conn, d["id"])


async def update_doc(conn, doc_id, fields: dict, actor: Actor) -> dict:
    async with conn.transaction():
        d = await get_doc(conn, doc_id)
        changed = {k: v for k, v in fields.items() if k in ("title", "body", "repo_path") and v is not None and v != d[k]}
        if "title" in changed and not changed["title"].strip():
            raise validation("标题不能为空")
        if changed:
            sets = ", ".join(f"{k} = %s" for k in changed)
            await conn.execute(f"UPDATE docs SET {sets}, updated_at = now() WHERE id = %s", (*changed.values(), d["id"]))
            await append_event(conn, "doc.updated", d["project_id"], None, actor, {"doc_id": d["id"], "fields": list(changed)})
    return await get_doc(conn, doc_id)


async def delete_doc(conn, doc_id, actor: Actor) -> None:
    async with conn.transaction():
        d = await get_doc(conn, doc_id)
        await conn.execute("DELETE FROM docs WHERE id = %s", (d["id"],))
        await append_event(conn, "doc.deleted", d["project_id"], None, actor, {"doc_id": d["id"], "title": d["title"]})


# ---------------- 工作项 ----------------
async def get_item(conn, item_id) -> dict:
    row = await db.one(conn, "SELECT * FROM work_items WHERE id = %s", (U(item_id),))
    if not row:
        raise not_found("工作项")
    return row


async def _lock_item(conn, item_id) -> dict:
    row = await db.one(conn, "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (U(item_id),))
    if not row:
        raise not_found("工作项")
    return row


def _check_version(item, version):
    if version is not None and item["version"] != version:
        raise ApiError(409, "version_conflict", "内容已变化，请刷新后重试")


async def create_work_item(conn, project_id, phenomenon, expectation, dont_touch, type_, raw: dict, actor: Actor) -> dict:
    if not (phenomenon or "").strip() or not (expectation or "").strip():
        raise validation("现象和期望不能为空")
    if type_ not in ITEM_TYPES:
        raise validation(f"类型必须是 {', '.join(ITEM_TYPES)} 之一")
    async with conn.transaction():
        p = await get_project(conn, project_id)
        if p["status"] != "active":
            raise invalid_state(p["status"], "创建工作项")
        n = (await db.one(conn, "UPDATE projects SET next_number = next_number + 1 WHERE id = %s RETURNING next_number - 1 AS n", (p["id"],)))["n"]
        item = await db.one(conn, """INSERT INTO work_items (project_id, number, type, status, raw_input, phenomenon, expectation,
                                      dont_touch, actor_kind, actor_id)
                                   VALUES (%s, %s, %s, 'confirm', %s, %s, %s, %s, %s, %s) RETURNING *""",
                            (p["id"], n, type_, Jsonb(raw or {}), phenomenon.strip(), expectation.strip(), dont_touch or "", actor.kind, actor.id))
        for mid in (raw or {}).get("material_ids", []) or []:
            await conn.execute("UPDATE materials SET work_item_id = %s, project_id = %s WHERE id = %s", (item["id"], p["id"], U(mid)))
        await append_event(conn, "intent.created", p["id"], item["id"], actor, {"number": n, "type": type_})
    return item


async def edit_intent(conn, item_id, version, fields: dict, actor: Actor):
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "confirm":
            raise invalid_state(item["status"], "改意图")
        _check_version(item, version)
        changed = {k: v for k, v in fields.items() if k in ("phenomenon", "expectation", "dont_touch", "type") and v is not None and v != item[k]}
        if "type" in changed and changed["type"] not in ITEM_TYPES:
            raise validation("类型不合法")
        if not changed:
            return item, None
        sets = ", ".join(f"{k} = %s" for k in changed)
        await conn.execute(f"UPDATE work_items SET {sets}, version = version + 1, updated_at = now() WHERE id = %s", (*changed.values(), item["id"]))
        eid = await append_event(conn, "intent.edited", item["project_id"], item["id"], actor, {"fields": changed})
    return await get_item(conn, item_id), eid


async def propose_intent(conn, item_id, fields: dict, actor: Actor):
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "confirm":
            raise invalid_state(item["status"], "转写意图")
        changed = {k: v for k, v in fields.items() if k in ("phenomenon", "expectation", "dont_touch", "type") and v is not None and v != item[k]}
        if "type" in changed and changed["type"] not in ITEM_TYPES:
            raise validation("类型不合法")
        if changed:
            sets = ", ".join(f"{k} = %s" for k in changed)
            await conn.execute(f"UPDATE work_items SET {sets}, version = version + 1, updated_at = now() WHERE id = %s", (*changed.values(), item["id"]))
        eid = await append_event(conn, "intent.proposed", item["project_id"], item["id"], actor, {"fields": changed})
    return eid


NOW = "§now§"  # cols 里的占位：写成 SQL 的 now()


async def _transition(conn, item_id, actor: Actor, from_states, new_status, event_type, payload, cols: dict, action, version=None):
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] not in from_states:
            raise invalid_state(item["status"], action)
        _check_version(item, version)
        sets, values = [], []
        for k, v in cols.items():
            if v is NOW or v == NOW:
                sets.append(f"{k} = now()")
            else:
                sets.append(f"{k} = %s")
                values.append(v)
        sets += ["status = %s", "version = version + 1", "updated_at = now()"]
        await conn.execute(f"UPDATE work_items SET {', '.join(sets)} WHERE id = %s", (*values, new_status, item["id"]))
        eid = await append_event(conn, event_type, item["project_id"], item["id"], actor, payload)
    return eid


async def confirm_item(conn, item_id, version, actor: Actor) -> int:
    return await _transition(conn, item_id, actor, ("confirm",), "running", "intent.confirmed", {}, {"confirmed_at": NOW}, "确认意图", version)


async def accept_item(conn, item_id, version, actor: Actor) -> int:
    return await _transition(conn, item_id, actor, ("review",), "accepted", "intent.accepted", {}, {"accepted_at": NOW}, "验收", version)


async def reject_item(conn, item_id, version, reason, actor: Actor) -> int:
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "review":
            raise invalid_state(item["status"], "打回")
        _check_version(item, version)
        reason = (reason or "").strip()
        dont = item["dont_touch"] + (f"\n\n打回原因：{reason}" if reason else "")
        await conn.execute("""UPDATE work_items SET status = 'running', dont_touch = %s, reject_count = reject_count + 1,
                              version = version + 1, updated_at = now() WHERE id = %s""", (dont, item["id"]))
        eid = await append_event(conn, "intent.rejected", item["project_id"], item["id"], actor, {"reason": reason, "written_to_dont_touch": bool(reason)})
    return eid


async def cancel_item(conn, item_id, version, reason, actor: Actor) -> int:
    return await _transition(conn, item_id, actor, OPEN_STATUSES, "cancelled", "intent.cancelled", {"reason": reason or ""}, {"cancelled_at": NOW}, "取消", version)


async def plan_tasks(conn, item_id, titles: list[str], actor: Actor) -> int:
    titles = [t.strip() for t in titles if t and t.strip()]
    if not titles:
        raise validation("至少一个任务")
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "running":
            raise invalid_state(item["status"], "拆任务")
        await conn.execute("DELETE FROM tasks WHERE work_item_id = %s", (item["id"],))
        for seq, title in enumerate(titles, 1):
            await conn.execute("INSERT INTO tasks (work_item_id, seq, title) VALUES (%s, %s, %s)", (item["id"], seq, title))
        eid = await append_event(conn, "task.planned", item["project_id"], item["id"], actor, {"tasks": [{"seq": i, "title": t} for i, t in enumerate(titles, 1)]})
    return eid


async def update_task(conn, item_id, seq, state, note, actor: Actor) -> int:
    if state not in ("todo", "doing", "done", "failed"):
        raise validation("state 必须是 todo / doing / done / failed 之一")
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "running":
            raise invalid_state(item["status"], "更新任务")
        cur = await conn.execute("UPDATE tasks SET state = %s, note = %s, updated_at = now() WHERE work_item_id = %s AND seq = %s", (state, note, item["id"], seq))
        if cur.rowcount == 0:
            raise not_found("任务")
        eid = await append_event(conn, "task.updated", item["project_id"], item["id"], actor, {"seq": seq, "state": state, "note": note})
    return eid


async def ask_question(conn, item_id, body, kind, options, actor: Actor) -> str:
    if not (body or "").strip():
        raise validation("问题不能为空")
    if kind not in ("confirm", "info"):
        raise validation("kind 必须是 confirm 或 info")
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "running":
            raise invalid_state(item["status"], "提问")
        q = await db.one(conn, """INSERT INTO questions (work_item_id, asked_by, kind, body, options) VALUES (%s, %s, %s, %s, %s)
                                  RETURNING id""", (item["id"], actor.id, kind, body.strip(), Jsonb(options) if options else None))
        await conn.execute("UPDATE work_items SET blocked_at = now() WHERE id = %s AND blocked_at IS NULL", (item["id"],))
        await append_event(conn, "question.asked", item["project_id"], item["id"], actor, {"question_id": q["id"], "kind": kind})
    return q["id"]


async def answer_question(conn, question_id, answer, actor: Actor) -> dict:
    answer = (answer or "").strip()
    if not answer:
        raise validation("回答不能为空")
    async with conn.transaction():
        q = await db.one(conn, """SELECT q.*, w.status, w.project_id FROM questions q JOIN work_items w ON w.id = q.work_item_id
                                  WHERE q.id = %s FOR UPDATE OF q""", (U(question_id),))
        if not q:
            raise not_found("提问")
        if q["answered_at"] is not None:
            raise ApiError(409, "invalid_state", "这个提问已经回答过了", {"status": q["status"]})
        await conn.execute("UPDATE questions SET answer = %s, answered_at = now() WHERE id = %s", (answer, q["id"]))
        open_n = (await db.one(conn, "SELECT count(*) AS n FROM questions WHERE work_item_id = %s AND answered_at IS NULL", (q["work_item_id"],)))["n"]
        if open_n == 0:
            await conn.execute("UPDATE work_items SET blocked_at = NULL WHERE id = %s", (q["work_item_id"],))
        await append_event(conn, "question.answered", q["project_id"], q["work_item_id"], actor, {"question_id": q["id"], "answer": answer})
    return {"question_id": q["id"], "work_item_id": q["work_item_id"], "open_questions": open_n}


def _checks_valid(checks) -> list[dict]:
    out = []
    for c in checks or []:
        if not isinstance(c, dict) or not c.get("name") or c.get("status") not in ("pass", "fail", "running", "skipped"):
            raise validation("检查项需要 name 和 status（pass / fail / running / skipped）")
        out.append({"name": str(c["name"]), "status": c["status"], "detail": c.get("detail")})
    return out


async def submit_result(conn, item_id, summary, checks, result_evidence, material_ids, actor: Actor) -> int:
    checks = _checks_valid(checks)
    result_evidence = _checks_valid(result_evidence)
    async with conn.transaction():
        item = await _lock_item(conn, item_id)
        if item["status"] != "running":
            raise invalid_state(item["status"], "提交结果")
        open_n = (await db.one(conn, "SELECT count(*) AS n FROM questions WHERE work_item_id = %s AND answered_at IS NULL", (item["id"],)))["n"]
        if open_n:
            raise ApiError(409, "open_questions", f"还有 {open_n} 个提问没回答，不能提交结果")
        await conn.execute("DELETE FROM evidence WHERE work_item_id = %s AND layer = 'process'", (item["id"],))
        for layer, rows in (("process", checks), ("result", result_evidence)):
            for c in rows:
                await conn.execute("""INSERT INTO evidence (work_item_id, layer, name, status, detail, actor_kind, actor_id)
                                      VALUES (%s, %s, %s, %s, %s, 'agent', %s)""", (item["id"], layer, c["name"], c["status"], c.get("detail"), actor.id))
        for mid in material_ids or []:
            await conn.execute("UPDATE materials SET work_item_id = %s WHERE id = %s", (item["id"], U(mid)))
        await conn.execute("""UPDATE work_items SET status = 'review', submitted_at = now(), version = version + 1, updated_at = now()
                              WHERE id = %s""", (item["id"],))
        eid = await append_event(conn, "intent.submitted", item["project_id"], item["id"], actor,
                                 {"summary": summary or "", "checks": checks, "result_evidence": result_evidence, "material_ids": material_ids or []})
    return eid


# ---------------- 序列化 ----------------
def _material_url(m) -> str:
    exp = int(time.time()) + 600
    return f"/api/files/{m['id']}?exp={exp}&sig={sign_material(m['id'], exp)}"


async def item_summary(conn, item: dict, project_name: str | None = None) -> dict:
    if project_name is None:
        p = await db.one(conn, "SELECT name FROM projects WHERE id = %s", (item["project_id"],))
        project_name = p["name"] if p else "?"
    last = await db.one(conn, """SELECT e.actor_kind, a.name FROM events e LEFT JOIN agents a ON a.id = e.actor_id AND e.actor_kind = 'agent'
                                 WHERE e.work_item_id = %s ORDER BY e.id DESC LIMIT 1""", (item["id"],))
    checks = await db.all_(conn, "SELECT name, status, detail FROM evidence WHERE work_item_id = %s AND layer = 'process' ORDER BY seq", (item["id"],))
    open_n = (await db.one(conn, "SELECT count(*) AS n FROM questions WHERE work_item_id = %s AND answered_at IS NULL", (item["id"],)))["n"]
    tk = await db.one(conn, "SELECT count(*) AS total, count(*) FILTER (WHERE state = 'done') AS done FROM tasks WHERE work_item_id = %s", (item["id"],))
    last_actor = "你" if (last is None or last["actor_kind"] == "human") else (last["name"] or "agent")
    return {**item, "label": label(project_name, item["number"]), "project_name": project_name,
            "last_actor": last_actor, "checks": checks, "open_questions": open_n, "blocked": open_n > 0, "tasks_total": tk["total"], "tasks_done": tk["done"]}


async def list_items(conn, project_id=None, status=None, limit=200) -> list[dict]:
    sql = "SELECT * FROM work_items"
    where, params = [], []
    if project_id:
        where.append("project_id = %s")
        params.append(U(project_id))
    if status:
        where.append("status = ANY(%s)")
        params.append(status if isinstance(status, list) else [status])
    else:
        where.append("status <> 'cancelled'")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC LIMIT %s"
    params.append(limit)
    rows = await db.all_(conn, sql, params)
    names = {p["id"]: p["name"] for p in await db.all_(conn, "SELECT id, name FROM projects")}
    return [await item_summary(conn, r, names.get(r["project_id"])) for r in rows]


async def item_detail(conn, item_id) -> dict:
    item = await get_item(conn, item_id)
    p = await db.one(conn, "SELECT name FROM projects WHERE id = %s", (item["project_id"],))
    out = await item_summary(conn, item, p["name"] if p else None)
    out["tasks"] = await db.all_(conn, "SELECT seq, title, state, note FROM tasks WHERE work_item_id = %s ORDER BY seq", (item["id"],))
    out["questions"] = await db.all_(conn, """SELECT q.id, q.kind, q.body, q.options, q.answer, q.answered_at, q.created_at, a.name AS asked_by
                                              FROM questions q LEFT JOIN agents a ON a.id = q.asked_by WHERE q.work_item_id = %s ORDER BY q.created_at""", (item["id"],))
    out["evidence"] = {
        "process": await db.all_(conn, "SELECT name, status, detail, created_at FROM evidence WHERE work_item_id = %s AND layer = 'process' ORDER BY seq", (item["id"],)),
        "result": await db.all_(conn, "SELECT name, status, detail, created_at FROM evidence WHERE work_item_id = %s AND layer = 'result' ORDER BY seq", (item["id"],)),
    }
    mats = await db.all_(conn, "SELECT * FROM materials WHERE work_item_id = %s ORDER BY created_at", (item["id"],))
    out["materials"] = [{**m, "url": _material_url(m)} for m in mats]
    out["events"] = await list_events(conn, item["project_id"], item["id"], 0, None, 500)
    return out


async def board(conn) -> dict:
    projects = await list_projects(conn)
    items = await list_items(conn)
    return {"projects": projects, "items": items}
