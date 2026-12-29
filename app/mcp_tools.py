"""MCP 服务：agent 通过 Bearer Token 调用这里的工具。状态机全部走 service 层。"""
import asyncio
import base64
import uuid
from functools import wraps
from typing import Literal

from mcp.server.fastmcp import FastMCP

from . import db, service
from .auth import current_agent
from .config import settings
from .errors import ApiError, forbidden, not_found, validation
from .events import append_event, latest_event_id, list_events
from .service_types import Actor
from .util import jsonable

INSTRUCTIONS = """两端是一个项目管理平台：你（agent）通过这里的工具读工作项、拆任务、提问、提交结果。
- 工作项状态：confirm（等人确认）→ running（可干活）→ review（等人验收）→ accepted。只有人能确认、验收、打回、取消，这里没有这些工具。
- 开工流程：get_project_context 看全局 → 对 running 的工作项 plan_tasks / update_task → 遇到分叉就 ask_question 然后结束本次运行 → 做完跑测试，用 submit_result 提交，checks 里如实填写测试、Lint 等检查项。
- 有未回答的提问时不能提交结果。你通常是定时启动的：看完、干完、下班即可，不必轮询。
- 项目文档（list_docs / get_doc）里有项目的概况、配置、契约和约定，开工前先看。
- 工具返回 {ok, data, event_id} 或 {ok: false, error: {code, message}}；看到 error.code 按它的字面意思处理，不要盲目重试。"""

mcp = FastMCP("两端", instructions=INSTRUCTIONS, stateless_http=True, json_response=True)


def _actor() -> tuple[Actor, dict]:
    a = current_agent.get()
    if not a:
        raise ApiError(401, "unauthorized", "Token 无效")
    return Actor("agent", a["agent_id"], a["agent_name"]), a


def _perm(agent: dict, project_id, need: str = "read") -> None:
    p = agent["grants"].get(str(project_id))
    if not p:
        raise not_found("项目")
    if need == "write" and p != "write":
        raise forbidden("写入")


def _ok(data, event_id=None):
    return {"ok": True, "data": jsonable(data), "event_id": event_id}


def _fail(e: Exception):
    if isinstance(e, ApiError):
        err = {"code": e.code, "message": e.message, **e.extra}
    else:
        err = {"code": "internal", "message": f"{type(e).__name__}: {e}"}
    return {"ok": False, "error": err}


def tool(fn):
    @mcp.tool(name=fn.__name__, description=fn.__doc__)
    @wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception as e:
            return _fail(e)
    return wrapper


# ---------------- 读取类 ----------------
@tool
async def list_projects() -> dict:
    """列出这把 Token 能访问的项目，以及每个项目里的权限和各状态的工作项数量。"""
    _, agent = _actor()
    async with db.connection() as conn:
        rows = await db.all_(conn, "SELECT * FROM projects ORDER BY created_at")
        out = []
        for p in rows:
            perm = agent["grants"].get(str(p["id"]))
            if not perm:
                continue
            s = await service.project_summary(conn, p)
            out.append({"id": p["id"], "name": p["name"], "description": p["description"], "repo_url": p["repo_url"],
                        "status": p["status"], "permission": perm, "open": s["open"]})
    return _ok(out)


@tool
async def get_project_context(project_id: str) -> dict:
    """一次拿到开工需要的上下文：项目信息、启用的规则、文档索引、未关闭的工作项摘要、最新事件 id。"""
    actor, agent = _actor()
    _perm(agent, project_id)
    async with db.connection() as conn:
        p = await service.get_project(conn, project_id)
        rules = await db.all_(conn, "SELECT id, body FROM rules WHERE enabled ORDER BY created_at")
        docs = [{"id": d["id"], "title": d["title"], "kind": d["kind"], "repo_path": d["repo_path"], "updated_at": d["updated_at"]}
                for d in await service.list_docs(conn, p["id"])]
        items = [{"id": i["id"], "number": i["number"], "label": i["label"], "type": i["type"], "status": i["status"],
                  "last_actor": i["last_actor"], "phenomenon": i["phenomenon"][:80], "blocked": i["blocked"]}
                 for i in await service.list_items(conn, p["id"])]
        return _ok({"project": {"id": p["id"], "name": p["name"], "description": p["description"], "repo_url": p["repo_url"], "status": p["status"]},
                    "rules": rules, "docs": docs, "open_items": items, "last_event_id": await latest_event_id(conn)})


@tool
async def list_work_items(project_id: str, status: str | None = None, limit: int = 50) -> dict:
    """按状态列工作项（confirm / running / review / accepted）。不传 status 列出全部未取消的。"""
    _, agent = _actor()
    _perm(agent, project_id)
    async with db.connection() as conn:
        return _ok(await service.list_items(conn, project_id, [status] if status else None, min(limit, 200)))


