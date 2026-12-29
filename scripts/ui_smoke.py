"""开发用：起好服务（端口 8765）后跑一遍界面流程，截图到 _shots/。"""
import json, os, sys
import httpx
from playwright.sync_api import sync_playwright
import pgserver, psycopg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
srv = pgserver.get_server(os.path.join(ROOT, ".pgdata"))
with psycopg.connect(srv.get_uri().replace("/postgres?", "/liangduan_ui?"), autocommit=True) as c:
    c.execute("DROP DATABASE IF EXISTS liangduan_ui WITH (FORCE)") if False else None
    c.execute("TRUNCATE events, evidence, questions, tasks, materials, docs, work_items, token_grants, tokens, agents, rules, projects RESTART IDENTITY CASCADE")

BASE = "http://127.0.0.1:8765"; KEY = "ld_admin_uikit_000000000000000000000000"; A = {"Authorization": f"Bearer {KEY}"}
errs = []
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    os.makedirs(os.path.join(ROOT, "_shots"), exist_ok=True); shot = lambda n: pg.screenshot(path=os.path.join(ROOT, "_shots", n))
    pg.goto(BASE); pg.wait_for_timeout(500)
    pg.fill("#unlockKey", KEY); pg.click("#unlockBtn"); pg.wait_for_timeout(800)
    pg.click('[data-view="projects"]'); pg.wait_for_timeout(300)
    pg.fill("#pNewName", "简记"); pg.fill("#pNewDesc", "自用记账 App"); pg.click("#pAddBtn"); pg.wait_for_timeout(600)
    print("project row:", pg.locator("#projectList .prow").count())
    pg.locator("#projectList .pmain").first.click(); pg.wait_for_timeout(400)
    pg.locator('[data-d="new"]').click(); pg.wait_for_timeout(200)
    pg.fill('[data-f="title"]', "项目概况"); pg.fill('[data-f="body"]', "只有我一个用户。\n- 没有登录\n- 记账手感优先"); pg.locator('[data-d="save"]').click(); pg.wait_for_timeout(600)
    print("doc view:", pg.locator(".doc-view").count()); shot("u2-projects.png")
    pg.click('[data-view="board"]'); pg.click("#newIntentBtn"); pg.wait_for_timeout(200)
    pg.fill("#fPhen", "月视图点柱后当日明细偶尔空白"); pg.fill("#fExpect", "每次点柱都能看到当天明细"); pg.fill("#fDont", "不要改柱状图的动画")
    pg.click("#modalSubmit"); pg.wait_for_timeout(800)
    print("drawer open:", "drawer-open" in pg.evaluate("document.body.className"), "| status:", pg.inner_text("#dStatus")); shot("u3-drawer-confirm.png")
    pg.click("#dConfirm"); pg.wait_for_timeout(600); print("after confirm:", pg.inner_text("#dStatus"))
    pg.click("#drawerClose"); pg.wait_for_timeout(300)
    pg.click('[data-view="access"]'); pg.wait_for_timeout(400)
    pg.click("#newTokenBtn"); pg.fill("#tAgent", "claude-code"); pg.fill("#tName", "本机 Claude Code")
    pg.select_option("[data-grant]", "write"); pg.click("#tCreate"); pg.wait_for_timeout(600)
    token = pg.inner_text("#tokenPlain"); print("token prefix:", token[:12]); shot("u4-access.png")
    pg.click("#tokenClose"); pg.fill("#ruleText", "测试文件放在被测模块同目录，不用问放哪"); pg.click("#ruleAdd"); pg.wait_for_timeout(400)
    H = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    def call(name, args):
        r = httpx.post(BASE + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}, headers=H, timeout=30)
        return json.loads(r.json()["result"]["content"][0]["text"])
    proj = httpx.get(BASE + "/api/projects", headers=A).json()[0]
    item = httpx.get(BASE + "/api/board", headers=A).json()["items"][0]
    print("ctx docs:", len(call("get_project_context", {"project_id": proj["id"]})["data"]["docs"]), "| rules:", len(call("list_rules", {})["data"]))
    print("plan:", call("plan_tasks", {"work_item_id": item["id"], "tasks": ["复现并定位", "修复", "回归"]})["ok"])
    call("update_task", {"work_item_id": item["id"], "seq": 1, "state": "done"})
    print("ask:", call("ask_question", {"work_item_id": item["id"], "body": "空数据时显示“无记录”还是保留上次内容？", "kind": "confirm", "options": [{"label": "显示无记录", "value": "empty"}, {"label": "保留上次", "value": "keep"}]})["ok"])
    pg.click('[data-view="board"]'); pg.wait_for_timeout(2500)
    print("blocked badge:", pg.locator(".card .badge.attn", has_text="在等你").count())
    pg.locator(".card").first.click(); pg.wait_for_timeout(600); shot("u5-drawer-question.png")
    pg.locator("[data-opt=empty]").click(); pg.wait_for_timeout(700); print("answered:", pg.locator(".q-box.done").count())
    long_checks = ["smoke 18 页串行评测（18 页 / 30 表）", "同口径指标核验", "失败分类_口径合规（3 路径）", "报告产出（附录文件 + 指标表）", "表格识别准确率与表格召回率", "超长名称：" + "这是一条特别长的检查项名称，" * 6 + "验证单个标签比卡片还宽"]
    # 共 9 项，中间夹一个没通过的：卡片上应只显示 3 项，没通过的排第一，其余 6 项折成「+6」
    checks = [{"name": "测试 14/14", "status": "pass"}, {"name": "Lint", "status": "pass"}] + [{"name": n, "status": "pass"} for n in long_checks[:2]]
    checks += [{"name": "真机冷启动", "status": "fail", "detail": "2.4 秒，超过 2 秒"}] + [{"name": n, "status": "pass"} for n in long_checks[2:]]
    r = call("submit_result", {"work_item_id": item["id"], "summary": "空数据时显示“无记录”，已加测试", "checks": checks, "result_evidence": [{"name": "截图对比", "status": "pass", "detail": "空态显示“无记录”"}]})
    print("submit:", r["ok"]); pg.wait_for_timeout(2500); print("review status:", pg.inner_text("#dStatus")); shot("u6-drawer-review.png")
    pg.click("#dAccept"); pg.wait_for_timeout(700); print("accepted:", pg.inner_text("#dStatus"))
    n_checks = pg.locator(".ev-box").first.locator(".chips .badge").count()
    print("drawer checks:", n_checks)
    if n_checks != len(checks): errs.append("详情页没有显示全部检查项")
    pg.click("#drawerClose"); pg.click('[data-view="metrics"]'); pg.wait_for_timeout(800)
    print("metrics:", pg.locator(".metric").count()); shot("u7-metrics.png")
    pg.click('[data-view="events"]'); pg.wait_for_timeout(600); print("event rows:", pg.locator("#evBody tr").count()); shot("u8-events.png")
    pg.click('[data-view="board"]'); pg.wait_for_timeout(300); shot("u9-board-accepted.png")
    # 检查项名字很长、很多时：标签不能超出卡片，页面不能被撑宽
    overflow = pg.evaluate("""() => { const d = document.documentElement;
      return d.scrollWidth > d.clientWidth || [...document.querySelectorAll('.card')].some(c => [...c.querySelectorAll('.badge')].some(b => b.getBoundingClientRect().right > c.getBoundingClientRect().right + 1)); }""")
    print("board overflow:", overflow)
    if overflow: errs.append("标签超出卡片或页面被撑宽")
    foot = pg.locator(".card .foot").first
    shown = foot.locator(".badge:not(.more)").count()
    folded = foot.locator(".badge.more").inner_text() if foot.locator(".badge.more").count() else ""
    first_is_fail = "bad" in (foot.locator(".badge").first.get_attribute("class") or "")
    print("card checks:", shown, "| folded:", folded, "| failing check shown first:", first_is_fail)
    if (shown, folded, first_is_fail) != (3, "+6", True): errs.append("卡片上检查项的折叠不对")
    print("errors:", errs); b.close()

