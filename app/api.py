"""Web 端 REST。全部需要管理员钥匙，探活除外。"""
import asyncio
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import db, service
from .auth import require_admin
from .config import settings, gen_token, sha256_hex, verify_material_sig
from .events import append_event
from .errors import ApiError, not_found, validation
from .events import list_events
from .service_types import Actor

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])
public = APIRouter(prefix="/api")


# ---------- 模型 ----------
class ProjectIn(BaseModel):
    name: str
    description: str = ""
    repo_url: str | None = None


class DocIn(BaseModel):
    title: str
    kind: str
    body: str = ""
    repo_path: str | None = None


class DocPatch(BaseModel):
    title: str | None = None
    body: str | None = None
    repo_path: str | None = None


class ItemIn(BaseModel):
    project_id: str
    phenomenon: str
    expectation: str
    dont_touch: str = ""
    type: str = "feature"
    material_ids: list[str] = []


class IntentPatch(BaseModel):
    version: int
    phenomenon: str | None = None
    expectation: str | None = None
    dont_touch: str | None = None
    type: str | None = None


class Versioned(BaseModel):
    version: int


class RejectIn(BaseModel):
    version: int
    reason: str = ""


class AnswerIn(BaseModel):
    answer: str


class GrantIn(BaseModel):
    project_id: str
    permission: Literal["read", "write"]


class TokenIn(BaseModel):
    agent_name: str
    name: str
    grants: list[GrantIn] = []


class RuleIn(BaseModel):
    body: str
    enabled: bool = True


class RulePatch(BaseModel):
    body: str | None = None
    enabled: bool | None = None


# ---------- 基础 ----------
@public.get("/health")
async def health():
    return {"ok": True}


@router.get("/me")
async def me(actor: Actor = Depends(require_admin)):
    return {"ok": True, "name": actor.name}


@router.get("/board")
async def board():
    async with db.connection() as conn:
        return await service.board(conn)


# ---------- 项目 ----------
@router.get("/projects")
async def projects_list():
    async with db.connection() as conn:
        return await service.list_projects(conn)


