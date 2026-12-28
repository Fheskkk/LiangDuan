"""两种钥匙：管理员钥匙（/api）和 agent Token（/mcp）。"""
import hmac
from contextvars import ContextVar

from fastapi import Request
from starlette.responses import JSONResponse

from . import db
from .config import settings, sha256_hex
from .errors import ApiError
from .service_types import HUMAN

current_agent: ContextVar[dict | None] = ContextVar("current_agent", default=None)


def _bearer(headers) -> str | None:
    h = headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else None


async def require_admin(request: Request):
    tok = _bearer(request.headers)
    if not settings.admin_token or not tok or not hmac.compare_digest(tok, settings.admin_token):
        raise ApiError(401, "unauthorized", "需要管理员钥匙")
    return HUMAN


async def load_agent(token: str | None) -> dict | None:
    """Token 原文 → {token_id, agent_id, agent_name, grants:{project_id: permission}}；无效返回 None。"""
    if not token:
        return None
    async with db.connection() as conn:
        row = await db.one(conn, """SELECT t.id AS token_id, t.last_used_at, a.id AS agent_id, a.name AS agent_name
                                    FROM tokens t JOIN agents a ON a.id = t.agent_id
                                    WHERE t.token_hash = %s AND t.revoked_at IS NULL AND a.disabled_at IS NULL""", (sha256_hex(token),))
        if not row:
            return None
        grants = await db.all_(conn, "SELECT project_id, permission FROM token_grants WHERE token_id = %s", (row["token_id"],))
        stale = row["last_used_at"] is None or (row["last_used_at"].timestamp() < __import__("time").time() - 60)
        if stale:
            await conn.execute("UPDATE tokens SET last_used_at = now() WHERE id = %s", (row["token_id"],))
    return {"token_id": row["token_id"], "agent_id": row["agent_id"], "agent_name": row["agent_name"],
            "grants": {str(g["project_id"]): g["permission"] for g in grants}}


class AgentAuthMiddleware:
    """包在 MCP 应用外面：校验 Bearer Token，放进 contextvar。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        auth = headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        agent = await load_agent(token)
        if agent is None:
            resp = JSONResponse({"ok": False, "error": {"code": "unauthorized", "message": "Token 无效、已撤销或 agent 已停用"}}, status_code=401)
            return await resp(scope, receive, send)
        current_agent.set(agent)
        try:
            await self.app(scope, receive, send)
        finally:
            current_agent.set(None)
