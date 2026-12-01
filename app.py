"""RIO AI PM 통합 웹서버.  실행: python app.py  →  http://127.0.0.1:8765"""
import importlib
import base64
import mimetypes
import json
import os
import re
import secrets
import time
import sys
import traceback
import ctypes
from ctypes import wintypes
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

import auth
import holiday_service
import notifications
import folder_api
from auth import connect
from db import STAGE_NAMES, init_db, verify_password

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
COOKIE = "rio_session"
MAX_BODY = 64 * 1024
STATUS_LABEL = {"complete": "완료", "progress": "진행 중", "delayed": "지연", "pending": "대기"}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _protect_slack_secret(value, decrypt=False):
    """Windows 사용자 계정에 묶어 Slack 토큰을 보호한다."""
    if os.name != 'nt':
        raise ApiError(503, 'Slack 토큰 저장에는 Windows가 필요합니다.')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ApiError(500, 'Slack 토큰 보호 처리에 실패했습니다.')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        local_free = ctypes.windll.kernel32.LocalFree
        local_free.argtypes = [ctypes.c_void_p]
        local_free.restype = ctypes.c_void_p
        local_free(target.data)


def _project_member(project, user):
    """HTML의 taskProjectMember와 같은 기준(담당자 또는 참여자)."""
    def match(value):
        if isinstance(value, dict):
            return match(value.get('id')) or match(value.get('name'))
        if value is None or value == '':
            return False
        text = str(value).strip()
        short = re.sub(r'\s+(?:사원|선임|매니저|책임|수석|팀장|대표)(?:\s*\([^)]*\))?$', '', text)
        return text == str(user.get('id')) or user.get('name') in (text, short)
    participants = project.get('participants')
    return match(project.get('owner_name')) or (isinstance(participants, list) and any(map(match, participants)))


def _slack_secret(db_path, token=None):
    with connect(db_path) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS private_settings (name TEXT PRIMARY KEY, value BLOB NOT NULL)')
        if token is not None:
            if token:
                conn.execute('INSERT OR REPLACE INTO private_settings VALUES (?, ?)', ('slack', _protect_slack_secret(token.encode('utf-8'))))
            else:
                conn.execute('DELETE FROM private_settings WHERE name=?', ('slack',))
        row = conn.execute('SELECT value FROM private_settings WHERE name=?', ('slack',)).fetchone()
    return _protect_slack_secret(bytes(row['value']), True).decode('utf-8') if row else ''


def load_slack_agent():
    """slack_agent.py가 아직 없거나 깨져 있어도 서버는 떠야 한다."""
    try:
        return importlib.import_module("slack_agent")
    except Exception as e:  # SyntaxError 포함
        if not (isinstance(e, ModuleNotFoundError) and e.name == "slack_agent"):
            traceback.print_exc()
        return None


# ---------------------------------------------------------------- PMS 데이터

def _projects(conn):
    projects = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id")]
    stages = {}
    for r in conn.execute("SELECT * FROM project_stages ORDER BY project_id, stage_order"):
        stages.setdefault(r["project_id"], []).append(dict(r))
    for p in projects:
        p["stages"] = stages.get(p["id"], [])
        p["d_day"] = _d_day(p["due_date"])
    return projects


def _d_day(due):
    try:
        return (date.fromisoformat(due) - date.today()).days
    except (TypeError, ValueError):
        return None


def _current_stage(p):
    for wanted in ("delayed", "progress", "pending"):
        for s in p["stages"]:
            if s["status"] == wanted:
                return s
    return p["stages"][-1] if p["stages"] else None


def _is_delayed(p):
    return p["status"] != "complete" and (
        p["status"] == "delayed"
        or any(s["status"] == "delayed" for s in p["stages"])
        or (p["d_day"] is not None and p["d_day"] < 0)
    )


