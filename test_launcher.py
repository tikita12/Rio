"""RIO켜기.pyw: 이미 켜져 있으면 서버를 또 만들지 않고, 남의 포트면 알린다."""
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from unittest import mock

import app

launcher = SourceFileLoader(
    "rio_launcher", os.path.join(os.path.dirname(os.path.abspath(__file__)), "RIO켜기.pyw")
).load_module()


class Quiet(app.Handler):
    def log_message(self, *args):
        pass


class Other(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


class LauncherTest(unittest.TestCase):
    def serve(self, server):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        patcher = mock.patch.dict(os.environ, {"RIO_PORT": str(server.server_port)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_launcher(self):
        with mock.patch.object(app, "create_server", side_effect=AssertionError("서버를 또 만듦")) as create, \
                mock.patch.object(launcher.webbrowser, "open") as browser, \
                mock.patch.object(launcher, "log"):
            notify = mock.Mock()
            code = launcher.run(notify=notify)
        create.assert_not_called()
        return code, browser, notify

    def test_already_running_opens_browser_only(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: DB 파일 잠금
        self.addCleanup(tmp.cleanup)
        server = app.create_server(port=0, db_path=os.path.join(tmp.name, "t.db"), start_scheduler=False)
        server.RequestHandlerClass = Quiet
        self.serve(server)
        code, browser, notify = self.run_launcher()
        self.assertEqual(code, 0)
        browser.assert_called_once_with(f"http://127.0.0.1:{server.server_port}")
        notify.assert_not_called()

    def test_port_used_by_other_program_notifies(self):
        self.serve(ThreadingHTTPServer(("127.0.0.1", 0), Other))
        code, browser, notify = self.run_launcher()
        self.assertEqual(code, 1)
        browser.assert_not_called()
        notify.assert_called_once()


if __name__ == "__main__":
    unittest.main()
