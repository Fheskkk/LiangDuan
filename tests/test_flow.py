import httpx

from conftest import call, new_item, rpc, _token


def test_health_needs_no_key(server):
    assert httpx.get(server + "/api/health").json()["ok"]


def test_api_needs_admin_key(server, client):
    assert httpx.get(server + "/api/board").status_code == 401
    assert client.get("/api/me").json()["ok"]


def test_mcp_needs_token(server):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert httpx.post(server + "/mcp", json=body).status_code == 401
    assert httpx.post(server + "/mcp", json=body, headers={"Authorization": "Bearer ld_agt_bogus"}).status_code == 401


def test_mcp_initialize_and_tools(server, ro_token):
    r = rpc(server, ro_token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"]
    names = [t["name"] for t in rpc(server, ro_token, "tools/list").json()["result"]["tools"]]
    expected = {"list_projects", "get_project_context", "list_work_items", "get_work_item", "list_events", "wait_for_changes",
                "list_docs", "get_doc", "list_rules", "create_work_item", "propose_intent", "plan_tasks", "update_task",
                "ask_question", "submit_result", "create_doc", "update_doc", "upload_material"}
    assert expected == set(names), names


def test_full_loop(client, server, project, rw_token, ro_token):
    item = new_item(client, project, phenomenon="点柱有时候是空的，点第二次才有", expectation="每次都有明细", type="bug")
    assert item["status"] == "confirm" and item["label"] == "简-001"

    ctx = call(server, ro_token, "get_project_context", {"project_id": project["id"]})
    assert ctx["ok"] and len(ctx["data"]["open_items"]) == 1 and ctx["data"]["open_items"][0]["label"] == "简-001"

    denied = call(server, ro_token, "create_work_item", {"project_id": project["id"], "phenomenon": "x", "expectation": "y"})
    assert not denied["ok"] and denied["error"]["code"] == "forbidden"
    hidden = call(server, ro_token, "get_project_context", {"project_id": "00000000-0000-0000-0000-000000000000"})
    assert hidden["error"]["code"] == "not_found"

    r = call(server, rw_token, "propose_intent", {"work_item_id": item["id"], "phenomenon": "月视图点柱后当日明细偶尔空白",
                                                  "expectation": "每次点柱都能看到当天明细", "dont_touch": "不要改柱状图的动画"})
    assert r["ok"] and r["data"]["dont_touch"] == "不要改柱状图的动画"

    r = client.post(f"/api/work-items/{item['id']}/confirm", json={"version": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_conflict"
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert client.post(f"/api/work-items/{item['id']}/confirm", json={"version": d["version"]}).json()["ok"]

    r = call(server, rw_token, "plan_tasks", {"work_item_id": item["id"], "tasks": ["复现并定位", "修复", "回归"]})
    assert r["ok"] and [t["title"] for t in r["data"]] == ["复现并定位", "修复", "回归"]
    assert call(server, rw_token, "update_task", {"work_item_id": item["id"], "seq": 1, "state": "done", "note": "找到了"})["ok"]

    q = call(server, rw_token, "ask_question", {"work_item_id": item["id"], "body": "空数据时显示“无记录”还是保留上次内容？",
                                                "kind": "confirm", "options": [{"label": "显示无记录", "value": "empty"}]})
    assert q["ok"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["blocked"] and d["last_actor"] == "claude-code" and d["questions"][0]["answer"] is None

    r = call(server, rw_token, "submit_result", {"work_item_id": item["id"], "summary": "做完了", "checks": []})
    assert r["error"]["code"] == "open_questions"

    a = client.post(f"/api/questions/{d['questions'][0]['id']}/answer", json={"answer": "empty"}).json()
    assert a["open_questions"] == 0
    assert not client.get(f"/api/work-items/{item['id']}").json()["blocked"]
    assert client.post(f"/api/questions/{d['questions'][0]['id']}/answer", json={"answer": "again"}).status_code == 409

    r = call(server, rw_token, "submit_result", {"work_item_id": item["id"], "summary": "修好了",
                                                 "checks": [{"name": "测试 14/14", "status": "pass"}, {"name": "Lint", "status": "pass"}],
                                                 "result_evidence": [{"name": "截图对比", "status": "pass", "detail": "见附件"}]})
    assert r["ok"] and r["event_id"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["status"] == "review" and [c["name"] for c in d["checks"]] == ["测试 14/14", "Lint"]
    assert d["evidence"]["result"][0]["detail"] == "见附件"

    assert client.post(f"/api/work-items/{item['id']}/reject", json={"version": d["version"], "reason": "动画变卡了"}).json()["ok"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["status"] == "running" and "动画变卡了" in d["dont_touch"] and d["reject_count"] == 1
    assert call(server, rw_token, "submit_result", {"work_item_id": item["id"], "summary": "再修", "checks": [{"name": "测试 15/15", "status": "pass"}]})["ok"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["status"] == "review" and len(d["checks"]) == 1
    assert client.post(f"/api/work-items/{item['id']}/accept", json={"version": d["version"]}).json()["ok"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["status"] == "accepted" and d["events"][-1]["type"] == "intent.accepted"
    assert client.post(f"/api/work-items/{item['id']}/accept", json={"version": d["version"]}).status_code == 409

    m = client.get("/api/metrics").json()
    assert m["wip"]["value"] == 0 and m["rework_rate"]["value"] == 1.0 and m["checks_pass_rate"]["value"] == 1.0
    assert m["cycle_time"]["value"] is not None and m["rules_distilled"]["value"] == 0
    ev = client.get(f"/api/events?project={project['id']}").json()
    assert ev[-1]["type"] == "intent.accepted" and ev[-1]["actor_name"] == "你"
    board = client.get("/api/board").json()
    assert board["projects"][0]["open"] == {} and board["items"][0]["status"] == "accepted"


def test_state_rules_and_cancel(client, server, project, rw_token):
    item = new_item(client, project)
    r = call(server, rw_token, "plan_tasks", {"work_item_id": item["id"], "tasks": ["x"]})
    assert r["error"]["code"] == "invalid_state" and r["error"]["status"] == "confirm"
    assert client.post(f"/api/work-items/{item['id']}/accept", json={"version": item["version"]}).status_code == 409
    assert client.post(f"/api/work-items/{item['id']}/cancel", json={"version": item["version"], "reason": "不做了"}).json()["ok"]
    d = client.get(f"/api/work-items/{item['id']}").json()
    assert d["status"] == "cancelled"
    assert all(i["id"] != item["id"] for i in client.get("/api/board").json()["items"])


def test_agent_created_item_waits_for_human(client, server, project, rw_token):
    r = call(server, rw_token, "create_work_item", {"project_id": project["id"], "phenomenon": "导入重复行", "expectation": "去重", "type": "bug"})
    assert r["ok"] and r["data"]["status"] == "confirm" and r["data"]["label"] == "简-003"
    d = client.get(f"/api/work-items/{r['data']['id']}").json()
    assert d["actor_kind"] == "agent" and d["last_actor"] == "claude-code"
    bad = call(server, rw_token, "submit_result", {"work_item_id": r["data"]["id"], "summary": "x", "checks": [{"name": "t", "status": "weird"}]})
    assert bad["error"]["code"] == "validation"


def test_docs_and_rules(client, server, project, rw_token):
    d = client.post(f"/api/projects/{project['id']}/docs", json={"title": "项目概况", "kind": "overview", "body": "自用记账"}).json()
    assert d["by"] == "你"
    assert client.post(f"/api/projects/{project['id']}/docs", json={"title": "项目概况", "kind": "overview"}).status_code == 422
    r = call(server, rw_token, "create_doc", {"project_id": project["id"], "title": "云同步契约", "kind": "contract", "body": "一机一设备", "repo_path": "sync/CONTRACT.md"})
    assert r["ok"] and r["data"]["by"] == "claude-code"
    r = call(server, rw_token, "update_doc", {"doc_id": r["data"]["id"], "body": "一机一设备，换机走接管"})
    assert r["ok"] and r["data"]["body"].endswith("接管")
    docs = call(server, rw_token, "list_docs", {"project_id": project["id"]})["data"]
    assert {x["title"] for x in docs} == {"项目概况", "云同步契约"}
    ctx = call(server, rw_token, "get_project_context", {"project_id": project["id"]})["data"]
    assert len(ctx["docs"]) == 2
    assert call(server, rw_token, "get_doc", {"doc_id": d["id"]})["data"]["body"] == "自用记账"
    assert client.patch(f"/api/docs/{d['id']}", json={"body": "改了"}).json()["body"] == "改了"
    assert client.delete(f"/api/docs/{d['id']}").json()["ok"]

    rid = client.post("/api/rules", json={"body": "测试文件放在被测模块同目录"}).json()["id"]
    rules = call(server, rw_token, "list_rules", {})["data"]
    assert [x["id"] for x in rules] == [rid]
    assert client.patch(f"/api/rules/{rid}", json={"enabled": False}).json()["enabled"] is False
    assert call(server, rw_token, "list_rules", {})["data"] == []


def test_upload_and_files(client, server, project, rw_token):
    files = {"file": ("shot.png", b"\x89PNG fake", "image/png")}
    m = client.post(f"/api/materials", files=files, data={"project_id": project["id"]}).json()
    assert m["kind"] == "image"
    base = str(client.base_url).rstrip("/")
    r = httpx.get(base + m["url"])
    assert r.status_code == 200 and r.content == b"\x89PNG fake"
    assert httpx.get(base + m["url"].replace("sig=", "sig=x")).status_code == 403

    import base64
    r = call(server, rw_token, "upload_material", {"project_id": project["id"], "filename": "run.log", "mime": "text/plain",
                                                   "content_base64": base64.b64encode(b"ok").decode()})
    assert r["ok"] and r["data"]["kind"] == "log"


def test_events_stream_first_chunk(client, server, project):
    with httpx.stream("GET", server + f"/api/events/stream?project={project['id']}", headers=client.headers, timeout=5) as r:
        assert r.status_code == 200
        chunk = next(r.iter_text())
        assert "connected" in chunk


def test_token_lifecycle_and_project_archive(client, server):
    p = client.post("/api/projects", json={"name": "临时项目"}).json()
    tok = _token(client, "codex", "read", p)
    listed = client.get("/api/access").json()
    t = [x for x in listed["tokens"] if x["agent_name"] == "codex" and any(g["name"] == "临时项目" for g in x["grants"])][0]
    assert "token" not in t and "token_hash" not in t and t["grants"][0]["permission"] == "read"
    assert "ld_admin_" not in str(listed) and tok not in str(listed)
    assert client.delete(f"/api/tokens/{t['id']}").json()["ok"]
    assert rpc(server, tok, "tools/list").status_code == 401

    assert client.delete(f"/api/projects/{p['id']}").json()["revoked_grants"] >= 1
    assert client.post("/api/work-items", json={"project_id": p["id"], "phenomenon": "x", "expectation": "y"}).status_code == 409
    assert client.post(f"/api/projects/{p['id']}/purge").json()["ok"]
    assert all(x["id"] != p["id"] for x in client.get("/api/projects").json())
