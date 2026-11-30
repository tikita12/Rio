import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import patch

import db
import slack_agent as agent


class SlackAgentTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'SLACK_BOT_TOKEN': '', 'OPENAI_API_KEY': '', 'ANTHROPIC_API_KEY': ''})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'test.db')
        db.init_db(self.path)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def row(self, sql, params=()):
        with agent._connection(self.path) as conn:
            return dict(conn.execute(sql, params).fetchone())

    def proposals(self):
        result = agent.run_daily_check(db_path=self.path)
        self.assertTrue(result['ok'])
        self.assertEqual(result['analyzed_count'], 3)
        self.assertEqual(result['sent_count'], 3)
        self.assertEqual({(p['project_id'], p['stage_name'], p['proposed_status']) for p in result['proposals']}, {('201', '설계', 'complete'), ('203', '테스트', 'delayed'), ('202', '설치', 'complete')})
        return {p['project_id']: p['confirmation_id'] for p in result['proposals']}

    def test_analysis_and_replies(self):
        ids = self.proposals()
        self.assertEqual(len(agent.list_confirmations(db_path=self.path)), 3)
        before = self.row('SELECT progress FROM projects WHERE id=?', ('201',))['progress']
        reply = agent.submit_slack_reply(ids['201'], '직원', '확인 완료', self.path)
        self.assertEqual(reply['decision'], 'applied')
        stage = self.row('SELECT status,doc_submitted FROM project_stages WHERE project_id=? AND stage_name=?', ('201', '설계'))
        self.assertEqual(stage, {'status': 'complete', 'doc_submitted': 1})
        self.assertGreater(self.row('SELECT progress FROM projects WHERE id=?', ('201',))['progress'], before)
        self.assertEqual(self.row('SELECT COUNT(*) AS n FROM checklist_items WHERE project_id=? AND stage_name=? AND done=0', ('201', '설계'))['n'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS n FROM activity_logs WHERE project_id=? AND source='slack'", ('201',))['n'], 1)
        self.assertFalse(agent.submit_slack_reply(ids['201'], '직원', '확인', self.path)['ok'])
        self.assertEqual(agent.submit_slack_reply(ids['202'], '직원', '수정: 지연', self.path)['decision'], 'modified')
        self.assertEqual(self.row('SELECT status FROM project_stages WHERE project_id=? AND stage_name=?', ('202', '설치'))['status'], 'delayed')
        before = self.row('SELECT * FROM project_stages WHERE project_id=? AND stage_name=?', ('203', '테스트'))
        self.assertEqual(agent.submit_slack_reply(ids['203'], '직원', '보류', self.path)['decision'], 'rejected')
        self.assertEqual(self.row('SELECT * FROM project_stages WHERE project_id=? AND stage_name=?', ('203', '테스트')), before)
        self.assertEqual(self.row('SELECT status FROM slack_confirmations WHERE id=?', (ids['203'],))['status'], 'rejected')

    def test_scheduler(self):
        current = [datetime(2030, 1, 2, 17, 29)]
        scheduler = agent.DailySlackScheduler(self.path, interval=0.01, now_fn=lambda: current[0])
        scheduler.start()
        try:
            time.sleep(.04)
            self.assertEqual(len(agent.list_confirmations(db_path=self.path)), 0)
            current[0] = datetime(2030, 1, 2, 17, 30)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and agent.get_slack_config(self.path)['last_run_date'] != '2030-01-02':
                time.sleep(.01)
            self.assertEqual(agent.get_slack_config(self.path)['last_run_date'], '2030-01-02')
            agent.add_channel_message('직원', '201 설계 완료', db_path=self.path)
            time.sleep(.08)
            self.assertEqual(len(agent.list_confirmations(db_path=self.path)), 3)
            current[0] = datetime(2030, 1, 3, 17, 30)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and agent.get_slack_config(self.path)['last_run_date'] != '2030-01-03':
                time.sleep(.01)
            self.assertEqual(len(agent.list_confirmations(db_path=self.path)), 4)
        finally:
            scheduler.stop()
        self.assertFalse(scheduler.status()['running'])

    def test_validation_and_matching(self):
        for value in ('24:00', '9:00', '12:60'):
            with self.assertRaises(ValueError):
                agent.update_slack_config(daily_time=value, db_path=self.path)
        self.assertEqual(agent.analyze_message_with_ai('P금형 설치 완료 확인서', self.path)['project_id'], '202')
        self.assertIsNone(agent.analyze_message_with_ai('201 202 설계 완료', self.path))

    def test_live_poll_skips_simulator_pending(self):
        agent.run_daily_check(force=True, db_path=self.path)  # 시뮬레이터 대기 건(sim-) 생성
        with patch.dict(os.environ, {'SLACK_BOT_TOKEN': 'fake'}), patch.object(agent.requests, 'get', side_effect=AssertionError('sim 건을 조회함')) as get:
            result = agent.poll_live_slack_replies(self.path)
        get.assert_not_called()
        self.assertTrue(result['ok'])
        self.assertEqual(result['pending_count'], 0)

    def test_live_mock_and_failure(self):
        class Response:
            def __init__(self, payload): self.payload = payload
            def raise_for_status(self): pass
            def json(self): return self.payload
        with patch.dict(os.environ, {'SLACK_BOT_TOKEN': 'fake'}):
            with patch.object(agent.requests, 'get', return_value=Response({'ok': True, 'messages': [{'ts': '1.1', 'user': 'U1', 'text': '201 설계 완료'}]})), patch.object(agent.requests, 'post', return_value=Response({'ok': True, 'ts': '2.1'})):
                result = agent.run_daily_check(db_path=self.path)
                self.assertTrue(result['ok'])
                self.assertEqual(result['sent_count'], 4)
                agent.run_daily_check(force=True, db_path=self.path)
                self.assertEqual(self.row("SELECT COUNT(*) AS n FROM slack_messages WHERE slack_ts='1.1'")['n'], 1)
            item = agent.list_confirmations(db_path=self.path)[0]
            with patch.object(agent.requests, 'get', return_value=Response({'ok': True, 'messages': [{'ts': item['slack_ts'], 'bot_id': 'B'}, {'ts': '3', 'user': 'U2', 'text': '확인'}]})):
                result = agent.poll_live_slack_replies(self.path)
                self.assertTrue(result['ok'])
                self.assertGreater(result['applied_count'], 0)
            with patch.object(agent.requests, 'get', return_value=Response({'ok': False, 'error': 'missing_scope'})):
                result = agent.run_daily_check(force=True, db_path=self.path)
                self.assertFalse(result['ok'])
                self.assertIn('missing_scope', result['error'])


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SlackAgentTests))
    if result.wasSuccessful():
        print('전체 PASS')
    else:
        raise SystemExit(1)