def dashboard(db_path):
    with connect(db_path) as conn:
        projects = _projects(conn)
        activities = [dict(r) for r in conn.execute("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 15")]
        owners = [r["name"] for r in conn.execute("SELECT name FROM users WHERE is_active = 1 ORDER BY id")]
        cl = conn.execute("SELECT COALESCE(SUM(done), 0), COUNT(*) FROM checklist_items").fetchone()

    for p in projects:
        try:
            result = holiday_service.calc_business_days(date.today().isoformat(), p['due_date'], db_path)
            p['business_dday'], p['excluded_holidays'] = result['business_days'], result['excluded_holidays']
        except (TypeError, ValueError):
            p['business_dday'], p['excluded_holidays'] = None, []

    summary = {"total": len(projects), "complete": 0, "progress": 0, "delayed": 0}
    for p in projects:
        key = "complete" if p["status"] == "complete" else "delayed" if _is_delayed(p) else "progress"
        summary[key] += 1
    summary["avg_progress"] = round(sum(p["progress"] for p in projects) / len(projects)) if projects else 0

    stage_progress = []
    for name in STAGE_NAMES:
        rows = [s for p in projects for s in p["stages"] if s["stage_name"] == name]
        done = sum(s["status"] == "complete" for s in rows)
        stage_progress.append(
            {"stage_name": name, "done": done, "total": len(rows), "percent": round(done * 100 / len(rows)) if rows else 0}
        )

    active = [p for p in projects if p["status"] != "complete"]
    owners += sorted({p["owner_name"] for p in active} - set(owners))
    workload = [{"name": n, "count": sum(p["owner_name"] == n for p in active)} for n in owners]

    deadlines = []
    for p in active:
        delayed = _is_delayed(p)
        if delayed or (p["d_day"] is not None and p["d_day"] <= 7):
            st = _current_stage(p)
            deadlines.append(
                {"project_id": p["id"], "name": p["name"], "owner_name": p["owner_name"], "due_date": p["due_date"],
                 "d_day": p["d_day"], "stage_name": st["stage_name"] if st else "", "delayed": delayed}
            )
    deadlines.sort(key=lambda d: (not d["delayed"], d["due_date"]))

    return {"today": date.today().isoformat(), "summary": summary, "stage_progress": stage_progress,
            "workload": workload, "deadlines": deadlines, "activities": activities, "projects": projects,
            "checklist": {"done": cl[0], "total": cl[1]}}