@router.post("/projects", status_code=201)
async def projects_create(body: ProjectIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return await service.create_project(conn, body.name, body.description, body.repo_url, actor)


@router.patch("/projects/{project_id}")
async def projects_update(project_id: str, body: ProjectIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return await service.update_project(conn, project_id, body.name, body.description, body.repo_url, actor)


@router.delete("/projects/{project_id}")
async def projects_archive(project_id: str, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        n = await service.archive_project(conn, project_id, actor)
        return {"ok": True, "revoked_grants": n}


@router.post("/projects/{project_id}/restore")
async def projects_restore(project_id: str, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.restore_project(conn, project_id, actor)
        return {"ok": True}


@router.post("/projects/{project_id}/purge")
async def projects_purge(project_id: str, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.purge_project(conn, project_id, actor, settings.data_dir / "materials")
        return {"ok": True}


# ---------- 文档 ----------
@router.get("/projects/{project_id}/docs")
async def docs_list(project_id: str):
    async with db.connection() as conn:
        return [service._doc_out(d) for d in await service.list_docs(conn, project_id)]


@router.post("/projects/{project_id}/docs", status_code=201)
async def docs_create(project_id: str, body: DocIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return service._doc_out(await service.create_doc(conn, project_id, body.title, body.kind, body.body, body.repo_path, actor))


@router.get("/docs/{doc_id}")
async def docs_get(doc_id: str):
    async with db.connection() as conn:
        return service._doc_out(await service.get_doc(conn, doc_id))


@router.patch("/docs/{doc_id}")
async def docs_update(doc_id: str, body: DocPatch, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return service._doc_out(await service.update_doc(conn, doc_id, body.model_dump(exclude_none=True), actor))


@router.delete("/docs/{doc_id}")
async def docs_delete(doc_id: str, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.delete_doc(conn, doc_id, actor)
        return {"ok": True}


# ---------- 工作项 ----------
@router.get("/work-items")
async def items_list(project: str | None = None, status: str | None = None, limit: int = 200):
    statuses = status.split(",") if status else None
    async with db.connection() as conn:
        return await service.list_items(conn, project, statuses, limit)


@router.post("/work-items", status_code=201)
async def items_create(body: ItemIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return await service.item_summary(conn, await service.create_work_item(
            conn, body.project_id, body.phenomenon, body.expectation, body.dont_touch, body.type,
            {"text": body.phenomenon, "material_ids": body.material_ids}, actor))


@router.get("/work-items/{item_id}")
async def items_detail(item_id: str):
    async with db.connection() as conn:
        return await service.item_detail(conn, item_id)


@router.post("/work-items/{item_id}/edit")
async def items_edit(item_id: str, body: IntentPatch, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        item, _ = await service.edit_intent(conn, item_id, body.version, body.model_dump(exclude={"version"}, exclude_none=True), actor)
        return item


@router.post("/work-items/{item_id}/confirm")
async def items_confirm(item_id: str, body: Versioned, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.confirm_item(conn, item_id, body.version, actor)
        return {"ok": True}


@router.post("/work-items/{item_id}/accept")
async def items_accept(item_id: str, body: Versioned, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.accept_item(conn, item_id, body.version, actor)
        return {"ok": True}


@router.post("/work-items/{item_id}/reject")
async def items_reject(item_id: str, body: RejectIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.reject_item(conn, item_id, body.version, body.reason, actor)
        return {"ok": True}


@router.post("/work-items/{item_id}/cancel")
async def items_cancel(item_id: str, body: RejectIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        await service.cancel_item(conn, item_id, body.version, body.reason, actor)
        return {"ok": True}


@router.post("/questions/{question_id}/answer")
async def questions_answer(question_id: str, body: AnswerIn, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        return await service.answer_question(conn, question_id, body.answer, actor)


# ---------- 附件 ----------
@router.post("/materials", status_code=201)
async def materials_upload(file: UploadFile = File(...), project_id: str = Form(...), actor: Actor = Depends(require_admin)):
    data = await file.read()
    if len(data) > settings.material_max_bytes:
        raise validation(f"附件超过 {settings.material_max_bytes // 1024 // 1024} MB 上限")
    kind = "image" if (file.content_type or "").startswith("image/") else "video" if (file.content_type or "").startswith("video/") else "log" if file.filename.endswith((".log", ".txt")) else "file"
    mid = uuid.uuid4()
    ext = "." + file.filename.rsplit(".", 1)[1] if "." in file.filename else ""
    rel = f"materials/{mid}{ext}"
    path = settings.data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    await file.close()
    await asyncio.to_thread(path.write_bytes, data)
    async with db.connection() as conn:
        row = await db.one(conn, """INSERT INTO materials (id, project_id, kind, filename, mime, size, storage_path, actor_kind, actor_id)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'human', NULL) RETURNING *""",
                           (mid, service.U(project_id), kind, file.filename, file.content_type or "application/octet-stream", len(data), rel))
    return {**row, "url": service._material_url(row)}


@public.get("/files/{material_id}")
async def files_get(material_id: str, exp: int, sig: str):
    if not verify_material_sig(material_id, exp, sig):
        raise ApiError(403, "forbidden", "链接无效或已过期")
    async with db.connection() as conn:
        m = await db.one(conn, "SELECT * FROM materials WHERE id = %s", (service.U(material_id),))
    if not m:
        raise not_found("附件")
    return FileResponse(settings.data_dir / m["storage_path"], media_type=m["mime"], filename=m["filename"])


# ---------- 接入 ----------
@router.get("/access")
async def access():
    async with db.connection() as conn:
        agents = await db.all_(conn, """SELECT a.*, count(t.id) FILTER (WHERE t.revoked_at IS NULL) AS live_tokens
                                        FROM agents a LEFT JOIN tokens t ON t.agent_id = a.id GROUP BY a.id ORDER BY a.created_at""")
        tokens = await db.all_(conn, """SELECT t.id, t.agent_id, a.name AS agent_name, t.name, t.prefix, t.created_at, t.last_used_at, t.revoked_at,
            (SELECT coalesce(json_agg(json_build_object('project_id', g.project_id, 'name', p.name, 'permission', g.permission) ORDER BY p.name), '[]')
               FROM token_grants g JOIN projects p ON p.id = g.project_id WHERE g.token_id = t.id) AS grants
            FROM tokens t JOIN agents a ON a.id = t.agent_id ORDER BY t.created_at""")
        rules = await db.all_(conn, "SELECT * FROM rules ORDER BY created_at")
    return {"endpoint": f"{settings.public_url}/mcp" if settings.public_url else "", "agents": agents, "tokens": tokens, "rules": rules}


@router.post("/tokens", status_code=201)
async def tokens_create(body: TokenIn, actor: Actor = Depends(require_admin)):
    if not body.agent_name.strip() or not body.name.strip():
        raise validation("agent 名和 Token 名不能为空")
    plain = gen_token("ld_agt")
    async with db.connection() as conn, conn.transaction():
        agent = await db.one(conn, "SELECT * FROM agents WHERE name = %s", (body.agent_name.strip(),))
        if not agent:
            agent = await db.one(conn, "INSERT INTO agents (name) VALUES (%s) RETURNING *", (body.agent_name.strip(),))
        row = await db.one(conn, """INSERT INTO tokens (agent_id, name, token_hash, prefix) VALUES (%s, %s, %s, %s) RETURNING *""",
                           (agent["id"], body.name.strip(), sha256_hex(plain), plain[:12]))
        for g in body.grants:
            await service.get_project(conn, g.project_id)
            await conn.execute("INSERT INTO token_grants (token_id, project_id, permission) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                               (row["id"], service.U(g.project_id), g.permission))
        await append_event(conn, "token.issued", None, None, actor, {"agent_name": agent["name"], "grants": len(body.grants)})
    return {**row, "agent_name": agent["name"], "token": plain, "grants": [g.model_dump() for g in body.grants]}


@router.delete("/tokens/{token_id}")
async def tokens_revoke(token_id: str, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        t = await db.one(conn, "SELECT t.*, a.name AS agent_name FROM tokens t JOIN agents a ON a.id = t.agent_id WHERE t.id = %s", (service.U(token_id),))
        if not t:
            raise not_found("Token")
        await conn.execute("UPDATE tokens SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL", (t["id"],))
        await append_event(conn, "token.revoked", None, None, actor, {"agent_name": t["agent_name"]})
    return {"ok": True}


# ---------- 规则 ----------
@router.get("/rules")
async def rules_list():
    async with db.connection() as conn:
        return await db.all_(conn, "SELECT * FROM rules ORDER BY created_at")


@router.post("/rules", status_code=201)
async def rules_create(body: RuleIn, actor: Actor = Depends(require_admin)):
    if not body.body.strip():
        raise validation("规则不能为空")
    async with db.connection() as conn:
        row = await db.one(conn, "INSERT INTO rules (body, enabled) VALUES (%s, %s) RETURNING *", (body.body.strip(), body.enabled))
        await append_event(conn, "rule.created", None, None, actor, {"rule_id": row["id"], "body": row["body"]})
    return row


@router.patch("/rules/{rule_id}")
async def rules_update(rule_id: str, body: RulePatch, actor: Actor = Depends(require_admin)):
    async with db.connection() as conn:
        r = await db.one(conn, "SELECT * FROM rules WHERE id = %s", (service.U(rule_id),))
        if not r:
            raise not_found("规则")
        sets, vals = [], []
        for k in ("body", "enabled"):
            v = getattr(body, k)
            if v is not None:
                sets.append(f"{k} = %s")
                vals.append(v.strip() if k == "body" else v)
        if sets:
            await conn.execute(f"UPDATE rules SET {', '.join(sets)}, updated_at = now() WHERE id = %s", (*vals, r["id"]))
        await append_event(conn, "rule.updated", None, None, actor, {"rule_id": r["id"], "fields": [s.split()[0] for s in sets]})
        return await db.one(conn, "SELECT * FROM rules WHERE id = %s", (r["id"],))


# ---------- 事件与指标 ----------
@router.get("/events")
async def events_list(project: str | None = None, since: int = 0, limit: int = 100, type: str | None = None):
    async with db.connection() as conn:
        return await list_events(conn, service.U(project) if project else None, None, since, type, min(limit, 500))


@router.get("/events/stream")
async def events_stream(request: Request, project: str | None = None):
    pid = service.U(project) if project else None
    try:
        since = int(request.query_params.get("since", "0"))
    except ValueError:
        since = 0

    async def gen():
        nonlocal since
        yield f": connected\n\n"
        while not await request.is_disconnected():
            try:
                async with db.connection() as conn:
                    rows = await db.all_(conn, "SELECT id FROM events WHERE id > %s" + (" AND project_id = %s" if pid else "") + " ORDER BY id LIMIT 200", (since, pid) if pid else (since,))
            except Exception as e:  # 连接池抖动时不断流
                yield f": error {type(e).__name__}\n\n"
                rows = []
            if rows:
                since = rows[-1]["id"]
                yield f"data: {json.dumps({'ids': [r['id'] for r in rows], 'next': since})}\n\n"
            await asyncio.sleep(1.5)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/metrics")
async def metrics(window: int = 7):
    from .metrics import compute
    async with db.connection() as conn:
        return await compute(conn, max(1, min(window, 90)))
