"""两端 · 应用入口。一个进程：/api（人）、/mcp（agent）、/static（页面）。"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .api import public, router
from .auth import AgentAuthMiddleware
from .errors import ApiError
from .mcp_tools import mcp

BASE = Path(__file__).parent
SCHEMA = BASE.parent / "db" / "schema.sql"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.open_pool()
    async with db.connection() as conn:
        await db.init_schema(conn, SCHEMA.read_text(encoding="utf-8"))
    mcp.settings.streamable_http_path = "/mcp"
    app.mount("/", AgentAuthMiddleware(mcp.streamable_http_app()))
    async with mcp._session_manager.run():
        yield
    await db.close_pool()


app = FastAPI(title="两端", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(public)
app.include_router(router)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(BASE / "static" / "index.html")


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(exc.to_dict(), status_code=exc.status)


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception):
    import logging
    logging.getLogger("liangduan").exception("未处理的错误: %s %s", request.method, request.url.path)
    return JSONResponse({"ok": False, "error": {"code": "internal", "message": f"{type(exc).__name__}: {exc}"}}, status_code=500)
