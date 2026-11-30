import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import Mock, patch

import app
import holiday_service as hs


class HolidayTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = os.path.join(self.temp.name, 'test.db')

    def tearDown(self):
        self.temp.cleanup()

    def test_json_and_xml(self):
        payloads = [
            json.dumps({'response': {'header': {'resultCode': '00'}, 'body': {'items': {'item': {'locdate': 20261225, 'dateName': '성탄절', 'isHoliday': 'Y'}}}}}).encode(),
            b'<response><header><resultCode>00</resultCode></header><body><items><item><locdate>20261225</locdate><dateName>Christmas</dateName><isHoliday>Y</isHoliday></item></items></body></response>',
        ]
        for payload in payloads:
            response = Mock(content=payload)
            with patch.object(hs.requests, 'get', return_value=response) as get:
                result = hs.sync_holidays(2026, 'a%2Bb%2Fc%3D', self.db)
                self.assertEqual(get.call_args.kwargs['params']['serviceKey'], 'a+b/c=')
            self.assertTrue(result['ok'])
            self.assertEqual(hs.get_holiday_status(self.db)['mode'], 'live')
            self.assertEqual([h['locdate'] for h in hs.list_holidays(2026, db_path=self.db)], ['2026-12-25'])

    def test_fallback_and_failure_keeps_cache(self):
        with patch.dict(os.environ, {'DATA_GO_KR_API_KEY': ''}):
            self.assertEqual(hs.sync_holidays(db_path=self.db)['mode'], 'fallback')
        before = hs.list_holidays(db_path=self.db)
        with patch.object(hs.requests, 'get', side_effect=hs.requests.ConnectionError('secret')):
            result = hs.sync_holidays(api_key='secret', db_path=self.db)
        self.assertFalse(result['ok'])
        self.assertNotIn('secret', str(result))
        self.assertEqual(before, hs.list_holidays(db_path=self.db))
        self.assertTrue(hs.get_holiday_status(self.db)['last_error'])

    def test_workdays(self):
        result = hs.calc_business_days('2026-11-30', '2026-12-28', self.db)
        self.assertEqual(result['business_days'], 19)
        self.assertEqual(result['excluded_weekends'], 8)
        self.assertEqual([h['locdate'] for h in result['excluded_holidays']], ['2026-12-25'])
        stats = hs.get_month_working_days(2026, 12, '2026-11-30', self.db)
        self.assertEqual((stats['total'], stats['elapsed'], stats['remaining']), (22, 0, 22))

    def test_http_permissions(self):
        server = app.create_server(port=0, db_path=self.db, start_scheduler=False)
        class Quiet(app.Handler):
            def log_message(self, *args): pass
        server.RequestHandlerClass = Quiet
        threading.Thread(target=server.serve_forever, daemon=True).start()
        def req(method, path, data=None, cookie=''):
            conn = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            try:
                conn.request(method, path, json.dumps(data).encode() if data is not None else None,
                             {'Content-Type': 'application/json', 'Cookie': cookie})
                res = conn.getresponse(); body = json.loads(res.read())
                return res.status, body, res.getheader('Set-Cookie')
            finally: conn.close()
        try:
            self.assertEqual(req('GET', '/api/holidays')[0], 401)
            member = req('POST', '/api/auth/login', {'username': 'younghee', 'password': 'rio2026!'})[2].split(';')[0]
            admin = req('POST', '/api/auth/login', {'username': 'ceo', 'password': 'rio2026!'})[2].split(';')[0]
            status, data, _ = req('GET', '/api/holidays?year=2026&month=12', cookie=member)
            self.assertEqual(status, 200)
            self.assertEqual(data['month_stats']['2026-12']['total'], 22)
            self.assertEqual(req('POST', '/api/holidays/sync', {'year': 2026}, member)[0], 403)
            with patch.dict(os.environ, {'DATA_GO_KR_API_KEY': ''}):
                self.assertEqual(req('POST', '/api/holidays/sync', {'year': 2026}, admin)[0], 200)
            dashboard = req('GET', '/api/dashboard', cookie=member)[1]
            self.assertIn('business_dday', dashboard['projects'][0])
            self.assertIn('excluded_holidays', req('GET', '/api/report', cookie=member)[1]['projects'][0])
        finally:
            server.shutdown(); server.server_close()


if __name__ == '__main__': unittest.main(verbosity=2)
