"""계정·로그인·웹서버 통합 검증.  실행: python test_auth_and_app.py  (임시 DB 사용, 외부 전송 없음)"""
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection

# 실제 Slack 발송·외부 AI 호출 차단
for _key in ("SLACK_BOT_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
    os.environ.pop(_key, None)

import app  # noqa: E402
from auth import connect  # noqa: E402

ACCOUNTS = ("ceo", "chulsoo", "younghee", "minjun", "sujin", "donghoon")
PASSWORD = "rio2026!"


class QuietHandler(app.Handler):
    def log_message(self, *args):
        pass


class AuthAndAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.db = os.path.join(cls.tmp.name, "test.db")
        cls.server = app.create_server(port=0, db_path=cls.db, start_scheduler=False)
        cls.server.RequestHandlerClass = QuietHandler
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, body=None, cookie=None, ctype="application/json"):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Cookie": cookie} if cookie else {}
        if method == "POST":
            headers["Content-Type"] = ctype
            body = json.dumps(body or {}).encode("utf-8")
        try:
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            raw = res.read()
            is_json = res.getheader("Content-Type", "").startswith("application/json")
            return res.status, json.loads(raw) if is_json else raw.decode("utf-8"), res
        finally:
            conn.close()

    def login(self, username, password=PASSWORD):
        status, _, res = self.request("POST", "/api/auth/login", {"username": username, "password": password})
        self.assertEqual(status, 200, username)
        cookie = res.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        return cookie.split(";")[0]

    def test_1_unauthenticated(self):
        status, _, res = self.request("GET", "/")
        self.assertEqual((status, res.getheader("Location")), (302, "/login"))
        self.assertEqual(self.request("GET", "/login")[0], 200)
        for path in ("/api/dashboard", "/api/checklists", "/api/report", "/api/users", "/api/slack/overview"):
            self.assertEqual(self.request("GET", path)[0], 401, path)
        self.assertEqual(self.request("GET", "/api/dashboard", cookie="rio_session=wrong")[0], 401)
        self.assertEqual(self.request("GET", "/../db.py")[0], 404)

    def test_2_six_accounts(self):
        for username in ACCOUNTS:
            with self.subTest(username=username):
                cookie = self.login(username)
                status, data, _ = self.request("GET", "/api/auth/me", cookie=cookie)
                self.assertEqual((status, data["user"]["username"]), (200, username))
                self.assertNotIn("password_hash", data["user"])
                status, page, _ = self.request("GET", "/", cookie=cookie)
                self.assertEqual(status, 200)
                self.assertIn("Slack AI 자동화", page)
                bad = self.request("POST", "/api/auth/login", {"username": username, "password": "wrong-pw"})
                self.assertEqual(bad[0], 401)

    def test_3_user_permissions(self):
        new = {"username": "newbie", "name": "신입", "password": "pw1234", "role": "member", "title": "사원", "dept": "개발"}
        member, manager, admin = self.login("younghee"), self.login("chulsoo"), self.login("ceo")
        self.assertEqual(self.request("POST", "/api/users", new, member)[0], 403)
        # CSRF: JSON이 아닌 POST는 거부
        self.assertEqual(self.request("POST", "/api/users", new, admin, ctype="text/plain")[0], 415)
        self.assertEqual(self.request("POST", "/api/users", {**new, "role": "admin"}, manager)[0], 403)
        status, data, _ = self.request("POST", "/api/users", new, admin)
        self.assertEqual(status, 201, data)
        self.assertEqual(self.request("POST", "/api/users", new, admin)[0], 409)
        newbie = self.login("newbie", "pw1234")
        # 비활성화하면 기존 세션이 즉시 끊긴다
        path = f"/api/users/{data['user']['id']}/toggle"
        self.assertEqual(self.request("POST", path, {"is_active": False}, member)[0], 403)
        self.assertEqual(self.request("POST", path, {"is_active": False}, admin)[0], 200)
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=newbie)[0], 401)

    def test_4_checklist_persists(self):
        cookie = self.login("minjun")
        item = self.request("GET", "/api/checklists", cookie=cookie)[1]["items"][0]
        target = not item["done"]
        status, data, _ = self.request("POST", f"/api/checklists/{item['id']}/toggle", {"done": target}, cookie)
        self.assertEqual((status, bool(data["item"]["done"])), (200, target))
        with connect(self.db) as conn:
            row = conn.execute("SELECT done FROM checklist_items WHERE id = ?", (item["id"],)).fetchone()
        self.assertEqual(bool(row["done"]), target)
        again = self.request("GET", "/api/checklists", cookie=cookie)[1]["items"]
        self.assertEqual(bool(next(i for i in again if i["id"] == item["id"])["done"]), target)
        log = self.request("GET", "/api/dashboard", cookie=cookie)[1]["activities"][0]
        self.assertEqual((log["actor_name"], log["source"]), ("박민준", "web"))
        self.assertEqual(self.request("POST", "/api/checklists/999999/toggle", {}, cookie)[0], 404)

    def test_5_logout_invalidates_session(self):
        cookie = self.login("sujin")
        self.assertEqual(self.request("GET", "/api/dashboard", cookie=cookie)[0], 200)
        self.assertEqual(self.request("POST", "/api/auth/logout", {}, cookie)[0], 200)
        self.assertEqual(self.request("GET", "/api/dashboard", cookie=cookie)[0], 401)
        self.assertEqual(self.request("GET", "/", cookie=cookie)[0], 302)

    def test_6_report_and_slack_flow(self):
        cookie = self.login("donghoon")
        report = self.request("GET", "/api/report", cookie=cookie)[1]
        self.assertIn("# 주간 보고서", report["markdown"])
        if self.server.slack is None:
            self.assertEqual(self.request("GET", "/api/slack/overview", cookie=cookie)[0], 503)
            return
        status, data, _ = self.request("POST", "/api/slack/config", {"daily_time": "17:30", "enabled": True}, cookie)
        self.assertEqual((status, data["config"]["daily_time"]), (200, "17:30"), data)
        self.assertEqual(data["config"]["mode"], "simulator")
        self.assertEqual(self.request("POST", "/api/slack/config", {"daily_time": "25:00"}, cookie)[0], 400)
        self.assertEqual(self.request("POST", "/api/slack/config", {"channel_id": ""}, cookie)[0], 400)
        text = "206 프로젝트 설계 단계 완료했습니다"
        self.assertEqual(self.request("POST", "/api/slack/messages", {"text": text}, cookie)[0], 201)
        status, run, _ = self.request("POST", "/api/slack/run-now", {}, cookie)
        self.assertTrue(status == 200 and run["ok"] and run["sent_count"] >= 1, run)
        confirmations = self.request("GET", "/api/slack/overview", cookie=cookie)[1]["confirmations"]
        pending = next(c for c in confirmations if c["status"] == "pending")
        reply = {"confirmation_id": pending["id"], "reply_text": "확인", "responder_name": "사칭"}
        status, result, _ = self.request("POST", "/api/slack/reply", reply, cookie)
        self.assertEqual(status, 200, result)
        after = self.request("GET", "/api/slack/overview", cookie=cookie)[1]["confirmations"]
        done = next(c for c in after if c["id"] == pending["id"])
        self.assertEqual((done["status"], done["responder_name"]), ("applied", "최동훈"))
        with connect(self.db) as conn:
            stage = conn.execute(
                "SELECT status FROM project_stages WHERE project_id = ? AND stage_name = ?",
                (pending["project_id"], pending["stage_name"])).fetchone()
        self.assertEqual(stage["status"], pending["proposed_status"])
        self.assertEqual(self.request("POST", "/api/slack/reply", reply, cookie)[0], 400)  # 중복 처리 차단
        # 시뮬레이터 모드에서 답글 가져오기는 안전하게 응답
        self.assertEqual(self.request("POST", "/api/slack/poll", {}, cookie)[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
