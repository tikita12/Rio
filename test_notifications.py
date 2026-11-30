"""알림 센터 검증.  실행: python test_notifications.py  (임시 DB 사용, 외부 전송 없음)"""
import os
import unittest
from datetime import date, timedelta

import test_auth_and_app as base  # 서버 기동·요청 도우미 재사용 (외부 API 키도 여기서 제거된다)
import holiday_service
import notifications
from auth import connect


class NotificationTest(unittest.TestCase):
    # 기존 테스트 클래스를 상속하면 그 테스트까지 다시 돌므로 도우미만 가져온다
    request = base.AuthAndAppTest.request
    login = base.AuthAndAppTest.login

    def setUp(self):
        base.AuthAndAppTest.setUpClass.__func__(type(self))
        self.addCleanup(base.AuthAndAppTest.tearDownClass.__func__, type(self))
        with connect(self.db) as conn:
            self.ids = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}

    def sql(self, query, *params):
        with connect(self.db) as conn:
            return [dict(r) for r in conn.execute(query, params)]

    def rows(self, username, **where):
        items = self.sql("SELECT * FROM notifications WHERE recipient_user_id = ? ORDER BY id", self.ids[username])
        return [n for n in items if all(n[k] == v for k, v in where.items())]

    def due_after(self, business_days):
        """오늘부터 영업일이 정확히 n일 남는 가장 이른 날짜."""
        day = date.today()
        while holiday_service.calc_business_days(date.today().isoformat(), day.isoformat(), self.db)["business_days"] < business_days:
            day += timedelta(days=1)
        return day.isoformat()

    def test_scan_per_user_and_dedupe(self):
        far = (date.today() + timedelta(days=90)).isoformat()
        self.sql("DELETE FROM notifications")
        self.sql("UPDATE projects SET due_date = ?", far)
        self.sql("UPDATE projects SET due_date = ? WHERE id = '201'", self.due_after(3))     # 김철수, D-3
        self.sql("UPDATE projects SET due_date = ? WHERE id = '202'", self.due_after(4))     # D-4: 제외
        self.sql("UPDATE projects SET due_date = ? WHERE id = '210'", self.due_after(1))     # 완료: 제외
        self.sql("UPDATE projects SET due_date = ? WHERE id = '205'",
                 (date.today() - timedelta(days=5)).isoformat())                             # 최동훈, 경과
        self.sql("""INSERT INTO slack_confirmations (channel_id, project_id, stage_name, proposed_status, ai_reason,
                    bot_message, created_at) VALUES ('C', '203', '테스트', 'delayed', '입고 지연', 'm', 'now')""")

        first = notifications.refresh_notifications(self.db)
        for category in ("deadline", "delay", "missing_doc", "slack"):
            self.assertGreater(first["by_category"][category], 0, category)
        count = len(self.sql("SELECT id FROM notifications"))
        self.assertEqual(count, first["created"])
        self.assertEqual(notifications.refresh_notifications(self.db)["created"], 0)
        self.assertEqual(len(self.sql("SELECT id FROM notifications")), count)

        for username in base.ACCOUNTS:
            self.assertTrue(self.rows(username), username)
        deadline = lambda u: {n["project_id"] for n in self.rows(u, category="deadline")}
        self.assertEqual(deadline("ceo"), {"201", "205"})
        self.assertEqual(deadline("chulsoo"), {"201", "205"})
        self.assertEqual(deadline("donghoon"), {"205"})
        self.assertEqual(deadline("younghee"), set())
        self.assertEqual({n["severity"] for n in self.rows("donghoon", category="deadline")}, {"danger"})
        self.assertEqual({n["project_id"] for n in self.rows("ceo", category="delay")}, {"203", "207"})
        self.assertEqual({n["project_id"] for n in self.rows("minjun", category="delay")}, {"203"})
        self.assertEqual({n["project_id"] for n in self.rows("sujin", category="delay")}, {"207"})
        # 산출물 누락은 담당자에게만
        self.assertEqual({n["project_id"] for n in self.rows("minjun", category="missing_doc")}, {"203", "209"})
        self.assertEqual(self.rows("ceo", category="missing_doc"), [])
        # Slack 대기는 담당자 + 관리자·매니저
        got = {u for u in base.ACCOUNTS if self.rows(u, category="slack")}
        self.assertEqual(got, {"ceo", "chulsoo", "minjun"})
        self.assertEqual({n["target_tab"] for n in self.rows("minjun", category="slack")}, {"slack"})

    def test_create_dedupe_and_validation(self):
        args = (self.ids["sujin"], "system", "info", "t", "m")
        self.assertIsNotNone(notifications.create_notification(*args, dedupe_key="k", db_path=self.db))
        self.assertIsNone(notifications.create_notification(*args, dedupe_key="k", db_path=self.db))
        for _ in range(2):  # 빈 키는 중복 허용
            self.assertIsNotNone(notifications.create_notification(*args, db_path=self.db))
        with self.assertRaises(ValueError):
            notifications.create_notification(self.ids["sujin"], "bad", "info", "t", "m", db_path=self.db)

    def test_api_isolation_read_and_filters(self):
        self.assertEqual(self.request("GET", "/api/notifications")[0], 401)
        for path in ("refresh", "read-all", "test", "1/read"):
            self.assertEqual(self.request("POST", f"/api/notifications/{path}", {})[0], 401, path)
        a, b = self.login("minjun"), self.login("sujin")
        status, mine, _ = self.request("GET", "/api/notifications", cookie=a)
        self.assertEqual(status, 200)
        self.assertEqual({n["recipient_user_id"] for n in mine["items"]}, {self.ids["minjun"]})
        self.assertEqual(mine["unread_count"], mine["total_count"])
        target = mine["items"][0]["id"]

        # 남의 알림은 404, 상태도 그대로
        self.assertEqual(self.request("POST", f"/api/notifications/{target}/read", {}, b)[0], 404)
        self.assertFalse(notifications.mark_read(target, self.ids["sujin"], self.db))
        self.assertEqual(self.sql("SELECT is_read FROM notifications WHERE id = ?", target)[0]["is_read"], 0)
        self.assertEqual(self.request("POST", "/api/notifications/999999/read", {}, a)[0], 404)

        self.assertEqual(self.request("POST", f"/api/notifications/{target}/read", {}, a)[0], 200)
        after = self.request("GET", "/api/notifications?unread_only=1", cookie=a)[1]
        self.assertEqual(after["unread_count"], mine["unread_count"] - 1)
        self.assertNotIn(target, [n["id"] for n in after["items"]])

        due = self.request("GET", "/api/notifications?category=deadline,delay", cookie=a)[1]
        self.assertTrue(due["items"])
        self.assertLessEqual({n["category"] for n in due["items"]}, {"deadline", "delay"})
        self.assertEqual(self.request("GET", "/api/notifications?category=x", cookie=a)[0], 400)

        status, made, _ = self.request("POST", "/api/notifications/test", {}, a)
        self.assertEqual((status, made["notification"]["recipient_user_id"]), (200, self.ids["minjun"]))
        self.assertEqual(self.request("GET", "/api/notifications", cookie=a)[1]["latest"]["id"], made["notification"]["id"])

        status, scan, _ = self.request("POST", "/api/notifications/refresh", {}, a)
        self.assertEqual((status, scan["created"]), (200, 0))

        other_unread = len(self.rows("sujin", is_read=0))
        status, done, _ = self.request("POST", "/api/notifications/read-all", {}, a)
        self.assertEqual((status, done["updated"]), (200, after["unread_count"] + 1))
        self.assertEqual(self.request("GET", "/api/notifications", cookie=a)[1]["unread_count"], 0)
        self.assertEqual(len(self.rows("sujin", is_read=0)), other_unread)

    def test_events_from_checklist_and_slack(self):
        cookie = self.login("minjun")
        item = self.sql("SELECT * FROM checklist_items WHERE project_id = '203' AND done = 0")[0]
        self.assertEqual(self.request("POST", f"/api/checklists/{item['id']}/toggle", {"done": True}, cookie)[0], 200)
        for u in ("ceo", "chulsoo", "minjun"):
            self.assertEqual(len(self.rows(u, category="activity", target_tab="tasks", project_id="203")), 1, u)
        self.assertEqual(self.rows("younghee", category="activity"), [])

        self.sql("UPDATE slack_messages SET analyzed = 1")
        self.request("POST", "/api/slack/messages", {"text": "206 프로젝트 설계 단계 완료했습니다"}, cookie)
        status, run, _ = self.request("POST", "/api/slack/run-now", {}, cookie)
        self.assertEqual((status, run["sent_count"]), (200, 1), run)
        sent = lambda: self.rows("chulsoo", category="activity", target_tab="slack", project_id="206")
        self.assertEqual(len(sent()), 1)
        cid = run["proposals"][0]["confirmation_id"]
        reply = {"confirmation_id": cid, "reply_text": "확인"}
        self.assertEqual(self.request("POST", "/api/slack/reply", reply, cookie)[0], 200)
        self.assertEqual(len(sent()), 2)
        self.assertEqual(sent()[-1]["severity"], "success")
        self.assertEqual(self.request("POST", "/api/slack/reply", reply, cookie)[0], 400)  # 실패는 알림 없음
        self.assertEqual(len(sent()), 2)


if __name__ == "__main__":
    for key in ("SLACK_BOT_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DATA_GO_KR_API_KEY"):
        os.environ.pop(key, None)
    unittest.main(verbosity=2)
