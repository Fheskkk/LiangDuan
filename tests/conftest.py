import json
import os
import pathlib
import socket
import threading
import time

import httpx
import psycopg
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# ---- 测试库：内嵌 Postgres（pgserver），每个会话重建 ----
import pgserver  # noqa: E402

_srv = pgserver.get_server(str(ROOT / ".pgdata"))
_URI = _srv.get_uri()
with psycopg.connect(_URI, autocommit=True) as _c:
    _c.execute("DROP DATABASE IF EXISTS liangduan_test")
    _c.execute("CREATE DATABASE liangduan_test")

os.environ["ADMIN_TOKEN"] = "ld_admin_" + "t" * 48
os.environ["DATABASE_URL"] = _URI.replace("/postgres?", "/liangduan_test?")
os.environ["DATA_DIR"] = str(ROOT / ".test_data")
os.environ["PUBLIC_URL"] = ""

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def server():
    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            assert httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=0.5).json()["ok"]
            break
        except Exception:
            time.sleep(0.1)
    else:
        raise RuntimeError("server did not start")
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=5)


@pytest.fixture(scope="session")
def client(server):
    with httpx.Client(base_url=server, headers={"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}, timeout=30) as c:
        yield c


@pytest.fixture(scope="session")
def project(client):
    r = client.post("/api/projects", json={"name": "简记", "description": "自用记账"})
    assert r.status_code == 201, r.text
    return r.json()


def _token(client, agent, perm, project):
    r = client.post("/api/tokens", json={"agent_name": agent, "name": "测试", "grants": [{"project_id": project["id"], "permission": perm}]})
    assert r.status_code == 201, r.text
    return r.json()["token"]


@pytest.fixture(scope="session")
def rw_token(client, project):
    return _token(client, "claude-code", "write", project)


@pytest.fixture(scope="session")
def ro_token(client, project):
    return _token(client, "codex", "read", project)


def rpc(server, token, method, params=None, id_=1):
    return httpx.post(server + "/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                               "Content-Type": "application/json"}, timeout=40)


def call(server, token, name, args):
    r = rpc(server, token, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "error" not in body, body
    res = body["result"]
    assert not res.get("isError"), res
    if res.get("structuredContent") is not None:
        return res["structuredContent"]
    return json.loads(res["content"][0]["text"])


def new_item(client, project, **kw):
    body = {"project_id": project["id"], "phenomenon": "现象", "expectation": "期望", "type": "feature"}
    body.update(kw)
    r = client.post("/api/work-items", json=body)
    assert r.status_code == 201, r.text
    return r.json()
