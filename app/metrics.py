"""八个指标，口径见设计文档 5.2。全部从事件和时间戳算。"""
from datetime import datetime, timedelta, timezone

from . import db


def _ratio(a, b):
    return round(a / b, 3) if b else None


def _rng(col: str, end):
    """时间窗口片段：col >= start [AND col < end]，参数由调用方追加。"""
    return f"AND {col} >= %s" + (f" AND {col} < %s" if end else "")


async def _window(conn, start: datetime, end: datetime | None) -> dict:
    p_end = (end,) if end else ()

    async def n(sql: str, params=()) -> int:
        return (await db.one(conn, sql, params))["n"]

    cycle = (await db.one(conn, f"""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (accepted_at - confirmed_at))) AS v
                                    FROM work_items WHERE confirmed_at IS NOT NULL {_rng('accepted_at', end)}""", (start, *p_end)))["v"]
    rejected = await n(f"SELECT count(*) AS n FROM events WHERE type = 'intent.rejected' {_rng('at', end)}", (start, *p_end))
    accepted = await n(f"SELECT count(*) AS n FROM events WHERE type = 'intent.accepted' {_rng('at', end)}", (start, *p_end))
    checks = await db.one(conn, f"""SELECT count(*) AS n, count(*) FILTER (WHERE status = 'pass') AS pass FROM evidence
                                    WHERE layer = 'process' {_rng('created_at', end)}""", (start, *p_end))
    blocked = await db.one(conn, f"""SELECT coalesce(sum(extract(epoch FROM (coalesce(answered_at, now()) - created_at))), 0) AS s,
                                            count(*) AS n, count(*) FILTER (WHERE kind = 'confirm') AS c
                                     FROM questions WHERE 1 = 1 {_rng('created_at', end)}""", (start, *p_end))
    confirmed = await n(f"SELECT count(*) AS n FROM work_items WHERE confirmed_at IS NOT NULL {_rng('confirmed_at', end)}", (start, *p_end))
    drifted = await n(f"""SELECT count(DISTINCT e.work_item_id) AS n FROM events e JOIN work_items w ON w.id = e.work_item_id
                          WHERE e.type = 'intent.edited' AND e.at < w.confirmed_at {_rng('w.confirmed_at', end)}""", (start, *p_end))
    answered = await db.one(conn, f"""SELECT count(*) AS n, count(*) FILTER (WHERE kind = 'confirm') AS c FROM questions
                                      WHERE answered_at IS NOT NULL {_rng('answered_at', end)}""", (start, *p_end))
    rules = await n(f"SELECT count(*) AS n FROM rules WHERE source_question_id IS NOT NULL {_rng('created_at', end)}", (start, *p_end))
    return {
        "cycle_time": float(cycle) if cycle is not None else None,
        "rework_rate": _ratio(rejected, accepted),
        "checks_pass_rate": _ratio(checks["pass"], checks["n"]),
        "blocked_seconds": float(blocked["s"] or 0),
        "confirm_wait_share": _ratio(blocked["c"], blocked["n"]),
        "confirm_answer_share": _ratio(answered["c"], answered["n"]),
        "drift_rate": _ratio(drifted, confirmed),
        "rules_distilled": rules,
    }


async def compute(conn, days: int = 7) -> dict:
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    cur = await _window(conn, start, None)
    prev = await _window(conn, start - timedelta(days=days), start)
    wip = await db.all_(conn, "SELECT status, count(*) AS n FROM work_items WHERE status IN ('confirm','running','review') GROUP BY status")
    return {
        **{k: {"value": cur[k], "prev": prev[k]} for k in cur},
        "wip": {"value": sum(r["n"] for r in wip), "by_status": {r["status"]: r["n"] for r in wip}},
        "window_days": days,
    }