def checklists(db_path):
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT c.*, p.name AS project_name, p.owner_name, p.due_date, p.status AS project_status
               FROM checklist_items c JOIN projects p ON p.id = c.project_id ORDER BY c.project_id, c.id"""
        )
        return {"items": [dict(r) for r in rows]}


def toggle_checklist(db_path, item_id, user, done=None):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(db_path) as conn:
        # 먼저 UPDATE해서 쓰기 잠금을 잡아야 동시 클릭이 꼬이지 않는다
        cur = conn.execute(
            "UPDATE checklist_items SET done = COALESCE(?, 1 - done), updated_at = ? WHERE id = ?",
            (None if done is None else int(done), now, item_id),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "체크리스트 항목이 없습니다.")
        item = dict(conn.execute("SELECT * FROM checklist_items WHERE id = ?", (item_id,)).fetchone())
        word = "완료" if item["done"] else "완료 해제"
        conn.execute(
            """INSERT INTO activity_logs (actor_name, project_id, title, description, source, created_at)
               VALUES (?, ?, ?, ?, 'web', ?)""",
            (user["name"], item["project_id"], f"{item['project_id']} {item['stage_name']} 체크리스트 {word}",
             f"{user['name']}님이 \"{item['title']}\" 항목을 {word} 처리했습니다.", now),
        )
    return {"ok": True, "item": item}


def weekly_report(db_path):
    data = dashboard(db_path)
    today = date.today()
    start = today - timedelta(days=6)
    with connect(db_path) as conn:
        week_logs = [dict(r) for r in conn.execute(
            "SELECT * FROM activity_logs WHERE created_at >= ? ORDER BY id DESC", (start.isoformat(),))]

    stages = [s for p in data["projects"] for s in p["stages"]]
    kpi = {k: sum(s["status"] == k for s in stages) for k in ("complete", "progress", "delayed", "pending")}
    kpi["projects"] = data["summary"]["total"]

    completed, in_progress, attention = [], [], []
    for p in data["projects"]:
        label = f"{p['id']} {p['name']}"
        if p["status"] == "complete":
            completed.append(f"{label} - 전체 단계 완료 ({p['owner_name']})")
            continue
        done = [s["stage_name"] for s in p["stages"] if s["status"] == "complete"]
        if done:
            completed.append(f"{label} - {done[-1]} 단계까지 완료")
        st = _current_stage(p)
        stage = st["stage_name"] if st else "-"
        due = "마감 미정" if p["d_day"] is None else (
            f"마감 {-p['d_day']}일 경과" if p["d_day"] < 0 else f"마감 {p['d_day']}일 남음")
        if _is_delayed(p):
            attention.append(f"{label} - {stage} 단계 지연 ({p['owner_name']}, {due})")
        else:
            in_progress.append(f"{label} - {stage} 단계 ({p['owner_name']}, 진행률 {p['progress']}%)")
            if p["d_day"] is not None and p["d_day"] <= 7:
                attention.append(f"{label} - {stage} 단계 마감 임박 ({p['owner_name']}, {due})")

    s = data["summary"]
    summary = (
        f"전체 {s['total']}개 프로젝트 중 완료 {s['complete']}개, 진행 중 {s['progress']}개, 지연 {s['delayed']}개이며 "
        f"평균 진행률은 {s['avg_progress']}%입니다. 체크리스트는 {data['checklist']['total']}건 중 "
        f"{data['checklist']['done']}건이 완료되었고, 최근 7일간 활동 {len(week_logs)}건이 기록되었습니다. "
        f"주의가 필요한 항목은 {len(attention)}건입니다."
    )
    period = f"{start.isoformat()} ~ {today.isoformat()}"
    md = [f"# 주간 보고서 ({period})", "", "## 요약", summary, "", "## 단계 통계",
          f"- 완료 {kpi['complete']} | 진행 중 {kpi['progress']} | 지연 {kpi['delayed']} | 대기 {kpi['pending']} | 총 프로젝트 {kpi['projects']}"]
    for title, items in (("완료된 항목", completed), ("진행 중인 항목", in_progress), ("주의가 필요한 항목", attention),
                         ("최근 7일 활동", [f"{a['created_at'][:16]} {a['title']} ({a['actor_name']})" for a in week_logs])):
        md += ["", f"## {title}"] + ([f"- {i}" for i in items] or ["- 없음"])
    return {"period": period, "kpi": kpi, "completed": completed, "in_progress": in_progress,
            "attention": attention, "summary": summary, "markdown": "\n".join(md) + "\n", "projects": data['projects']}


# ---------------------------------------------------------------- 알림 연결

def _notify(db_path, *args, **kwargs):
    """알림 실패가 이미 저장된 작업을 오류로 보이게 하면 안 된다."""
    try:
        notifications.notify_event(*args, db_path=db_path, **kwargs)
    except Exception:
        traceback.print_exc()


def _notify_reply(db_path, actor, result):
    _notify(db_path, actor, result["project_id"], f"Slack 답글 반영 · {result['project_id']} {result['stage_name']}",
            result["applied_summary"], target_tab="slack",
            severity={"complete": "success", "delayed": "warning"}.get(result["new_status"], "info"))


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    timeout = 30
    server_version = "RioPMS"

    # server.db_path / server.slack / server.scheduler 는 create_server가 채운다

    def do_GET(self):
        self._dispatch("GET")

    def do_OPTIONS(self):
        if not self.path.startswith('/api/folders/') or not self._folder_origin_ok():
            return self._send(403, {'ok': False, 'error': '허용되지 않은 요청입니다.'})
        return self._send(204, b'', headers=[('Access-Control-Allow-Methods', 'GET, POST, OPTIONS'), ('Access-Control-Allow-Headers', 'Content-Type, Authorization')])

    def _folder_origin_ok(self):
        origin = self.headers.get('Origin')
        host = self.headers.get('Host', '').lower()
        return self.client_address[0] == '127.0.0.1' and host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}') and (not origin or origin == 'null' or origin in (f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'))

    def do_POST(self):
        self._dispatch("POST")

    def _send(self, status, body, ctype="application/json; charset=utf-8", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if self.path.startswith('/api/folders/') and self._folder_origin_ok() and self.headers.get('Origin'):
            self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
            self.send_header('Vary', 'Origin')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return None

    def _cookie(self, value, max_age):
        return ("Set-Cookie", f"{COOKIE}={value}; HttpOnly; Path=/; SameSite=Lax; Max-Age={max_age}")

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "잘못된 요청 길이입니다.")
        if not 0 <= length <= (24 * 1024 * 1024 if urlsplit(self.path).path == '/api/folders/shared-data' else MAX_BODY):
            raise ApiError(413, "요청 본문이 너무 큽니다.")
        raw = self.rfile.read(length)
        # 다른 출처의 폼 전송(CSRF) 차단: POST는 JSON 형식만 받는다
        if self.headers.get_content_type() != "application/json":
            raise ApiError(415, "Content-Type은 application/json이어야 합니다.")
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "JSON 형식이 올바르지 않습니다.")
        if not isinstance(data, dict):
            raise ApiError(400, "JSON 객체가 필요합니다.")
        return data

    def _dispatch(self, method):
        try:
            self._route(method, urlsplit(self.path).path)
        except ApiError as e:
            self._send(e.status, {"ok": False, "error": str(e)})
        except auth.DuplicateUserError as e:
            self._send(409, {"ok": False, "error": str(e)})
        except ValueError as e:
            self._send(400, {"ok": False, "error": str(e)})
        except BlockingIOError as e:
            self._send(409, {"ok": False, "error": str(e)})
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception:
            traceback.print_exc()
            self._send(500, {"ok": False, "error": "서버 내부 오류가 발생했습니다."})

    def _route(self, method, path):
        if path.startswith('/api/folders/slack/'):
            if not self._folder_origin_ok():
                raise ApiError(403, '허용되지 않은 요청입니다.')
            user = self._folder_user()[1]
            if user['role'] not in ('admin', 'manager'):
                raise ApiError(403, '권한이 없습니다.')
            return self._slack_proxy(method, path)
        if path.startswith('/api/folders/'):
            if not self._folder_origin_ok(): raise ApiError(403, '허용되지 않은 요청입니다.')
            return self._folders(method, path)
        db = self.server.db_path
        body = self._body() if method == "POST" else {}
        token = self._token()
        user = auth.get_user_by_token(token, db)

        if method == "GET" and path in ("/", "/login"):
            if path == "/" and not user:
                return self._send(302, b"", "text/plain", [("Location", "/login")])
            with open(os.path.join(STATIC_DIR, "index.html" if path == "/" else "login.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")

        if (method, path) == ("POST", "/api/auth/login"):
            result = auth.authenticate(body.get("username"), body.get("password"), db)
            if not result:
                raise ApiError(401, "아이디 또는 비밀번호가 올바르지 않거나 비활성 계정입니다.")
            return self._send(200, {"ok": True, "user": result["user"]},
                              headers=[self._cookie(result["token"], auth.SESSION_HOURS * 3600)])
        if (method, path) == ("POST", "/api/auth/logout"):
            auth.logout(token, db)
            return self._send(200, {"ok": True}, headers=[self._cookie("", 0)])

        if not path.startswith("/api/"):
            raise ApiError(404, "페이지를 찾을 수 없습니다.")
        if not user:
            raise ApiError(401, "로그인이 필요합니다.")

        def need(*roles):
            if user["role"] not in roles:
                raise ApiError(403, "권한이 없습니다.")

        key = (method, path)
        if key == ('GET', '/api/holidays'):
            query = parse_qs(urlsplit(self.path).query)
            year = int(query.get('year', [date.today().year])[0])
            month = int(query['month'][0]) if 'month' in query else None
            if not 1 <= year <= 9999: raise ValueError('연도가 올바르지 않습니다.')
            return self._send(200, {'holidays': holiday_service.list_holidays(year, month, db),
                'status': holiday_service.get_holiday_status(db),
                'month_stats': {f'{year}-{m:02d}': holiday_service.get_month_working_days(year, m, db_path=db) for m in (set([11, 12, month]) if month else range(1, 13))}})
        if key == ('POST', '/api/holidays/sync'):
            need('admin', 'manager')
            return self._send(200, holiday_service.sync_holidays(body.get('year', date.today().year), body.get('api_key'), db))
        if key == ("GET", "/api/auth/me"):
            return self._send(200, {"user": user})
        if key == ("POST", "/api/auth/change-password"):
            if not auth.change_password(user["id"], body.get("old_password"), body.get("new_password"), db, keep_token=token):
                raise ApiError(400, "현재 비밀번호가 올바르지 않습니다.")
            return self._send(200, {"ok": True})
        if key == ("GET", "/api/users"):
            return self._send(200, {"users": auth.list_users(db)})
        if key == ("POST", "/api/users"):
            need("admin", "manager")
            role = body.get("role") or "member"
            if role == "admin":
                need("admin")  # 매니저가 관리자 계정을 만들어 권한을 올리지 못하게
            created = auth.create_user(
                body.get("username"), body.get("name"), body.get("password"), role,
                body.get("title"), body.get("dept"), body.get("slack_user_id", ""), db_path=db)
            return self._send(201, {"ok": True, "user": created})
        m = re.fullmatch(r"/api/users/(\d{1,12})/toggle", path)
        if m and method == "POST":
            need("admin")
            uid = int(m[1])
            active = body.get("is_active")
            if active is None:
                current = next((u for u in auth.list_users(db) if u["id"] == uid), None)
                if not current:
                    raise ApiError(404, "존재하지 않는 사원입니다.")
                active = not current["is_active"]
            elif not isinstance(active, (bool, int)):
                raise ApiError(400, "is_active는 true/false여야 합니다.")
            return self._send(200, {"ok": True, "user": auth.toggle_user_active(uid, active, db, actor_id=user["id"])})

        if key == ("GET", "/api/dashboard"):
            return self._send(200, dashboard(db))
        if key == ("GET", "/api/checklists"):
            return self._send(200, checklists(db))
        m = re.fullmatch(r"/api/checklists/(\d{1,12})/toggle", path)
        if m and method == "POST":
            done = body.get("done")
            if done is not None and not isinstance(done, bool):
                raise ApiError(400, "done은 true/false여야 합니다.")
            result = toggle_checklist(db, int(m[1]), user, done)
            item = result["item"]
            word = "완료" if item["done"] else "완료 해제"
            _notify(db, user["name"], item["project_id"], f"체크리스트 {word} · {item['project_id']} {item['stage_name']}",
                    f"\"{item['title']}\" 항목을 {word} 처리했습니다.",
                    severity="success" if item["done"] else "info", target_tab="tasks")
            return self._send(200, result)
        if key == ("GET", "/api/report"):
            return self._send(200, weekly_report(db))

        if path == "/api/notifications" or path.startswith("/api/notifications/"):
            return self._notifications(key, user, db)
        if path.startswith("/api/slack/"):
            return self._slack(key, body, user, db)
        raise ApiError(404, "없는 API입니다.")

    def _shared_state(self):
        # 공용 데이터 파일이 있으면 계정·프로젝트의 기준은 그 파일이다(비밀번호 변경·새 프로젝트 반영).
        content = folder_api.shared_read()['content']
        return None if content is None else json.loads(content)

    def _account(self, username, state):
        if state is None:
            with connect(self.server.db_path) as conn:
                rows = [dict(r) for r in conn.execute('SELECT * FROM users')]
        else:
            rows = state.get('users', [])
        return next((u for u in rows if u.get('username') == username and u.get('is_active')), None)

    def _folder_user(self):
        header = self.headers.get('Authorization', '')
        session = self.server.folder_sessions.get(header[7:]) if header.startswith('Bearer ') else None
        if session and session[1] > time.time():
            state = self._shared_state()
            user = self._account(session[0], state)
            if user:
                return header[7:], user, state
        raise ApiError(401, '서버 로그인이 필요합니다. 로그아웃 후 다시 로그인해 주세요.')

    def _folders(self, method, path):
        body = self._body() if method == 'POST' else {}
        query = parse_qs(urlsplit(self.path).query)
        key = (method, path)
        if key == ('POST', '/api/folders/login'):
            username, password = str(body.get('username') or '').strip(), body.get('password')
            # ponytail: 서버 전체 1분 10회 실패 제한(메모리). 여러 PC에 열 때는 계정별 잠금.
            fails = self.server.folder_fails
            fails[:] = [t for t in fails if t > time.time() - 60]
            if len(fails) >= 10: raise ApiError(429, '로그인 실패가 많습니다. 1분 뒤 다시 시도해 주세요.')
            account = self._account(username, self._shared_state())
            if not (account and isinstance(password, str) and verify_password(password, account.get('password_hash') or '')):
                fails.append(time.time())
                raise ApiError(401, '서버 로그인 실패: 아이디 또는 비밀번호가 올바르지 않습니다.')
            token = secrets.token_urlsafe(32)
            self.server.folder_sessions[token] = (username, time.time() + auth.SESSION_HOURS * 3600)
            return self._send(200, {'ok': True, 'token': token, 'user': {k: account.get(k) for k in ('id', 'username', 'name', 'role')}})
        token, user, state = self._folder_user()
        if key == ('POST', '/api/folders/logout'):
            self.server.folder_sessions.pop(token, None)
            return self._send(200, {'ok': True})
        if key == ('GET', '/api/folders/shared-data'):
            return self._send(200, {'ok': True, **folder_api.shared_read()})
        if key == ('POST', '/api/folders/shared-data'):
            try:
                result = folder_api.shared_write(body.get('content'), body.get('revision'))
            except BlockingIOError as e:
                raise ApiError(409, str(e))
            return self._send(200, {'ok': True, **result})
        privileged = user['role'] in ('admin', 'manager')
        names, projects = set(), []
        if not privileged:
            if state is None:
                with connect(self.server.db_path) as conn:
                    projects = [dict(r) for r in conn.execute('SELECT * FROM projects')]
            else:
                projects = state.get('projects', [])
            for project in projects:
                if _project_member(project, user):
                    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', f"{project['id']}_{project['name']}")
                    names.add(re.sub(r'[. ]+$', '_', name))
        def permitted(value):
            if privileged: return True
            parts = str(value or '').replace('\\', '/').split('/')
            if parts[0] in names: return True
            return len(parts) >= 3 and parts[0] == '완료' and re.fullmatch(r'\d{4}', parts[1]) is not None and any(re.fullmatch(re.escape(n) + r'_완료-\d{4}-\d{2}-\d{2}', parts[2]) for n in names)
        if key == ('POST', '/api/folders/config') and user['role'] != 'admin':
            raise ApiError(403, '관리자만 공용 폴더 위치를 변경할 수 있습니다.')
        if not privileged:
            value = query.get('path', [''])[0] if method == 'GET' else body.get('name') if path in ('/api/folders/create', '/api/folders/complete') else body.get('path')
            # 새 프로젝트는 폴더를 먼저 만들고 저장한다: 어느 프로젝트도 쓰지 않는 번호의 새 폴더만 허용
            new_project = (path == '/api/folders/create' and re.match(r'[A-Za-z0-9_-]{1,20}_', str(value)) is not None
                           and not re.search(r'[\/]', str(value)) and not any(str(value).startswith(f"{p['id']}_") for p in projects))
            if key not in (('GET', '/api/folders/status'), ('GET', '/api/folders/list')) and not new_project and not permitted(value):
                raise ApiError(403, '프로젝트 폴더 권한이 없습니다.')
            if key == ('GET', '/api/folders/list') and value and not permitted(value):
                raise ApiError(403, '프로젝트 폴더 권한이 없습니다.')
            if key == ('POST', '/api/folders/restore') and (not permitted(body.get('original')) or not permitted(body.get('path')) or not str(body.get('path', '')).replace('\\', '/').split('/')[2].startswith(str(body.get('original')) + '_완료-')):
                raise ApiError(403, '프로젝트 폴더 권한이 없습니다.')
        if key == ('GET', '/api/folders/status'):
            return self._send(200, {'ok': True, 'root': str(folder_api.initialize())})
        if key == ('GET', '/api/folders/list'):
            target = folder_api.safe(query.get('path', [''])[0], allow_root=True)
            if not target.is_dir(): raise ApiError(404, '경로가 없습니다.')
            entries = []
            for item in target.iterdir():
                if not privileged and not permitted(item.relative_to(folder_api.root()).as_posix()): continue
                folder_api.safe(item.relative_to(folder_api.root()).as_posix())
                entries.append({'name': item.name, 'kind': 'directory' if item.is_dir() else 'file'})
            return self._send(200, {'ok': True, 'entries': entries})
        if key == ('GET', '/api/folders/file'):
            target = folder_api.safe(query.get('path', [''])[0])
            if not target.is_file(): raise ApiError(404, '경로가 없습니다.')
            if target.stat().st_size > 25 * 1024 * 1024: raise ApiError(413, '파일이 25MB를 초과합니다.')
            data = target.read_bytes()
            result = {'ok': True, 'name': target.name, 'base64': base64.b64encode(data).decode('ascii'), 'mime': mimetypes.guess_type(target.name)[0] or 'application/octet-stream'}
            try:
                result['content'] = data.decode('utf-8')
            except UnicodeDecodeError:
                pass
            return self._send(200, result)
        if key == ('POST', '/api/folders/create'):
            return self._send(200, folder_api.create(body.get('name')))
        if key == ('POST', '/api/folders/complete'):
            return self._send(200, folder_api.complete(body.get('name'), body.get('date'), user['name']))
        if key == ('POST', '/api/folders/restore'):
            return self._send(200, folder_api.restore(body.get('path'), body.get('original')))
        if key == ('POST', '/api/folders/config'):
            value = body.get('root')
            if not isinstance(value, str) or not os.path.isabs(value): raise ValueError('절대 경로를 입력하세요.')
            if os.environ.get('RIO_SHARED_ROOT'): raise ValueError('환경변수 RIO_SHARED_ROOT가 설정되어 있습니다.')
            new_root = os.path.realpath(value)
            os.makedirs(new_root, exist_ok=True)
            folder_api.CONFIG.parent.mkdir(parents=True, exist_ok=True)
            folder_api.CONFIG.write_text(json.dumps({'root': new_root}, ensure_ascii=False), encoding='utf-8')
            return self._send(200, {'ok': True, 'root': str(folder_api.initialize())})
        if key == ('POST', '/api/folders/open'):
            target = folder_api.safe(body.get('path', ''), allow_root=True)
            if not target.exists(): raise ApiError(404, '경로가 없습니다.')
            if os.name != 'nt': raise ApiError(400, '이 기능은 Windows에서만 사용할 수 있습니다.')
            os.startfile(str(target))
            return self._send(200, {'ok': True})
        raise ApiError(404, '없는 API입니다.')

    def _notifications(self, key, user, db):
        method, path = key
        uid = user["id"]  # 수신자는 항상 로그인한 사원
        if key == ("GET", "/api/notifications"):
            query = parse_qs(urlsplit(self.path).query)
            notifications.refresh_notifications(db)
            return self._send(200, notifications.list_notifications(
                uid, unread_only=query.get("unread_only", ["0"])[0] in ("1", "true"),
                category=query.get("category", ["all"])[0], db_path=db))
        if key == ("POST", "/api/notifications/refresh"):
            scan = notifications.refresh_notifications(db)
            return self._send(200, {**scan, **notifications.list_notifications(uid, db_path=db)})
        if key == ("POST", "/api/notifications/read-all"):
            return self._send(200, {"ok": True, "updated": notifications.mark_all_read(uid, db)})
        if key == ("POST", "/api/notifications/test"):
            item = notifications.create_notification(
                uid, "system", "info", "테스트 알림",
                f"{user['name']}님, 알림 센터가 정상 동작합니다. 카드를 누르면 대시보드로 이동합니다.", db_path=db)
            return self._send(200, {"ok": True, "notification": item})
        m = re.fullmatch(r"/api/notifications/(\d{1,12})/read", path)
        if m and method == "POST":
            if not notifications.mark_read(int(m[1]), uid, db):
                raise ApiError(404, "알림을 찾을 수 없습니다.")
            return self._send(200, {"ok": True})
        raise ApiError(404, "없는 API입니다.")

    def _slack_proxy(self, method, path):
        import requests
        db = self.server.db_path
        if (method, path) == ('GET', '/api/folders/slack/status'):
            return self._send(200, {'ok': True, 'configured': bool(_slack_secret(db))})
        body = self._body() if method == 'POST' else {}
        if (method, path) == ('POST', '/api/folders/slack/token'):
            token = body.get('token')
            if not isinstance(token, str) or len(token) > 300 or (token and not re.fullmatch(r'xoxb-[A-Za-z0-9-]+', token)):
                raise ApiError(400, 'Slack 봇 토큰 형식이 올바르지 않습니다.')
            if not token:
                _slack_secret(db, '')
                return self._send(200, {'ok': True, 'removed': True})
            try:
                response = requests.post('https://slack.com/api/auth.test', headers={'Authorization': 'Bearer ' + token}, timeout=15)
                response.raise_for_status()
                result = response.json()
                if not result.get('ok'):
                    raise ApiError(400, 'Slack 토큰을 확인하지 못했습니다.')
            except (requests.RequestException, ValueError):
                raise ApiError(502, 'Slack 연결을 확인하지 못했습니다.')
            _slack_secret(db, token)
            return self._send(200, {'ok': True, 'team': str(result.get('team', '')), 'bot': str(result.get('user', ''))})
        if (method, path) == ('POST', '/api/folders/slack/call'):
            action, params = body.get('method'), body.get('params')
            if action not in ('conversations.history', 'conversations.replies', 'conversations.open', 'chat.postMessage') or not isinstance(params, dict) or any(not isinstance(k, str) or not isinstance(v, (str, int)) or k in ('token', 'Authorization') for k, v in params.items()):
                raise ApiError(400, '허용되지 않은 Slack 요청입니다.')
            token = _slack_secret(db)
            if not token:
                raise ApiError(400, 'Slack 토큰을 먼저 설정해 주세요.')
            try:
                response = requests.post('https://slack.com/api/' + action, headers={'Authorization': 'Bearer ' + token}, json=params, timeout=15)
                response.raise_for_status()
                result = response.json()
            except (requests.RequestException, ValueError):
                raise ApiError(502, 'Slack 연결에 실패했습니다.')
            return self._send(200, result)
        raise ApiError(404, '없는 API입니다.')

    def _slack(self, key, body, user, db):
        slack = self.server.slack
        if slack is None:
            raise ApiError(503, "Slack 자동화 모듈(slack_agent.py)이 아직 준비되지 않았습니다.")
        if key == ("GET", "/api/slack/overview"):
            sched = self.server.scheduler
            return self._send(200, {
                "config": slack.get_slack_config(db_path=db),
                "messages": slack.list_channel_messages(db_path=db),
                "confirmations": slack.list_confirmations(db_path=db),
                "scheduler": sched.status() if sched else None,
            })
        if key == ("POST", "/api/slack/config"):
            daily = body.get("daily_time")
            if daily is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(daily)):
                raise ApiError(400, "실행 시각은 HH:MM 형식이어야 합니다.")
            channel = body.get("channel_name")
            if channel is not None and not (isinstance(channel, str) and channel.strip()):
                raise ApiError(400, "채널명을 입력해 주세요.")
            channel_id = body.get("channel_id")
            if channel_id is not None and not (isinstance(channel_id, str) and re.fullmatch(r"[A-Za-z0-9_]{1,40}", channel_id)):
                raise ApiError(400, "채널 ID는 영문·숫자·밑줄만 입력해 주세요.")
            enabled = body.get("enabled")
            if enabled is not None and not isinstance(enabled, bool):
                raise ApiError(400, "enabled는 true/false여야 합니다.")
            config = slack.update_slack_config(
                daily_time=daily, channel_id=channel_id, channel_name=channel,
                enabled=enabled, db_path=db)
            return self._send(200, {"ok": True, "config": config})
        if key == ("POST", "/api/slack/messages"):
            text = str(body.get("text") or "").strip()
            sender = str(body.get("sender_name") or user["name"]).strip()
            if not text:
                raise ApiError(400, "메시지를 입력해 주세요.")
            msg = slack.add_channel_message(sender, text, channel_id=body.get("channel_id"), db_path=db)
            return self._send(201, {"ok": True, "message": msg})
        if key == ("POST", "/api/slack/run-now"):
            result = slack.run_daily_check(force=True, db_path=db)
            for p in result.get("proposals", []):  # 일부만 발송되고 실패해도 보낸 것은 알린다
                status = {"complete": "완료", "delayed": "지연", "progress": "진행"}.get(
                    p["proposed_status"], p["proposed_status"])
                _notify(db, user["name"], p["project_id"], f"Slack AI 확인 메시지 발송 · {p['project_id']} {p['stage_name']}",
                        f"'{status}' 반영 여부 확인을 요청했습니다.", target_tab="slack")
            return self._send(200, result)
        if key == ("POST", "/api/slack/poll"):
            # 실제 Slack 연결 시 스레드 답글을 가져와 DB에 반영
            result = slack.poll_live_slack_replies(db_path=db)
            for applied in result.get("results", []):
                if applied.get("ok"):
                    _notify_reply(db, "Slack 답글", applied)
            return self._send(200, result)
        if key == ("POST", "/api/slack/reply"):
            cid = body.get("confirmation_id")
            text = str(body.get("reply_text") or "").strip()
            if type(cid) is not int or not text:
                raise ApiError(400, "confirmation_id(정수)와 reply_text가 필요합니다.")
            # 답글자는 항상 로그인한 사원 (클라이언트 값으로 사칭 불가)
            result = slack.submit_slack_reply(cid, user["name"], text, db_path=db)
            if result.get("ok") is False:
                return self._send(400, result)
            _notify_reply(db, user["name"], result)
            return self._send(200, result)
        raise ApiError(404, "없는 API입니다.")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows의 SO_REUSEADDR은 같은 포트 이중 실행을 허용해 버린다
    allow_reuse_address = os.name != "nt"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.folder_sessions, self.folder_fails = {}, []  # 공용 폴더 API 세션 · 로그인 실패 시각


def create_server(host="127.0.0.1", port=8765, db_path=None, start_scheduler=True):
    if host != "127.0.0.1":
        raise ValueError("서버는 127.0.0.1에서만 실행할 수 있습니다.")
    folder_api.initialize()
    init_db(db_path)
    holiday_service.ensure_holiday_tables(db_path)
    notifications.ensure_notification_tables(db_path)
    notifications.refresh_notifications(db_path)
    server = Server((host, port), Handler)
    server.db_path = db_path
    server.slack = load_slack_agent()
    server.scheduler = None
    cls = getattr(server.slack, "DailySlackScheduler", None)
    if start_scheduler and cls:
        try:
            server.scheduler = cls(db_path=db_path) if db_path else cls()
            server.scheduler.start()
        except Exception:
            traceback.print_exc()
            server.scheduler = None
    return server


def main():
    port = int(os.environ.get("RIO_PORT", "8765"))
    server = create_server(port=port)
    print(f"RIO AI PM 실행 중: http://127.0.0.1:{server.server_port}  (종료: Ctrl+C)", flush=True)
    if server.slack is None:
        print("안내: slack_agent.py가 없어 Slack 자동화 탭은 비활성 상태입니다.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server.scheduler:
            server.scheduler.stop()
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
