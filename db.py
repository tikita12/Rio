import hashlib
import os
import secrets
import sqlite3
from datetime import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(APP_DIR, "data", "rio_pms.db")

STAGE_NAMES = ["요구분석", "설계", "개발", "테스트", "설치", "안정화"]
STAGE_DOCS = ["요구분석서", "설계도면", "개발 일정표", "테스트 결과서", "설치 확인서", "안정화 완료보고서"]


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt, hex_hash = stored.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        cand = hash_password(password, salt)
        return secrets.compare_digest(cand, stored)
    except Exception:
        return False


def get_conn(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or DEFAULT_DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | None = None) -> str:
    path = db_path or DEFAULT_DB_PATH
    conn = get_conn(path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                title TEXT NOT NULL DEFAULT '',
                dept TEXT NOT NULL DEFAULT '',
                slack_user_id TEXT DEFAULT '',
                password_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                client TEXT NOT NULL,
                line_type TEXT NOT NULL,
                owner_name TEXT NOT NULL,
                due_date TEXT NOT NULL,
                report_type TEXT NOT NULL DEFAULT '중간점검',
                status TEXT NOT NULL DEFAULT 'progress',
                progress INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS project_stages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                stage_order INTEGER NOT NULL,
                stage_name TEXT NOT NULL,
                doc_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                doc_submitted INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, stage_order),
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS checklist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                stage_name TEXT NOT NULL,
                title TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_name TEXT NOT NULL,
                project_id TEXT DEFAULT '',
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'web',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS slack_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                channel_id TEXT NOT NULL DEFAULT 'C_SMART_FACTORY',
                channel_name TEXT NOT NULL DEFAULT '#스마트공장-현장현황',
                daily_time TEXT NOT NULL DEFAULT '17:30',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_date TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS slack_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                text TEXT NOT NULL,
                slack_ts TEXT DEFAULT '',
                analyzed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS slack_confirmations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_message_id INTEGER,
                channel_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                stage_name TEXT NOT NULL,
                proposed_status TEXT NOT NULL,
                ai_reason TEXT NOT NULL,
                bot_message TEXT NOT NULL,
                slack_ts TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                responder_name TEXT DEFAULT '',
                reply_text TEXT DEFAULT '',
                applied_summary TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                replied_at TEXT DEFAULT ''
            );
            """
        )
        _seed_defaults(conn)
        conn.commit()
    finally:
        conn.close()
    return path


def _seed_defaults(conn: sqlite3.Connection) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. 사원 6명 기본 계정 (초기 비밀번호: rio2026!)
    user_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if user_cnt == 0:
        default_pw = hash_password("rio2026!")
        employees = [
            ("ceo", "김종오", "admin", "대표이사", "경영총괄", "U_CEO"),
            ("chulsoo", "김철수", "manager", "수석 PM", "스마트공장사업부", "U_KIM"),
            ("younghee", "이영희", "member", "선임 (설계/MES)", "스마트공장사업부", "U_LEE"),
            ("minjun", "박민준", "member", "책임 (PLC/설비)", "자동화설비팀", "U_PARK"),
            ("sujin", "정수진", "member", "선임 (QA/산출물)", "품질보증팀", "U_JUNG"),
            ("donghoon", "최동훈", "member", "주임 (비전AI/개발)", "제조AI팀", "U_CHOI"),
        ]
        for u, n, r, t, d, s in employees:
            conn.execute(
                """INSERT INTO users (username, name, role, title, dept, slack_user_id, password_hash, is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (u, n, r, t, d, s, default_pw, now),
            )

    # 2. Slack 기본 설정
    cfg_cnt = conn.execute("SELECT COUNT(*) FROM slack_config").fetchone()[0]
    if cfg_cnt == 0:
        conn.execute(
            """INSERT INTO slack_config (id, channel_id, channel_name, daily_time, enabled, last_run_date)
               VALUES (1, 'C_SMART_FACTORY', '#스마트공장-현장현황', '17:30', 1, '')"""
        )

    # 3. 15개 스마트공장 프로젝트 & 6단계 시드
    proj_cnt = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    if proj_cnt == 0:
        seed_projects = [
            ("201", "스마트공장 P3초기", "창원정밀㈜", "MES + 사출", "김철수", "2026-12-02", "중간점검", "progress", 62,
             ["complete", "progress", "progress", "pending", "pending", "pending"], [1, 0, 1, 0, 0, 0]),
            ("202", "스마트공장 P금형", "대한금형㈜", "ERP + 프레스", "이영희", "2026-12-11", "설치보고", "progress", 81,
             ["complete", "complete", "complete", "complete", "progress", "pending"], [1, 1, 1, 1, 0, 0]),
            ("203", "스마트공장 P비전검사", "성진전자㈜", "AI 비전검사", "박민준", "2026-12-03", "중간보고", "delayed", 47,
             ["complete", "complete", "complete", "delayed", "pending", "pending"], [1, 1, 1, 0, 0, 0]),
            ("204", "스마트공장 P조립라인", "경남오토텍", "PCB 조립", "김철수", "2026-12-04", "최종보고", "progress", 90,
             ["complete", "complete", "complete", "complete", "complete", "progress"], [1, 1, 1, 1, 1, 0]),
            ("205", "스마트공장 P출하검사", "남부기공㈜", "출하 자동화", "최동훈", "2027-01-05", "착수보고", "progress", 18,
             ["progress", "pending", "pending", "pending", "pending", "pending"], [0, 0, 0, 0, 0, 0]),
            ("206", "스마트 프레스 통합", "동양스틸㈜", "프레스 + MES", "김철수", "2026-12-08", "중간점검", "progress", 55,
             ["complete", "progress", "pending", "pending", "pending", "pending"], [1, 0, 0, 0, 0, 0]),
            ("207", "사출 센서 & IoT 허브", "한빛플라텍", "사출 + 제조AI", "정수진", "2026-12-07", "중간보고", "delayed", 58,
             ["complete", "complete", "complete", "delayed", "pending", "pending"], [1, 1, 1, 0, 0, 0]),
            ("208", "품질AI 불량예측", "태화정공㈜", "제조AI MES", "최동훈", "2026-12-15", "정기점검", "progress", 74,
             ["complete", "complete", "complete", "progress", "pending", "pending"], [1, 1, 1, 0, 0, 0]),
            ("209", "용접로봇 안전연동", "삼일중공업", "자동화 설비", "박민준", "2026-12-09", "설치보고", "progress", 68,
             ["complete", "complete", "complete", "progress", "pending", "pending"], [1, 1, 1, 0, 0, 0]),
            ("210", "재고 바코드 ERP", "마산부품㈜", "ERP 구축", "이영희", "2026-12-10", "설치보고", "complete", 100,
             ["complete", "complete", "complete", "complete", "complete", "complete"], [1, 1, 1, 1, 1, 1]),
            ("211", "열처리 로 센서MES", "신성금속㈜", "MES + 센서", "김철수", "2026-12-14", "정기점검", "progress", 42,
             ["complete", "complete", "progress", "pending", "pending", "pending"], [1, 1, 0, 0, 0, 0]),
            ("212", "도장공정 비전검사", "유진코팅㈜", "비전 + MES", "정수진", "2026-12-17", "정기점검", "progress", 77,
             ["complete", "complete", "complete", "progress", "pending", "pending"], [1, 1, 1, 0, 0, 0]),
            ("213", "포장라인 출하자동화", "부경패키지", "출하·포장", "이영희", "2026-12-08", "최종보고", "complete", 100,
             ["complete", "complete", "complete", "complete", "complete", "complete"], [1, 1, 1, 1, 1, 1]),
            ("214", "절삭가공 CNC 연동", "진해CNC㈜", "CNC + MES", "김철수", "2026-12-28", "중간점검", "progress", 35,
             ["complete", "progress", "pending", "pending", "pending", "pending"], [1, 0, 0, 0, 0, 0]),
            ("215", "물류 AGV 관제", "세아로지스", "물류 자동화", "최동훈", "2026-12-18", "정기점검", "complete", 100,
             ["complete", "complete", "complete", "complete", "complete", "complete"], [1, 1, 1, 1, 1, 1]),
        ]
        for pid, name, client, line_t, owner, due, rtype, st, prog, stages, docs in seed_projects:
            conn.execute(
                """INSERT INTO projects (id, name, client, line_type, owner_name, due_date, report_type, status, progress, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, name, client, line_t, owner, due, rtype, st, prog, now),
            )
            for idx, (st_val, doc_val) in enumerate(zip(stages, docs)):
                conn.execute(
                    """INSERT INTO project_stages (project_id, stage_order, stage_name, doc_name, status, doc_submitted, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (pid, idx + 1, STAGE_NAMES[idx], STAGE_DOCS[idx], st_val, doc_val, now),
                )

        # 체크리스트 기본 항목
        checklists = [
            ("201", "설계", "시스템 아키텍처 정의", 1),
            ("201", "설계", "UI/UX 및 화면 설계서 작성", 1),
            ("201", "설계", "설계도면 검토 및 고객사 승인", 0),
            ("201", "설계", "개발팀과 인터페이스 명세 공유", 0),
            ("202", "설치", "현장 PLC 통신 배선 점검", 1),
            ("202", "설치", "프레스 연동 시운전 완료", 1),
            ("202", "설치", "설치 확인서 고객사 서명 수령", 0),
            ("203", "테스트", "비전 알고리즘 1차 정확도 검증", 1),
            ("203", "테스트", "조명 모듈 연동 FAT 테스트", 0),
            ("203", "테스트", "테스트 결과서(FAT) 등록", 0),
            ("204", "안정화", "현장 무중단 가동 7일 확인", 1),
        ]
        for pid, sname, title, done in checklists:
            conn.execute(
                """INSERT INTO checklist_items (project_id, stage_name, title, done, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (pid, sname, title, done, now),
            )

        # 초기 활동 로그
        logs = [
            ("김철수", "201", "201 스마트공장 P3초기 - 요구분석 완료", "김철수님이 요구분석 단계를 완료로 표시했습니다.", "web"),
            ("이영희", "202", "202 스마트공장 P금형 - 현장 설치 시작", "이영희님이 설치 단계를 진행 중으로 변경했습니다.", "web"),
            ("최동훈", "205", "205 스마트공장 P출하검사 - 문서 초안 등록", "최동훈님이 요구사항정의서 초안을 공유했습니다.", "web"),
        ]
        for actor, pid, title, desc, src in logs:
            conn.execute(
                """INSERT INTO activity_logs (actor_name, project_id, title, description, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (actor, pid, title, desc, src, now),
            )

    # 4. 초기 시뮬레이션 Slack 채널 대화 (바로 AI 판단 테스트 가능)
    msg_cnt = conn.execute("SELECT COUNT(*) FROM slack_messages").fetchone()[0]
    if msg_cnt == 0:
        sample_msgs = [
            ("김철수", "201 스마트공장 P3초기 설계도면 최종본 검토 끝났고 설계 단계 완료했습니다!"),
            ("박민준", "203 P비전검사 조명 모듈 입고 지연으로 테스트 단계 2일 지연되고 있습니다."),
            ("이영희", "202 P금형 현장 설치 시운전 완료했고 설치 확인서도 받아서 설치 단계 완료했습니다."),
        ]
        for sender, text in sample_msgs:
            conn.execute(
                """INSERT INTO slack_messages (channel_id, sender_name, text, slack_ts, analyzed, created_at)
                   VALUES ('C_SMART_FACTORY', ?, ?, '', 0, ?)""",
                (sender, text, now),
            )


if __name__ == "__main__":
    p = init_db()
    print(f"DB initialized: {p}")
