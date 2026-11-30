import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime

import requests

import db


_run_lock = threading.Lock()
_statuses = {'complete': '완료', 'delayed': '지연', 'progress': '진행중'}


@contextmanager
def _connection(path):
    conn = db.get_conn(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def get_slack_config(db_path=None):
    with _connection(db_path) as conn:
        row = conn.execute('SELECT channel_id, channel_name, daily_time, enabled, last_run_date FROM slack_config WHERE id=1').fetchone()
        if not row:
            raise ValueError('Slack 설정이 없습니다. DB를 초기화하세요.')
        return {**dict(row), 'mode': 'live' if os.getenv('SLACK_BOT_TOKEN') else 'simulator'}


def update_slack_config(daily_time=None, channel_id=None, channel_name=None, enabled=None, db_path=None):
    if daily_time is not None and (not isinstance(daily_time, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', daily_time)):
        raise ValueError('시간은 00:00~23:59 형식이어야 합니다.')
    values = {'daily_time': daily_time, 'channel_id': channel_id, 'channel_name': channel_name, 'enabled': enabled}
    if enabled is not None and enabled not in (0, 1):
        raise ValueError('enabled는 0 또는 1이어야 합니다.')
    fields = {k: v for k, v in values.items() if v is not None}
    if fields:
        with _connection(db_path) as conn:
            conn.execute('UPDATE slack_config SET ' + ', '.join(k + '=?' for k in fields) + ' WHERE id=1', list(fields.values()))
    return get_slack_config(db_path)


def add_channel_message(sender_name, text, channel_id=None, db_path=None):
    channel_id = channel_id or get_slack_config(db_path)['channel_id']
    with _connection(db_path) as conn:
        cur = conn.execute('INSERT INTO slack_messages (channel_id,sender_name,text,created_at) VALUES (?,?,?,?)', (channel_id, sender_name, text, _now()))
        return dict(conn.execute('SELECT * FROM slack_messages WHERE id=?', (cur.lastrowid,)).fetchone())


def list_channel_messages(limit=30, db_path=None):
    with _connection(db_path) as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM slack_messages ORDER BY id DESC LIMIT ?', (max(0, int(limit)),))]


def list_confirmations(limit=30, db_path=None):
    with _connection(db_path) as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM slack_confirmations ORDER BY id DESC LIMIT ?', (max(0, int(limit)),))]


def _slack(method, payload, post=False):
    headers = {'Authorization': 'Bearer ' + os.environ['SLACK_BOT_TOKEN']}
    response = (requests.post('https://slack.com/api/' + method, headers=headers, json=payload, timeout=15) if post else requests.get('https://slack.com/api/' + method, headers=headers, params=payload, timeout=15))
    response.raise_for_status()
    result = response.json()
    if not result.get('ok'):
        raise RuntimeError('Slack API 오류: ' + str(result.get('error', 'unknown')))
    return result


def _collect(channel, db_path):
    cursor = None
    while True:
        params = {'channel': channel, 'limit': 200}
        if cursor:
            params['cursor'] = cursor
        result = _slack('conversations.history', params)
        with _connection(db_path) as conn:
            for msg in result.get('messages', []):
                ts = msg.get('ts')
                if not ts or msg.get('bot_id') or msg.get('subtype') or not msg.get('text'):
                    continue
                if not conn.execute('SELECT 1 FROM slack_messages WHERE channel_id=? AND slack_ts=?', (channel, ts)).fetchone():
                    conn.execute('INSERT INTO slack_messages (channel_id,sender_name,text,slack_ts,created_at) VALUES (?,?,?,?,?)', (channel, msg.get('user', ''), msg['text'], ts, _now()))
        cursor = result.get('response_metadata', {}).get('next_cursor')
        if not cursor:
            break


def _rule_analysis(text, projects):
    ids = re.findall(r'(?<!\d)(2\d\d)(?!\d)', text)
    matches = [p for p in projects if p['id'] in ids]
    if not matches:
        compact = re.sub(r'\s+', '', text).lower()
        matches = [p for p in projects if any(len(k) >= 3 and k.lower() in compact for k in re.sub(r'\s+', '', p['name']).split('스마트공장') if k)]
    if len(matches) != 1:
        return None
    stages = [s for s in db.STAGE_NAMES if s in text]
    if len(stages) != 1:
        return None
    # Delay takes precedence over completion, which prevents a completed document masking a delayed stage.
    status = next((v for words, v in [(('지연','밀렸','연기','차질'), 'delayed'), (('완료','끝났','승인','통과'), 'complete'), (('시작','진행','착수'), 'progress')] if any(w in text for w in words)), None)
    if not status:
        return None
    return {'project_id': matches[0]['id'], 'stage_name': stages[0], 'proposed_status': status, 'reason': text, 'doc_submitted': int(any(w in text for w in ('도면','확인서','결과서','요구분석서','보고서')))}


def analyze_message_with_ai(text, db_path=None):
    with _connection(db_path) as conn:
        projects = [dict(r) for r in conn.execute('SELECT id,name FROM projects')]
    key = os.getenv('OPENAI_API_KEY') or os.getenv('ANTHROPIC_API_KEY')
    if key:
        prompt = ('다음 대화에서 프로젝트와 단계를 확실히 식별할 수 있을 때만 JSON 객체로 반환하세요. '
                  '키: project_id, stage_name, proposed_status(complete/delayed/progress), reason, doc_submitted(0/1). 불명확하면 null. '
                  '단계: ' + ', '.join(db.STAGE_NAMES) + '\n프로젝트: ' + json.dumps(projects, ensure_ascii=False) + '\n대화: ' + text)
        try:
            if os.getenv('OPENAI_API_KEY'):
                response = requests.post('https://api.openai.com/v1/chat/completions', headers={'Authorization': 'Bearer ' + key}, json={'model': 'gpt-4o-mini', 'messages': [{'role': 'user', 'content': prompt}], 'temperature': 0}, timeout=25)
                response.raise_for_status()
                content = response.json()['choices'][0]['message']['content']
            else:
                response = requests.post('https://api.anthropic.com/v1/messages', headers={'x-api-key': key, 'anthropic-version': '2023-06-01'}, json={'model': 'claude-3-5-haiku-latest', 'max_tokens': 400, 'messages': [{'role': 'user', 'content': prompt}]}, timeout=25)
                response.raise_for_status()
                content = response.json()['content'][0]['text']
            candidate = json.loads(re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip()))
            if candidate is None:
                return None
            if (str(candidate['project_id']) in {p['id'] for p in projects} and candidate['stage_name'] in db.STAGE_NAMES and candidate['proposed_status'] in _statuses and isinstance(candidate['reason'], str) and candidate.get('doc_submitted') in (0, 1)):
                candidate['project_id'] = str(candidate['project_id'])
                return candidate
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
            pass
    return _rule_analysis(text, projects)


def run_daily_check(force=False, db_path=None):
    return _run_daily_check(force, db_path, datetime.now())


def _run_daily_check(force, db_path, now):
    with _run_lock:
        cfg = get_slack_config(db_path)
        result = {'ok': True, 'mode': cfg['mode'], 'analyzed_count': 0, 'proposals': [], 'sent_count': 0, 'run_at': now.strftime('%Y-%m-%d %H:%M:%S')}
        if not force and (not cfg['enabled'] or cfg['last_run_date'] == now.date().isoformat()):
            return result
        if cfg['mode'] == 'live':
            try:
                _collect(cfg['channel_id'], db_path)
            except (requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
                result.update(ok=False, error='채널 대화 수집 실패: ' + str(exc))
                return result
        with _connection(db_path) as conn:
            messages = [dict(r) for r in conn.execute('SELECT * FROM slack_messages WHERE analyzed=0 AND channel_id=? ORDER BY id', (cfg['channel_id'],))]
        for msg in messages:
            candidate = analyze_message_with_ai(msg['text'], db_path)
            if candidate:
                with _connection(db_path) as conn:
                    project = conn.execute('SELECT name FROM projects WHERE id=?', (candidate['project_id'],)).fetchone()
                body = (f"[RIO AI PM 일일 현황 확인] {candidate['project_id']} {project['name']} — '{candidate['stage_name']}' 단계가 [{_statuses[candidate['proposed_status']]}]로 감지되었습니다. "
                        f"근거: \"{candidate['reason']}\" 맞으면 '확인' 또는 '완료', 수정이 필요하면 '수정: 진행중' / '수정: 지연' / '보류'로 답글 주세요.")
                try:
                    ts = _slack('chat.postMessage', {'channel': cfg['channel_id'], 'text': body}, True)['ts'] if cfg['mode'] == 'live' else 'sim-' + str(msg['id'])
                except (requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
                    result.update(ok=False, error='확인 메시지 발송 실패: ' + str(exc))
                    return result
                with _connection(db_path) as conn:
                    cur = conn.execute('INSERT INTO slack_confirmations (source_message_id,channel_id,project_id,stage_name,proposed_status,ai_reason,bot_message,slack_ts,created_at) VALUES (?,?,?,?,?,?,?,?,?)', (msg['id'], cfg['channel_id'], candidate['project_id'], candidate['stage_name'], candidate['proposed_status'], candidate['reason'], body, ts, _now()))
                    conn.execute('UPDATE slack_messages SET analyzed=1 WHERE id=?', (msg['id'],))
                    candidate['confirmation_id'] = cur.lastrowid
                result['proposals'].append(candidate)
                result['sent_count'] += 1
            else:
                with _connection(db_path) as conn:
                    conn.execute('UPDATE slack_messages SET analyzed=1 WHERE id=?', (msg['id'],))
            result['analyzed_count'] += 1
        with _connection(db_path) as conn:
            conn.execute('UPDATE slack_config SET last_run_date=? WHERE id=1', (now.date().isoformat(),))
        return result


def submit_slack_reply(confirmation_id, responder_name, reply_text, db_path=None):
    text = reply_text.strip()
    with _connection(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM slack_confirmations WHERE id=?', (confirmation_id,)).fetchone()
        if not row:
            return {'ok': False, 'error': '확인 메시지가 없습니다.'}
        if row['status'] != 'pending':
            return {'ok': False, 'error': '이미 처리된 확인 메시지입니다.'}
        decision, status = None, None
        if any(w in text for w in ('보류','아니','취소','반려','미반영')):
            decision = 'rejected'
        elif '수정' in text:
            status = next((s for words, s in [(('지연',), 'delayed'), (('진행','착수'), 'progress'), (('완료',), 'complete')] if any(w in text for w in words)), None)
            decision = 'modified' if status else None
        elif text in ('지연', '진행중', '진행 중'):
            status = 'delayed' if text == '지연' else 'progress'
            decision = 'modified'
        elif any(w in text for w in ('확인','완료','승인','네','ㅇㅇ','맞아','반영')):
            decision, status = 'applied', row['proposed_status']
        if not decision:
            return {'ok': False, 'error': '답글의 의도를 확인할 수 없습니다.'}
        now = _now()
        summary = '보류 또는 반려로 프로젝트를 변경하지 않았습니다.'
        if status:
            stage = conn.execute('SELECT status FROM project_stages WHERE project_id=? AND stage_name=?', (row['project_id'], row['stage_name'])).fetchone()
            if not stage:
                return {'ok': False, 'error': '프로젝트 단계가 없습니다.'}
            conn.execute('UPDATE project_stages SET status=?, doc_submitted=CASE WHEN ?="complete" THEN 1 ELSE doc_submitted END, updated_at=? WHERE project_id=? AND stage_name=?', (status, status, now, row['project_id'], row['stage_name']))
            if status == 'complete':
                conn.execute('UPDATE checklist_items SET done=1,updated_at=? WHERE project_id=? AND stage_name=?', (now, row['project_id'], row['stage_name']))
            stages = [r['status'] for r in conn.execute('SELECT status FROM project_stages WHERE project_id=?', (row['project_id'],))]
            project = conn.execute('SELECT progress FROM projects WHERE id=?', (row['project_id'],)).fetchone()
            # ponytail: preserve seeded manual progress and adjust by the changed stage's completion fraction.
            delta = (int(status == 'complete') - int(stage['status'] == 'complete')) * 100 / len(stages)
            progress = max(0, min(100, round(project['progress'] + delta)))
            project_status = 'complete' if all(s == 'complete' for s in stages) else 'delayed' if 'delayed' in stages else 'progress'
            if project_status == 'complete':
                progress = 100
            conn.execute('UPDATE projects SET status=?,progress=?,updated_at=? WHERE id=?', (project_status, progress, now, row['project_id']))
            summary = f"{row['project_id']} {row['stage_name']} {_statuses[status]} 반영 (진행률 {progress}%)"
            conn.execute('INSERT INTO activity_logs (actor_name,project_id,title,description,source,created_at) VALUES (?,?,?,?,?,?)', (responder_name, row['project_id'], summary, text, 'slack', now))
        conn.execute('UPDATE slack_confirmations SET status=?,responder_name=?,reply_text=?,applied_summary=?,replied_at=? WHERE id=?', (decision, responder_name, text, summary, now, confirmation_id))
        return {'ok': True, 'confirmation_id': confirmation_id, 'decision': decision, 'applied_summary': summary, 'project_id': row['project_id'], 'stage_name': row['stage_name'], 'new_status': status}


def poll_live_slack_replies(db_path=None):
    cfg = get_slack_config(db_path)
    with _connection(db_path) as conn:
        pending = [dict(r) for r in conn.execute("SELECT * FROM slack_confirmations WHERE status='pending' ORDER BY id")]
    result = {'ok': True, 'mode': cfg['mode'], 'pending_count': len(pending), 'applied_count': 0, 'results': []}
    if cfg['mode'] == 'simulator':
        return result
    pending = [p for p in pending if not str(p['slack_ts']).startswith('sim-')]  # 모의 건은 Slack에 스레드가 없음
    result['pending_count'] = len(pending)
    for item in pending:
        try:
            cursor = None
            while True:
                params = {'channel': item['channel_id'], 'ts': item['slack_ts'], 'limit': 200}
                if cursor:
                    params['cursor'] = cursor
                response = _slack('conversations.replies', params)
                replies = [m for m in response.get('messages', []) if m.get('ts') != item['slack_ts'] and not m.get('bot_id') and not m.get('subtype') and m.get('user') and m.get('text')]
                if replies:
                    reply = replies[0]
                    applied = submit_slack_reply(item['id'], reply['user'], reply['text'], db_path)
                    result['results'].append(applied)
                    result['applied_count'] += int(applied['ok'])
                    break
                cursor = response.get('response_metadata', {}).get('next_cursor')
                if not cursor:
                    break
        except (requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
            result['ok'] = False
            result.setdefault('errors', []).append(str(exc))
    return result


class DailySlackScheduler:
    def __init__(self, db_path=None, interval=30, now_fn=None):
        self.db_path = db_path
        self.interval = interval
        self.now_fn = now_fn or datetime.now
        self._stop = threading.Event()
        self._thread = None
        self.last_error = ''

    def _check(self):
        now = self.now_fn()
        cfg = get_slack_config(self.db_path)
        if cfg['enabled'] and now.strftime('%H:%M') >= cfg['daily_time'] and cfg['last_run_date'] != now.date().isoformat():
            result = _run_daily_check(False, self.db_path, now)
            self.last_error = result.get('error', '')

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._check()
            except Exception as exc:
                self.last_error = str(exc)
            self._stop.wait(self.interval)

    def start(self):
        if not self._thread or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self.status()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        return self.status()

    def status(self):
        return {'running': bool(self._thread and self._thread.is_alive()), 'last_error': self.last_error}
