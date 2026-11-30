"""공공데이터포털 공휴일 캐시 및 영업일 계산."""
import calendar
import json
import os
from datetime import date, datetime, timedelta
from urllib.parse import unquote
from xml.etree import ElementTree

import requests
from db import get_conn

URL = 'https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo'
FALLBACK_MESSAGE = 'DATA_GO_KR_API_KEY 미설정 — 내장 대한민국 법정공휴일(2026~2027) 사용'
# 월력요항 및 2026년 지방선거일. 임시공휴일은 별도 고시에 따라 달라질 수 있다.
SEED = {
    2026: [('0101','신정'),('0216','설날 연휴'),('0217','설날'),('0218','설날 연휴'),('0301','삼일절'),('0302','대체공휴일'),('0501','노동절'),('0505','어린이날'),('0524','부처님오신날'),('0525','대체공휴일'),('0603','전국동시지방선거'),('0606','현충일'),('0717','제헌절'),('0815','광복절'),('0817','대체공휴일'),('0924','추석 연휴'),('0925','추석'),('0926','추석 연휴'),('1003','개천절'),('1005','대체공휴일'),('1009','한글날'),('1225','성탄절')],
    2027: [('0101','신정'),('0206','설날 연휴'),('0207','설날'),('0208','설날 연휴'),('0209','대체공휴일'),('0301','삼일절'),('0501','노동절'),('0503','대체공휴일'),('0505','어린이날'),('0513','부처님오신날'),('0606','현충일'),('0717','제헌절'),('0719','대체공휴일'),('0815','광복절'),('0816','대체공휴일'),('0914','추석 연휴'),('0915','추석'),('0916','추석 연휴'),('1003','개천절'),('1004','대체공휴일'),('1009','한글날'),('1011','대체공휴일'),('1225','성탄절'),('1227','대체공휴일')],
}

def ensure_holiday_tables(db_path=None):
    with get_conn(db_path) as conn:
        conn.executescript('''CREATE TABLE IF NOT EXISTS holidays(locdate TEXT PRIMARY KEY, name TEXT NOT NULL, year INTEGER NOT NULL, month INTEGER NOT NULL, source TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS holiday_sync_meta(id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL, last_synced_at TEXT DEFAULT '', synced_years TEXT DEFAULT '', last_error TEXT DEFAULT '');
        INSERT OR IGNORE INTO holiday_sync_meta(id, mode) VALUES(1, 'fallback');''')
        now = datetime.now().isoformat(timespec='seconds')
        synced = (conn.execute('SELECT synced_years FROM holiday_sync_meta WHERE id=1').fetchone()[0] or '').split(',')
        for year, entries in SEED.items():
            if str(year) in synced: continue
            for md, name in entries:
                conn.execute('INSERT OR IGNORE INTO holidays VALUES(?,?,?,?,?,?)', (f'{year}-{md[:2]}-{md[2:]}', name, year, int(md[:2]), 'fallback', now))

def list_holidays(year=None, month=None, db_path=None):
    ensure_holiday_tables(db_path)
    clauses, params = [], []
    if year is not None:
        clauses.append('year=?'); params.append(int(year))
    if month is not None:
        if not 1 <= int(month) <= 12: raise ValueError('월은 1~12여야 합니다.')
        clauses.append('month=?'); params.append(int(month))
    with get_conn(db_path) as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM holidays' + (' WHERE ' + ' AND '.join(clauses) if clauses else '') + ' ORDER BY locdate', params)]

def get_holiday_status(db_path=None):
    ensure_holiday_tables(db_path)
    with get_conn(db_path) as conn:
        result = dict(conn.execute('SELECT mode,last_synced_at,synced_years,last_error FROM holiday_sync_meta WHERE id=1').fetchone())
        result['holiday_count'] = conn.execute('SELECT COUNT(*) FROM holidays').fetchone()[0]
    result['has_env_key'] = bool(os.getenv('DATA_GO_KR_API_KEY'))
    return result

