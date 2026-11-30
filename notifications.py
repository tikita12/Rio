"""사원별 인앱 알림: 저장·조회·읽음 처리와 마감/지연/산출물/Slack 대기 스캔."""
from datetime import date, datetime

import holiday_service
from auth import connect

CATEGORIES = ("deadline", "delay", "missing_doc", "slack", "activity", "system")
SEVERITIES = ("danger", "warning", "info", "success")
TABS = ("dashboard", "calendar", "tasks", "report", "slack")
LEAD_ROLES = ("admin", "manager")
DEADLINE_BUSINESS_DAYS = 3


def ensure_notification_tables(db_path=None):
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_user_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                target_tab TEXT NOT NULL DEFAULT 'dashboard',
                project_id TEXT DEFAULT '',
                dedupe_key TEXT DEFAULT '',
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS ux_notifications_dedupe
                ON notifications(recipient_user_id, dedupe_key) WHERE dedupe_key <> '';
            CREATE INDEX IF NOT EXISTS ix_notifications_recipient
                ON notifications(recipient_user_id, is_read, id);
            """
        )


def _insert(conn, recipient, category, severity, title, message, target_tab="dashboard", project_id="", dedupe_key=""):
    """새로 넣었으면 id, 같은 (수신자, dedupe_key)가 이미 있으면 None."""
    if category not in CATEGORIES or severity not in SEVERITIES or target_tab not in TABS:
        raise ValueError("알림 분류·심각도·이동 탭 값이 올바르지 않습니다.")
    cur = conn.execute(
        """INSERT OR IGNORE INTO notifications
           (recipient_user_id, category, severity, title, message, target_tab, project_id, dedupe_key, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (recipient, category, severity, title, message, target_tab, project_id or "", dedupe_key or "",
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    return cur.lastrowid if cur.rowcount else None


def create_notification(recipient_user_id, category, severity, title, message, target_tab="dashboard",
                        project_id="", dedupe_key="", db_path=None):
    with connect(db_path) as conn:
        new_id = _insert(conn, recipient_user_id, category, severity, title, message, target_tab, project_id, dedupe_key)
        if new_id is None:
            return None
        return dict(conn.execute("SELECT * FROM notifications WHERE id = ?", (new_id,)).fetchone())


def _recipients(conn):
    """(관리자·매니저 id 목록, 이름 → id 목록). 활성 사원만."""
    leads, by_name = [], {}
    for u in conn.execute("SELECT id, name, role FROM users WHERE is_active = 1 ORDER BY id"):
        by_name.setdefault(u["name"], []).append(u["id"])
        if u["role"] in LEAD_ROLES:
            leads.append(u["id"])
    return leads, by_name


def refresh_notifications(db_path=None):
    """현재 DB를 스캔해 알림을 만든다. 이미 만든 알림은 dedupe_key로 건너뛴다."""
    with connect(db_path) as conn:
        leads, by_name = _recipients(conn)
        projects = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id")}
        missing = [dict(r) for r in conn.execute(
            """SELECT s.* FROM project_stages s JOIN projects p ON p.id = s.project_id
               WHERE p.status != 'complete' AND s.status IN ('progress', 'delayed') AND s.doc_submitted = 0
               ORDER BY s.project_id, s.stage_order""")]
        pending = [dict(r) for r in conn.execute("SELECT * FROM slack_confirmations WHERE status = 'pending' ORDER BY id")]

    def owner(p):
        return by_name.get(p["owner_name"], [])

    def with_leads(p):
        return sorted(set(owner(p)) | set(leads))

    # (수신자 목록, _insert 인자). 급한 것을 나중에 넣어야 목록(최신순) 위에 온다.
    planned = []
    for s in missing:
        p = projects[s["project_id"]]
        planned.append((owner(p), ("missing_doc", "warning", f"산출물 미제출 · {p['id']} {s['stage_name']}",
                        f"{p['name']} '{s['stage_name']}' 단계의 필수 산출물 '{s['doc_name']}'이(가) 아직 제출되지 않았습니다.",
                        "tasks", p["id"], f"doc:{p['id']}:{s['stage_order']}")))
    for c in pending:
        p = projects.get(c["project_id"])
        planned.append((with_leads(p) if p else leads,
                        ("slack", "info", f"Slack 완료 확인 대기 · {c['project_id']} {c['stage_name']}",
                         f"AI가 감지한 변경의 확인 답글이 필요합니다. 근거: {c['ai_reason']}",
                         "slack", c["project_id"], f"slack:{c['id']}")))
    # ponytail: 마감·지연은 (프로젝트, 마감일)당 1회. 매일 다시 알려야 하면 dedupe_key에 날짜를 넣는다.
    today = date.today().isoformat()
    for p in projects.values():
        if p["status"] == "complete":
            continue
        try:
            days = holiday_service.calc_business_days(today, p["due_date"], db_path)["business_days"]
        except (TypeError, ValueError):
            continue
        who = f"{p['name']} · 담당 {p['owner_name']} · 마감 {p['due_date']}"
        if p["due_date"] < today:
            planned.append((with_leads(p), ("deadline", "danger", f"마감 경과 · {p['id']} {p['name']}",
                            who, "calendar", p["id"], f"overdue:{p['id']}:{p['due_date']}")))
        elif days <= DEADLINE_BUSINESS_DAYS:
            left = f"영업일 D-{days}" if days else "남은 영업일 없음"
            planned.append((with_leads(p), ("deadline", "warning", f"마감 임박({left}) · {p['id']} {p['name']}",
                            who, "calendar", p["id"], f"deadline:{p['id']}:{p['due_date']}")))
    for p in projects.values():
        if p["status"] == "delayed":
            planned.append((with_leads(p), ("delay", "danger", f"지연 위험 · {p['id']} {p['name']}",
                            f"{p['name']} 프로젝트가 지연 상태입니다. 담당 {p['owner_name']} · 마감 {p['due_date']}",
                            "dashboard", p["id"], f"delay:{p['id']}:{p['due_date']}")))

    created = dict.fromkeys(("deadline", "delay", "missing_doc", "slack"), 0)
    with connect(db_path) as conn:
        for users, args in planned:
            for uid in users:
                if _insert(conn, uid, *args) is not None:
                    created[args[0]] += 1
    return {"ok": True, "created": sum(created.values()), "by_category": created}


def list_notifications(user_id, unread_only=False, category="all", limit=40, db_path=None):
    """category는 'all' 또는 쉼표로 이은 분류 목록(예: 'deadline,delay')."""
    where, params = ["recipient_user_id = ?"], [user_id]
    if unread_only:
        where.append("is_read = 0")
    if category and category != "all":
        wanted = category.split(",")
        if not set(wanted) <= set(CATEGORIES):
            raise ValueError("알림 분류 값이 올바르지 않습니다.")
        where.append(f"category IN ({','.join('?' * len(wanted))})")
        params += wanted
    cond = " AND ".join(where)
    limit = max(0, min(int(limit), 200))
    with connect(db_path) as conn:
        items = [dict(r) for r in conn.execute(
            f"SELECT * FROM notifications WHERE {cond} ORDER BY id DESC LIMIT ?", (*params, limit))]
        total = conn.execute(f"SELECT COUNT(*) FROM notifications WHERE {cond}", params).fetchone()[0]
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_user_id = ? AND is_read = 0", (user_id,)).fetchone()[0]
        latest = conn.execute(
            "SELECT * FROM notifications WHERE recipient_user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
    return {"items": items, "unread_count": unread, "total_count": total, "latest": dict(latest) if latest else None}


def mark_read(notification_id, user_id, db_path=None):
    """본인 알림만. 없거나 남의 알림이면 False."""
    with connect(db_path) as conn:
        return conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ? AND recipient_user_id = ?",
            (notification_id, user_id)).rowcount > 0


def mark_all_read(user_id, db_path=None):
    with connect(db_path) as conn:
        return conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE recipient_user_id = ? AND is_read = 0", (user_id,)).rowcount


def notify_event(actor_name, project_id, title, message, category="activity", severity="info",
                 target_tab="dashboard", db_path=None):
    """프로젝트 담당자와 관리자·매니저에게 알린다. 만든 건수를 돌려준다."""
    with connect(db_path) as conn:
        leads, by_name = _recipients(conn)
        row = conn.execute("SELECT owner_name FROM projects WHERE id = ?", (project_id,)).fetchone()
        users = sorted(set(leads) | set(by_name.get(row["owner_name"], []) if row else []))
        body = f"{actor_name} · {message}"
        return sum(_insert(conn, uid, category, severity, title, body, target_tab, project_id) is not None for uid in users)
