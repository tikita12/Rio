"""사원 계정 · 로그인 세션 · 권한 모듈."""
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from db import get_conn, hash_password, verify_password

SESSION_HOURS = 24
ROLES = ("admin", "manager", "member")
MIN_PASSWORD = 4
_TS = "%Y-%m-%d %H:%M:%S"
_PUBLIC = "id, username, name, role, title, dept, slack_user_id, is_active, created_at"
# 없는 아이디도 같은 시간이 걸리도록 비교하는 더미 해시
_DUMMY_HASH = hash_password(secrets.token_hex(8))


class DuplicateUserError(ValueError):
    pass


@contextmanager
def connect(db_path=None):
    """커밋/롤백 후 반드시 닫는 연결 (Windows 파일 잠금 방지)."""
    conn = get_conn(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _now(delta=timedelta()):
    return (datetime.now() + delta).strftime(_TS)


def _check_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValueError(f"비밀번호는 최소 {MIN_PASSWORD}자 이상이어야 합니다.")


def _get_user(conn, user_id):
    row = conn.execute(f"SELECT {_PUBLIC} FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise ValueError("존재하지 않는 사원입니다.")
    return dict(row)


def authenticate(username, password, db_path=None):
    # ponytail: 로그인 시도 횟수 제한 없음(로컬 전용). 외부에 열 때는 계정별 잠금 추가.
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    with connect(db_path) as conn:
        row = conn.execute(
            f"SELECT {_PUBLIC}, password_hash FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
        ok = verify_password(password, row["password_hash"] if row else _DUMMY_HASH)
        if not (row and ok and row["is_active"]):
            return None
        user = dict(row)
        del user["password_hash"]
        token = secrets.token_urlsafe(32)
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_now(),))
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user["id"], _now(), _now(timedelta(hours=SESSION_HOURS))),
        )
    return {"token": token, "user": user}


def get_user_by_token(token, db_path=None):
    if not token:
        return None
    cols = ", ".join("u." + c for c in _PUBLIC.split(", "))
    with connect(db_path) as conn:
        row = conn.execute(
            f"""SELECT {cols} FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token = ? AND s.expires_at > ? AND u.is_active = 1""",
            (token, _now()),
        ).fetchone()
    return dict(row) if row else None


def logout(token, db_path=None):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token or "",))


def list_users(db_path=None):
    with connect(db_path) as conn:
        return [dict(r) for r in conn.execute(f"SELECT {_PUBLIC} FROM users ORDER BY id")]


def create_user(username, name, password, role, title, dept, slack_user_id="", db_path=None):
    """호출자 권한(admin/manager) 확인은 app.py에서 한다."""
    username, name, title, dept, slack_user_id = (
        str(v or "").strip() for v in (username, name, title, dept, slack_user_id)
    )
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,30}", username):
        raise ValueError("아이디는 영문·숫자·_.- 2~30자여야 합니다.")
    if not name:
        raise ValueError("이름을 입력해 주세요.")
    if role not in ROLES:
        raise ValueError("권한은 admin / manager / member 중 하나여야 합니다.")
    _check_password(password)
    try:
        with connect(db_path) as conn:
            # 대소문자만 다른 아이디도 중복으로 본다
            if conn.execute("SELECT 1 FROM users WHERE lower(username) = lower(?)", (username,)).fetchone():
                raise DuplicateUserError(f"이미 사용 중인 아이디입니다: {username}")
            cur = conn.execute(
                """INSERT INTO users (username, name, role, title, dept, slack_user_id, password_hash, is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (username, name, role, title, dept, slack_user_id, hash_password(password), _now()),
            )
            return _get_user(conn, cur.lastrowid)
    except sqlite3.IntegrityError:
        raise DuplicateUserError(f"이미 사용 중인 아이디입니다: {username}") from None


def toggle_user_active(user_id, is_active, db_path=None, actor_id=None):
    """actor_id(요청자)를 넘기면 본인 비활성화를 막는다. 마지막 활성 관리자는 항상 보호."""
    active = 1 if is_active else 0
    with connect(db_path) as conn:
        user = _get_user(conn, user_id)
        if not active:
            if actor_id is not None and int(actor_id) == user["id"]:
                raise ValueError("본인 계정은 비활성화할 수 없습니다.")
            others = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?", (user["id"],)
            ).fetchone()[0]
            if user["role"] == "admin" and others == 0:
                raise ValueError("마지막 관리자 계정은 비활성화할 수 없습니다.")
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (active, user["id"]))
        return _get_user(conn, user["id"])


def change_password(user_id, old_pw, new_pw, db_path=None, keep_token=None):
    """현재 비밀번호가 틀리면 False. 성공하면 keep_token 외의 세션을 모두 끊는다."""
    _check_password(new_pw)
    with connect(db_path) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not isinstance(old_pw, str) or not verify_password(old_pw, row["password_hash"]):
            return False
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user_id))
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND token != ?", (user_id, keep_token or ""))
    return True