def _parse(content):
    try:
        doc = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        root = ElementTree.fromstring(content)
        code = root.findtext('.//resultCode') or root.findtext('.//returnReasonCode')
        if code not in ('00', '0000'): raise ValueError('공휴일 API 인증 또는 응답 오류')
        if root.find('.//body') is None: raise ValueError('공휴일 API 응답 형식 오류')
        items = [{child.tag: child.text for child in item} for item in root.findall('.//item')]
        total = root.findtext('.//totalCount')
        if total is not None and int(total) > len(items): raise ValueError('공휴일 API 결과 누락')
        return items
    response = doc.get('response', {})
    if str(response.get('header', {}).get('resultCode', '')) not in ('00', '0000'):
        raise ValueError('공휴일 API 인증 또는 응답 오류')
    body = response.get('body')
    if not isinstance(body, dict): raise ValueError('공휴일 API 응답 형식 오류')
    items = (body.get('items') or {}).get('item', []) if isinstance(body.get('items') or {}, dict) else []
    items = [items] if isinstance(items, dict) else items
    if not isinstance(items, list) or int(body.get('totalCount', len(items))) > len(items): raise ValueError('공휴일 API 결과 누락')
    return items

def sync_holidays(year=2026, api_key=None, db_path=None):
    year = int(year)
    if not 1 <= year <= 9999: raise ValueError('연도가 올바르지 않습니다.')
    ensure_holiday_tables(db_path)
    key = api_key or os.getenv('DATA_GO_KR_API_KEY')
    if not key:
        with get_conn(db_path) as conn:
            conn.execute("UPDATE holiday_sync_meta SET mode='fallback', last_error='' WHERE id=1")
        return {'ok': True, 'mode': 'fallback', 'message': FALLBACK_MESSAGE}
    try:
        response = requests.get(URL, params={'serviceKey': unquote(key), 'solYear': str(year), 'numOfRows': 100, '_type': 'json'}, timeout=15)
        response.raise_for_status()
        rows = _parse(response.content)
        if not isinstance(rows, list): raise ValueError('공휴일 API 응답 형식 오류')
        holidays = []
        for item in rows:
            if item.get('isHoliday') != 'Y': continue
            raw = str(item['locdate'])
            day = datetime.strptime(raw, '%Y%m%d').date()
            if day.year != year: raise ValueError('공휴일 API 연도 불일치')
            holidays.append((day.isoformat(), str(item['dateName']), year, day.month, 'live'))
        now = datetime.now().isoformat(timespec='seconds')
        with get_conn(db_path) as conn:
            conn.execute('DELETE FROM holidays WHERE year=?', (year,))
            conn.executemany('INSERT OR REPLACE INTO holidays VALUES(?,?,?,?,?,?)', [(*r, now) for r in holidays])
            old = conn.execute('SELECT synced_years FROM holiday_sync_meta WHERE id=1').fetchone()[0]
            years = sorted(set(filter(None, (old or '').split(','))) | {str(year)})
            conn.execute("UPDATE holiday_sync_meta SET mode='live',last_synced_at=?,synced_years=?,last_error='' WHERE id=1", (now, ','.join(years)))
        return {'ok': True, 'mode': 'live', 'year': year, 'count': len(holidays)}
    except (requests.RequestException, ValueError, KeyError, TypeError, ElementTree.ParseError):
        error = '공휴일 API 동기화 실패: 네트워크, 인증 또는 응답을 확인하세요.'
        with get_conn(db_path) as conn: conn.execute('UPDATE holiday_sync_meta SET last_error=? WHERE id=1', (error,))
        return {'ok': False, 'error': error}

def calc_business_days(from_date, to_date, db_path=None):
    start, end = date.fromisoformat(from_date), date.fromisoformat(to_date)
    # 시작일 제외, 종료일 포함. 지난 마감은 부호를 반대로 표시한다.
    sign = 1 if end >= start else -1
    lo, hi = (start, end) if sign == 1 else (end, start)
    holidays = {h['locdate']: h for h in list_holidays(db_path=db_path)}
    days = weekends = 0; excluded = []
    current = lo + timedelta(days=1)
    while current <= hi:
        if current.weekday() >= 5: weekends += 1
        elif current.isoformat() in holidays: excluded.append(holidays[current.isoformat()])
        else: days += 1
        current += timedelta(days=1)
    return {'business_days': sign * days, 'excluded_weekends': weekends, 'excluded_holidays': excluded}

def get_month_working_days(year, month, today_str=None, db_path=None):
    year, month = int(year), int(month)
    count = calendar.monthrange(year, month)[1]
    today = date.fromisoformat(today_str) if today_str else date.today()
    entries = list_holidays(year, month, db_path)
    holidays = {h['locdate'] for h in entries}
    work = [date(year, month, d) for d in range(1, count + 1) if date(year, month, d).weekday() < 5 and date(year, month, d).isoformat() not in holidays]
    passed = sum(d <= today for d in work)
    return {'year': year, 'month': month, 'total': len(work), 'elapsed': passed, 'remaining': len(work)-passed, 'holidays': entries}