@tool
async def get_work_item(work_item_id: str) -> dict:
    """一条工作项的全部内容：现象/期望/不要碰、原文、任务、提问与回答、两层证据、附件、事件时间线。"""
    _, agent = _actor()
    async with db.connection() as conn:
        d = await service.item_detail(conn, work_item_id)
        _perm(agent, d["project_id"])
        return _ok(d)


@tool
async def list_events(project_id: str, work_item_id: str | None = None, since_id: int = 0, type: str | None = None, limit: int = 100) -> dict:
    """按游标拉事件：返回 id 大于 since_id 的事件，用于了解上次运行之后发生了什么。"""
    _, agent = _actor()
    _perm(agent, project_id)
    async with db.connection() as conn:
        rows = await list_events(conn, service.U(project_id), service.U(work_item_id) if work_item_id else None, since_id, type, min(limit, 500))
        return _ok({"events": rows, "next": rows[-1]["id"] if rows else since_id})


@tool
async def wait_for_changes(project_id: str, since_id: int, timeout_s: int = 25) -> dict:
    """长轮询：等到有新事件就返回；超时返回 {timed_out: true}。定时启动的 agent 用不到它。"""
    _, agent = _actor()
    _perm(agent, project_id)
    deadline = asyncio.get_running_loop().time() + min(max(timeout_s, 1), 60)
    while True:
        async with db.connection() as conn:
            rows = await list_events(conn, service.U(project_id), None, since_id, None, 200)
        if rows:
            return _ok({"events": rows, "next": rows[-1]["id"]})
        if asyncio.get_running_loop().time() >= deadline:
            return _ok({"timed_out": True, "next": since_id})
        await asyncio.sleep(1)


@tool
async def list_docs(project_id: str) -> dict:
    """文档索引（不含正文）。"""
    _, agent = _actor()
    _perm(agent, project_id)
    async with db.connection() as conn:
        return _ok([service._doc_out(d) for d in await service.list_docs(conn, project_id)])


@tool
async def get_doc(doc_id: str) -> dict:
    """一篇文档的正文（Markdown）。仓库里也有的内容只给了 repo_path。"""
    _, agent = _actor()
    async with db.connection() as conn:
        d = await service.get_doc(conn, doc_id)
        _perm(agent, d["project_id"])
        return _ok(service._doc_out(d))


@tool
async def list_rules() -> dict:
    """启用的全局提问规则：哪些事不用问，自己定。"""
    _, agent = _actor()
    async with db.connection() as conn:
        return _ok(await db.all_(conn, "SELECT id, body FROM rules WHERE enabled ORDER BY created_at"))


# ---------------- 工作项类 ----------------
@tool
async def create_work_item(project_id: str, phenomenon: str, expectation: str, dont_touch: str = "",
                           type: Literal["bug", "feature", "chore"] = "feature", material_ids: list[str] | None = None) -> dict:
    """建一条工作项。进入 confirm 状态等人确认；agent 不能自己给自己派活后直接开工。
    expectation 可以写 Markdown（标题、列表、表格、代码块），页面会渲染，换行会保留。"""
    actor, agent = _actor()
    _perm(agent, project_id, "write")
    async with db.connection() as conn:
        item = await service.create_work_item(conn, project_id, phenomenon, expectation, dont_touch, type,
                                              {"text": phenomenon, "material_ids": material_ids or []}, actor)
        return _ok(await service.item_summary(conn, item), None)


@tool
async def propose_intent(work_item_id: str, phenomenon: str, expectation: str, dont_touch: str,
                         type: Literal["bug", "feature", "chore"] = "feature") -> dict:
    """把人写的原文转写成规范的三段式（现象 / 期望 / 不要碰）。只在 confirm 状态可用；原文不动。
    三段都可以写 Markdown（# 标题、列表、表格、代码块），页面会渲染，换行会保留，不必为了分段补空行。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        item = await service.get_item(conn, work_item_id)
        _perm(agent, item["project_id"], "write")
        eid = await service.propose_intent(conn, work_item_id, {"phenomenon": phenomenon, "expectation": expectation, "dont_touch": dont_touch, "type": type}, actor)
        return _ok(await service.get_item(conn, work_item_id), eid)


@tool
async def plan_tasks(work_item_id: str, tasks: list[str]) -> dict:
    """整表写入任务列表（再次调用会替换）。只在 running 状态可用。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        item = await service.get_item(conn, work_item_id)
        _perm(agent, item["project_id"], "write")
        eid = await service.plan_tasks(conn, work_item_id, tasks, actor)
        return _ok(await db.all_(conn, "SELECT seq, title, state, note FROM tasks WHERE work_item_id = %s ORDER BY seq", (item["id"],)), eid)


