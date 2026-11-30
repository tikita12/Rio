"""RIO AI PM 켜기. 더블클릭: 서버를 켜고 브라우저 열기. --no-browser: 서버만 (자동 실행용)."""
import os
import sys
import traceback
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(APP_DIR, "data", "rio_server.log")


def probe(port):
    """'ours' = 이미 켜진 RIO 서버, 'other' = 다른 프로그램(또는 응답 없음), None = 비어 있음."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 프록시 설정 무시
    try:
        with opener.open(f"http://127.0.0.1:{port}/login", timeout=5) as res:
            headers = res.headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    except urllib.error.URLError as e:
        return None if isinstance(e.reason, (ConnectionRefusedError, TimeoutError)) else "other"
    except Exception:
        return "other"
    return "ours" if headers.get("Server", "").startswith("RioPMS") else "other"


def alert(message):
    import ctypes
    ctypes.windll.user32.MessageBoxW(0, message, "RIO AI PM", 0x10 | 0x40000)  # 오류 아이콘, 맨 앞


def log(message):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def run(open_browser=True, notify=alert):
    try:
        port = int(os.environ.get("RIO_PORT", "8765"))
        url = f"http://127.0.0.1:{port}"
        state = probe(port)
        if state is None:
            sys.path.insert(0, APP_DIR)
            import app
            # 화면이 30초마다 새로 읽으므로 성공 요청은 적지 않는다 (로그 폭증 방지)
            default_log = app.Handler.log_request
            app.Handler.log_request = lambda self, code="-", size="-": (
                default_log(self, code, size) if not isinstance(code, int) or code >= 400 else None)
            try:
                server = app.create_server(port=port)
            except OSError:
                state = probe(port)  # 두 번 빠르게 눌러 다른 쪽이 먼저 켠 경우
                if state != "ours":
                    raise
        if state == "other":
            log(f"{port}번 포트를 다른 프로그램이 사용 중이라 시작하지 못함")
            notify(f"{port}번 포트를 다른 프로그램이 쓰고 있어 RIO AI PM을 켜지 못했습니다.\n"
                   f"그 프로그램을 끈 뒤 다시 실행해 주세요.\n\n기록: {LOG_PATH}")
            return 1
        if open_browser:
            webbrowser.open(url)
        if state == "ours":
            log("이미 켜져 있음")
            return 0
        log(f"서버 시작 {url} (pid {os.getpid()})")
        server.serve_forever()
        return 0
    except Exception as e:
        log("시작 실패\n" + traceback.format_exc())
        notify(f"RIO AI PM을 켜지 못했습니다.\n{type(e).__name__}: {e}\n\n기록: {LOG_PATH}")
        return 1


def main():
    # pythonw에는 stdout/stderr가 없어서, 연결하지 않으면 요청 처리가 실패한다
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    try:  # ponytail: 켤 때만 1MB 넘으면 .old로 1개 보관, 오래 켜 두어 커지면 logging 회전으로 교체
        if os.path.getsize(LOG_PATH) > 1_000_000:
            os.replace(LOG_PATH, LOG_PATH + ".old")
    except OSError:
        pass  # 파일이 없거나 켜져 있는 서버가 잡고 있음
    sys.stdout = sys.stderr = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    return run(open_browser="--no-browser" not in sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
