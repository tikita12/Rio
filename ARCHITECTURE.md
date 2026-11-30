# RIO AI PM — 통합 아키텍처 및 워커 공용 계약

## 폴더 구조 및 파일 소유권 (절대 충돌 금지)
루트: 저장소 최상위 폴더 (`rio-pms-app`)

- `db.py` (공용, 이미 생성 완료 — 스키마 변경 금지, 읽기/import만 사용)
- **신디(Codex) 전담**:
  - `slack_agent.py`
  - `test_slack_agent.py`
- **렐라(Claude) 전담**:
  - `auth.py`
  - `app.py`
  - `static/login.html`
  - `static/index.html`
  - `test_auth_and_app.py`

## 기술 스택
- Python 3.14 표준 라이브러리 (`sqlite3`, `http.server.ThreadingHTTPServer`, `hashlib`, `hmac`, `secrets`, `threading`, `json`, `urllib`) + `requests` (설치됨)
- 외부 pip 패키지 설치 없이 `python app.py`로 즉시 실행되어야 함.
- 기본 포트: `http://127.0.0.1:8765` (환경변수 `RIO_PORT`로 변경 가능)

## 기본 사원 6명 (db.py 시드 완료, 초기 비밀번호 모두 `rio2026!`)
| username | name | role | title | dept | slack_user_id |
|---|---|---|---|---|---|
| `ceo` | 김종오 | `admin` | 대표이사 | 경영총괄 | `U_CEO` |
| `chulsoo` | 김철수 | `manager` | 수석 PM | 스마트공장사업부 | `U_KIM` |
| `younghee` | 이영희 | `member` | 선임 (설계/MES) | 스마트공장사업부 | `U_LEE` |
| `minjun` | 박민준 | `member` | 책임 (PLC/설비) | 자동화설비팀 | `U_PARK` |
| `sujin` | 정수진 | `member` | 선임 (QA/산출물) | 품질보증팀 | `U_JUNG` |
| `donghoon` | 최동훈 | `member` | 주임 (비전AI/개발) | 제조AI팀 | `U_CHOI` |

## `slack_agent.py` 필수 공개 인터페이스 (`app.py`가 import해서 호출)
1. `get_slack_config(db_path=None) -> dict`: `{channel_id, channel_name, daily_time, enabled, last_run_date, mode}` (`mode`: `"live"` if `SLACK_BOT_TOKEN` else `"simulator"`)
2. `update_slack_config(daily_time=None, channel_id=None, channel_name=None, enabled=None, db_path=None) -> dict`
3. `add_channel_message(sender_name, text, channel_id=None, db_path=None) -> dict` (시뮬레이터/테스트용 채널 메시지 추가)
4. `list_channel_messages(limit=30, db_path=None) -> list[dict]`
5. `run_daily_check(force=False, db_path=None) -> dict`:
   - 채널 대화를 읽어 AI(LLM API 키가 있으면 LLM, 없으면 규칙 기반 한국어 분석기)로 프로젝트·단계·완료/지연/산출물 변경 후보를 판단
   - 각 후보에 대해 작업현황 완료 확인용 Slack 메시지 발송 (`chat.postMessage` 또는 시뮬레이터 DB `slack_confirmations` 저장)
   - 반환: `{ok, mode, analyzed_count, proposals: [...], sent_count, run_at}`
6. `list_confirmations(limit=30, db_path=None) -> list[dict]` (발송된 완료 확인 메시지 및 답글/반영 상태 목록)
7. `submit_slack_reply(confirmation_id, responder_name, reply_text, db_path=None) -> dict`:
   - 직원의 Slack 답글(`확인`/`완료`/`승인`/`ㅇㅇ` → 승인 후 DB 반영, `수정: 지연`/`수정: 진행중`/`보류`/`취소` → 해당 상태로 DB 반영 또는 반려)을 해석해 `projects`, `project_stages`, `checklist_items`, `activity_logs`에 즉시 반영
   - 반환: `{ok, confirmation_id, decision, applied_summary, project_id, stage_name, new_status}`
8. `poll_live_slack_replies(db_path=None) -> dict` (실제 Slack 연결 시 `conversations.replies` 폴링, 시뮬레이터에서는 pending 목록 요약 반환)
9. `class DailySlackScheduler`: `start()`, `stop()`, `status()` — 백그라운드 데몬 스레드로 매일 설정된 `daily_time` (`HH:MM`)에 `run_daily_check()`를 1일 1회 자동 실행.