@tool
async def update_task(work_item_id: str, seq: int, state: Literal["todo", "doing", "done", "failed"], note: str | None = None) -> dict:
    """更新一个任务的状态（todo / doing / done / failed），可以附一句说明。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        item = await service.get_item(conn, work_item_id)
        _perm(agent, item["project_id"], "write")
        eid = await service.update_task(conn, work_item_id, seq, state, note, actor)
        return _ok({"seq": seq, "state": state}, eid)


@tool
async def ask_question(work_item_id: str, body: str, kind: Literal["confirm", "info"] = "confirm",
                       options: list[dict] | None = None) -> dict:
    """向人提问。kind=confirm 表示需要对方拍板，info 表示只要一个信息。options 可给 [{label, value}] 让对方点选。
    提问后工作项进入“在等你”，直到对方回答；提问后可以直接结束本次运行。body 可以写 Markdown，换行会保留。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        item = await service.get_item(conn, work_item_id)
        _perm(agent, item["project_id"], "write")
        qid = await service.ask_question(conn, work_item_id, body, kind, options, actor)
        return _ok({"question_id": qid, "work_item_id": item["id"]}, None)


@tool
async def submit_result(work_item_id: str, summary: str, checks: list[dict], result_evidence: list[dict] | None = None,
                        material_ids: list[str] | None = None) -> dict:
    """提交结果，工作项进入 review 等人验收。checks 是你自报的检查项，例如 [{"name": "测试 14/14", "status": "pass"}]，
    status 取 pass / fail / running / skipped，如实填写；平台不重跑。result_evidence 结构相同，用来说明结果层面的证据。
    前提：没有未回答的提问。summary 可以写 Markdown（标题、列表、表格、代码块），页面会渲染，换行会保留。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        item = await service.get_item(conn, work_item_id)
        _perm(agent, item["project_id"], "write")
        eid = await service.submit_result(conn, work_item_id, summary, checks, result_evidence or [], material_ids or [], actor)
        return _ok(await service.item_summary(conn, await service.get_item(conn, work_item_id)), eid)


# ---------------- 文档与附件 ----------------
@tool
async def create_doc(project_id: str, title: str, kind: str, body: str, repo_path: str | None = None) -> dict:
    """新建一篇项目文档。kind 取 overview / config / api / contract / convention / decision / experiment。"""
    actor, agent = _actor()
    _perm(agent, project_id, "write")
    async with db.connection() as conn:
        return _ok(service._doc_out(await service.create_doc(conn, project_id, title, kind, body, repo_path, actor)), None)


@tool
async def update_doc(doc_id: str, title: str | None = None, body: str | None = None, repo_path: str | None = None) -> dict:
    """改一篇文档，至少传一个字段。"""
    actor, agent = _actor()
    async with db.connection() as conn:
        d = await service.get_doc(conn, doc_id)
        _perm(agent, d["project_id"], "write")
        fields = {k: v for k, v in {"title": title, "body": body, "repo_path": repo_path}.items() if v is not None}
        await service.update_doc(conn, doc_id, fields, actor)
        return _ok(service._doc_out(await service.get_doc(conn, doc_id)), None)


@tool
async def upload_material(project_id: str, filename: str, mime: str, content_base64: str,
                          work_item_id: str | None = None, doc_id: str | None = None) -> dict:
    """上传截图、日志等附件（base64，上限 10 MB）。返回材料 id 和下载地址；提交结果时可以用 material_ids 引用。"""
    actor, agent = _actor()
    _perm(agent, project_id, "write")
    try:
        data = base64.b64decode(content_base64, validate=True)
    except Exception as e:
        raise validation("content_base64 不是合法的 base64") from e
    if len(data) > settings.material_max_bytes:
        raise validation(f"附件超过 {settings.material_max_bytes // 1024 // 1024} MB 上限")
    kind = "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "log" if filename.endswith((".log", ".txt")) else "file"
    mid = uuid.uuid4()
    ext = "." + filename.rsplit(".", 1)[1] if "." in filename else ""
    rel = f"materials/{mid}{ext}"
    path = settings.data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(path.write_bytes, data)
    async with db.connection() as conn:
        row = await db.one(conn, """INSERT INTO materials (id, project_id, work_item_id, doc_id, kind, filename, mime, size, storage_path, actor_kind, actor_id)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'agent', %s) RETURNING *""",
                           (mid, service.U(project_id), service.U(work_item_id) if work_item_id else None, service.U(doc_id) if doc_id else None,
                            kind, filename, mime, len(data), rel, actor.id))
    url = f"{settings.public_url}{service._material_url(row)}" if settings.public_url else service._material_url(row)
    return _ok({"id": row["id"], "kind": kind, "size": len(data), "url": url}, None)
