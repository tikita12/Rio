// RIO-AI-PM.html 안의 핵심 로직 시험. 실행: node test_single_html.mjs  (파이썬이 있으면 원본과 결과를 비교)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const dir = fileURLToPath(new URL('.', import.meta.url));
const html = readFileSync(new URL('RIO-AI-PM.html', import.meta.url), 'utf8');
const scripts = [...html.matchAll(/<script(?: id="core")?>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const RIO = new Function(`${scripts[0]}\nreturn RIO;`)();
let count = 0;
async function test(name, fn) {
  try { await fn(); count++; console.log('통과', name); }
  catch (e) { process.exitCode = 1; console.log('실패', name, '\n', e); }
}

const NOW = new Date(2026, 10, 30, 10, 0, 0); // 2026-11-30(월)
const HASH = await RIO.hashPassword(RIO.INITIAL_PASSWORD);
const fresh = (now = NOW) => RIO.seed(HASH, now);
const clone = v => structuredClone(v);

function client(id, state = fresh(), file = null) {
  const box = { state: clone(state), mine: {}, session: null, token: '' };
  const store = {
    read: () => clone(box.state),
    mine: () => clone(box.mine),
    replace(s, m) { box.state = clone(s); box.mine = clone(m); },
    tx(fn) {
      const before = store.read(), after = store.read(), result = fn(after);
      for (const [k, at] of RIO.stampChanges(before, after, id)) box.mine[k] = at;
      box.state = after;
      return result;
    },
  };
  return { box, store, clientId: id, claimDelay: 1, file, getToken: () => box.token, setToken: v => box.token = v,
    session: { get: () => box.session, set: v => box.session = v }, fetch: async () => { throw new Error('네트워크 없음'); } };
}
const sharedFile = text => { const f = { text }; f.api = { read: async () => f.text, write: async t => { f.text = t; } }; return f; };

await test('외부 자원 없음 · 스크립트 두 개', () => {
  assert.equal(scripts.length, 2);
  assert.doesNotMatch(html, /(src|href)\s*=\s*["']https?:|@import|url\(\s*["']?https?:|jsdelivr/);
  new Function(scripts[1]);
});

await test('비밀번호 해시', async () => {
  assert.match(HASH, /^pbkdf2_sha256\$[0-9a-f]{32}\$[0-9a-f]{64}$/);
  assert.ok(await RIO.verifyPassword('rio2026!', HASH));
  assert.ok(!await RIO.verifyPassword('틀림', HASH));
});

await test('초기 데이터와 백업 검증', () => {
  const s = fresh();
  assert.deepEqual([s.users.length, s.projects.length, s.stages.length, s.checklist.length], [6, 15, 90, 11]);
  RIO.validateState(JSON.parse(RIO.serialize(s)));
  assert.throws(() => RIO.parseShared('{'), /읽을 수 없습니다/);
  assert.throws(() => RIO.validateState({ ...s, projects: [{ ...s.projects[0], id: '"><img>' }] }), /형식/);
  assert.doesNotMatch(RIO.serialize(s), /rio2026!|xoxb-/);
});

await test('영업일(공휴일·주말·지난 마감)', () => {
  const s = fresh();
  assert.equal(RIO.businessDays(s, '2026-11-30', '2026-11-30').business_days, 0);
  assert.equal(RIO.businessDays(s, '2026-09-23', '2026-09-28').business_days, 1); // 추석 연휴 제외
  assert.equal(RIO.businessDays(s, '2026-12-02', '2026-11-30').business_days, -2);
  assert.throws(() => RIO.businessDays(s, '2026-02-30', '2026-03-01'), RangeError);
});

await test('진행률과 답글 해석', async () => {
  const c = client('a');
  const run = await RIO.runDailyCheck(c, true, NOW);
  assert.deepEqual(run.proposals.map(p => [p.project_id, p.stage_name, p.proposed_status]).sort(),
    [['201', '설계', 'complete'], ['202', '설치', 'complete'], ['203', '테스트', 'delayed']]);
  const id = pid => run.proposals.find(p => p.project_id === pid).confirmation_id;
  const r = c.store.tx(s => RIO.submitReply(s, id('201'), '직원', '확인 완료', NOW));
  assert.equal(r.decision, 'applied');
  assert.equal(c.box.state.projects.find(p => p.id === '201').progress, 79); // 62 + 100/6
  assert.ok(c.box.state.checklist.filter(x => x.project_id === '201' && x.stage_name === '설계').every(x => x.done));
  assert.equal(c.store.tx(s => RIO.submitReply(s, id('201'), '직원', '확인', NOW)).ok, false);
  assert.equal(c.store.tx(s => RIO.submitReply(s, id('202'), '직원', '수정: 지연', NOW)).decision, 'modified');
  assert.equal(c.store.tx(s => RIO.submitReply(s, id('203'), '직원', '보류', NOW)).decision, 'rejected');
  assert.equal(RIO.interpretReply('글쎄요', 'complete'), null);
  assert.deepEqual(RIO.interpretReply('네', 'delayed'), { decision: 'applied', status: 'delayed' });
});

await test('체크리스트: 배정자·마감일·완료 시각', () => {
  const s = fresh(), user = s.users[0];
  assert.deepEqual([s.checklist[2].assignee, s.checklist[2].due_on, s.checklist[2].completed_at], ['김철수', '2026-12-02', '']);
  assert.equal(RIO.toggleChecklist(s, 3, user, true, NOW).item.completed_at, '2026-11-30 10:00:00');
  assert.equal(RIO.toggleChecklist(s, 3, user, true, new Date(2026, 10, 30, 11)).item.completed_at, '2026-11-30 10:00:00');
  assert.equal(RIO.toggleChecklist(s, 3, user, false, NOW).item.completed_at, '');
});

await test('분석기: 모호하면 제안하지 않음', () => {
  const p = fresh().projects;
  assert.equal(RIO.ruleAnalysis('201, 203 설계 완료', p), null);
  assert.equal(RIO.ruleAnalysis('201 설계와 개발 완료', p), null);
  assert.equal(RIO.ruleAnalysis('2010 설계 완료', p), null);
  assert.equal(RIO.ruleAnalysis('P비전검사 테스트 지연', p).project_id, '203');
});

await test('보고서 생성: 외부 자원 없음 · 모든 글자 이스케이프', () => {
  const s = fresh();
  s.projects[0].name = '<script>alert(1)</script>"&';
  const e = RIO.recordReport(s, 'late', NOW);
  const out = RIO.reportHtml(e.data, e.created_at, e.kind);
  assert.equal(e.name, '주간보고서-2026-11-30.html');
  assert.match(out, /지연 생성/);
  assert.match(out, /&lt;script&gt;alert\(1\)&lt;\/script&gt;&quot;&amp;/);
  assert.doesNotMatch(out, /<script|https?:\/\//);
  for (let i = 0; i < 7; i++) RIO.recordReport(s, 'manual', NOW);
  assert.equal(s.reportHistory.length, 5);
});

await test('보고서 예약 회차 판단', () => {
  const sc = { enabled: 1, weekday: 5, time: '17:00', since: '2026-11-01 00:00:00', last_key: '' };
  const at = (d, h, m = 0) => new Date(2026, 10, d, h, m); // 11/27(금)
  assert.equal(RIO.reportDue(sc, at(27, 16, 59), at(27, 9)), null);
  assert.deepEqual(RIO.reportDue(sc, at(27, 17, 0), at(27, 9)), { key: '2026-11-27 17:00', late: false });
  assert.equal(RIO.reportDue(sc, at(28, 10), at(28, 10)).late, true);
  assert.ok(RIO.reportDue(sc, at(29, 17), at(29, 17)));            // 48시간 정각
  assert.equal(RIO.reportDue(sc, at(29, 17, 1), at(29, 17, 1)), null); // 48시간 초과
  assert.equal(RIO.reportDue({ ...sc, last_key: '2026-11-27 17:00' }, at(27, 18), at(27, 9)), null);
  assert.equal(RIO.reportDue({ ...sc, since: '2026-11-27 17:30:00' }, at(27, 18), at(27, 9)), null);
  assert.equal(RIO.reportDue({ ...sc, enabled: 0 }, at(27, 18), at(27, 9)), null);
  const s = fresh(); s.reportSchedule = { ...s.reportSchedule, ...sc };
  assert.equal(RIO.runReportSchedule(s, at(27, 17), at(27, 9)).kind, 'auto');
  assert.equal(RIO.runReportSchedule(s, at(27, 17, 1), at(27, 9)), null);
});

await test('Slack 예약 판단과 놓친 날 한 번', () => {
  const cfg = { enabled: 1, daily_time: '17:30', last_run_date: '', since: '2026-11-01 00:00:00' };
  assert.equal(RIO.slackDue(cfg, new Date(2026, 10, 30, 17, 30)), '2026-11-30');
  assert.equal(RIO.slackDue(cfg, new Date(2026, 10, 30, 9, 0)), '2026-11-29');
  assert.equal(RIO.slackDue({ ...cfg, last_run_date: '2026-11-29' }, new Date(2026, 10, 30, 9, 0)), null);
  assert.equal(RIO.slackDue({ ...cfg, last_run_date: '2026-11-30' }, new Date(2026, 10, 30, 18, 0)), null);
});

/* ── 공유 파일: 합치기 ── */
const edit = (c, fn, wait = 0) => { const from = Date.now(); while (Date.now() - from < wait); c.store.tx(fn); };
async function pair() {
  const base = fresh(), f = sharedFile(RIO.serialize(base));
  const a = client('A', base, f.api), b = client('B', base, f.api);
  return { a, b, f };
}
const item = (c, i) => c.box.state.checklist.find(x => x.id === i);

await test('합치기: 서로 다른 항목 수정은 둘 다 남음', async () => {
  const { a, b } = await pair();
  edit(a, s => { s.checklist[2].done = 1; });
  edit(b, s => { s.checklist[3].done = 1; });
  await RIO.syncShared(a); const rb = await RIO.syncShared(b); const ra = await RIO.syncShared(a);
  for (const c of [a, b]) { assert.equal(item(c, 3).done, 1); assert.equal(item(c, 4).done, 1); }
  assert.deepEqual([ra.conflicts.length, rb.conflicts.length], [0, 0]);
});

await test('합치기: 같은 항목은 늦은 쪽이 이기고 진 쪽에 알림', async () => {
  const { a, b } = await pair();
  edit(a, s => { s.checklist[0].title = 'A가 고침'; });
  edit(b, s => { s.checklist[0].title = 'B가 고침'; }, 5);
  await RIO.syncShared(a); const rb = await RIO.syncShared(b); const ra = await RIO.syncShared(a);
  assert.equal(item(a, 1).title, 'B가 고침');
  assert.equal(rb.conflicts.length, 0);
  assert.deepEqual(ra.conflicts.map(c => [c.table, c.by]), [['checklist', 'B']]);
  assert.equal((await RIO.syncShared(a)).conflicts.length, 0); // 알림은 한 번
});

await test('합치기: 상대 수정을 보고 고치면 충돌 아님 · 순서 무관 · 삭제 표시', async () => {
  const { a, b } = await pair();
  edit(a, s => { s.checklist[0].title = '첫 수정'; });
  await RIO.syncShared(a); await RIO.syncShared(b);
  edit(b, s => { s.checklist[0].title = '이어서 수정'; });
  await RIO.syncShared(b);
  assert.equal((await RIO.syncShared(a)).conflicts.length, 0);
  edit(a, s => { s.checklist = s.checklist.filter(x => x.id !== 5); });
  await RIO.syncShared(a); await RIO.syncShared(b);
  assert.equal(item(b, 5), undefined);
  assert.equal(RIO.serialize(RIO.mergeState(a.box.state, b.box.state)), RIO.serialize(RIO.mergeState(b.box.state, a.box.state)));
});

await test('합치기: 두 사람이 같은 알림을 만들어도 하나', async () => {
  const { a, b } = await pair();
  a.store.tx(s => RIO.refreshNotifications(s, NOW)); b.store.tx(s => RIO.refreshNotifications(s, NOW));
  const n = a.box.state.notifications.length;
  await RIO.syncShared(a); await RIO.syncShared(b); await RIO.syncShared(a);
  assert.equal(a.box.state.notifications.length, n);
});

await test('공유 파일: 보고서·Slack 예약 회차는 한 번만', async () => {
  const { a, b, f } = await pair();
  edit(a, s => { Object.assign(s.reportSchedule, { enabled: 1, weekday: 5, time: '17:00', since: '2026-11-01 00:00:00' }); Object.assign(s.slackConfig, { since: '2026-11-01 00:00:00' }); });
  await RIO.syncShared(a); await RIO.syncShared(b);
  const now = new Date(2026, 10, 27, 17, 31), opened = new Date(2026, 10, 27, 9);
  const reports = await Promise.all([a, b].map(c => RIO.scheduledReport(c, now, opened)));
  assert.equal(reports.filter(Boolean).length, 1);
  const slack = await Promise.all([a, b].map(c => RIO.scheduledSlack(c, now)));
  assert.equal(slack.filter(Boolean).length, 1);
  await RIO.syncShared(a); await RIO.syncShared(b);
  assert.equal(RIO.parseShared(f.text).reportHistory.length, 1);
  assert.equal(RIO.parseShared(f.text).confirmations.length, 3);
});

await test('다른 데이터 파일이면 파일을 따름', async () => {
  const f = sharedFile(RIO.serialize(fresh())), c = client('C', fresh(), f.api);
  await RIO.syncShared(c);
  assert.equal(c.box.state.dataset_id, JSON.parse(f.text).dataset_id);
});

await test('경로: 로그인 · 권한 · 비밀번호 변경 · 토큰 위치', async () => {
  const c = client('A');
  await assert.rejects(RIO.route(c, '/api/dashboard'), e => e.status === 401);
  await assert.rejects(RIO.route(c, '/api/auth/login', { username: 'ceo', password: 'x' }), e => e.status === 401);
  await RIO.route(c, '/api/auth/login', { username: 'minjun', password: 'rio2026!' });
  await assert.rejects(RIO.route(c, '/api/users', { username: 'x1' }), e => e.status === 403);
  await assert.rejects(RIO.route(c, '/api/slack/token', { token: 'xoxb-test' }), e => e.status === 403);
  await RIO.route(c, '/api/auth/change-password', { old_password: 'rio2026!', new_password: 'newpass1' });
  await RIO.route(c, '/api/auth/me');
  await RIO.route(c, '/api/auth/logout', {});
  await RIO.route(c, '/api/auth/login', { username: 'ceo', password: 'rio2026!' });
  c.setToken = async v => { c.box.token = v; return v ? { ok: true, team: 'T', bot: 'bot' } : { ok: true, removed: true }; };
  c.slackCall = async method => {
    if (method === 'conversations.open') return { ok: true, channel: { id: 'D99999' } };
    if (method === 'chat.postMessage') return { ok: true, ts: '1700000000.000100' };
    throw new Error('unexpected method: ' + method);
  };
  await RIO.route(c, '/api/slack/token', { token: 'xoxb-test-token' });
  assert.equal(c.box.token, 'xoxb-test-token');
  assert.doesNotMatch(RIO.serialize(c.box.state), /xoxb-|newpass1/);
  // 대표 Slack ID가 더미(U_CEO)이면 DM 불가, 실제 ID 설정 후에는 전송 가능
  assert.equal((await RIO.route(c, '/api/report/schedule')).ceo_slack_ready, false);
  await assert.rejects(RIO.route(c, '/api/report/send-ceo', {}), e => e.status === 400);
  await RIO.route(c, '/api/users/1/slack-id', { slack_user_id: 'U012AB3CD45' });
  assert.equal((await RIO.route(c, '/api/report/schedule')).ceo_slack_ready, true);
  const dm = await RIO.route(c, '/api/report/send-ceo', {});
  assert.equal(dm.ok, true);
  assert.equal(dm.channel, 'D99999');
});

/* ── 파이썬 원본과 비교 ── */
const TEXTS = ['201 설계 완료', '203 P비전검사 조명 모듈 입고 지연으로 테스트 단계 2일 지연', 'P금형 설치 확인서 받아 설치 완료', '205 개발 착수', '201 설계', '201 202 설계 완료',
  '207 테스트 결과서 통과', '품질AI 개발 시작', '210 안정화 승인', '299 설계 완료', '1201 설계 완료', '211 설계 밀렸고 완료 못함', 'P비전검사 테스트 차질'];
const REPLIES = ['확인', '완료', '네', 'ㅇㅇ', '맞아요', '반영해 주세요', '보류', '아니요', '미반영', '수정: 진행중', '수정: 지연', '수정: 완료', '수정', '지연', '진행중', '진행 중', '글쎄요'];
const PAIRS = [['2026-11-30', '2026-12-31'], ['2026-09-23', '2026-09-28'], ['2026-12-31', '2027-01-05'], ['2027-02-01', '2027-02-12'], ['2026-12-10', '2026-11-20'], ['2026-05-01', '2026-05-01']];
const PY = `
import json, os, sys, tempfile
from datetime import date
import db, holiday_service as h, slack_agent as a, app, notifications as n
for k in ('SLACK_BOT_TOKEN','OPENAI_API_KEY','ANTHROPIC_API_KEY','DATA_GO_KR_API_KEY'): os.environ[k] = ''
arg = json.loads(sys.stdin.buffer.read().decode('utf-8'))
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    path = os.path.join(d, 't.db'); db.init_db(path)
    out = {}
    out['holidays'] = [[x['locdate'], x['name']] for x in h.list_holidays(db_path=path)]
    out['business'] = [h.calc_business_days(f, t, path)['business_days'] for f, t in arg['pairs']]
    out['months'] = [[h.get_month_working_days(y, m, '2026-11-30', path)[k] for k in ('total','elapsed','remaining')] for y in (2026, 2027) for m in range(1, 13)]
    dash = app.dashboard(path)
    out['dash'] = {k: dash[k] for k in ('summary','stage_progress','workload','deadlines','checklist')}
    r = app.weekly_report(path)
    out['report'] = {k: r[k] for k in ('period','kpi','completed','in_progress','attention','summary')}
    projects = [{'id': p['id'], 'name': p['name']} for p in dash['projects']]
    out['rules'] = [a._rule_analysis(t, projects) for t in arg['texts']]
    n.ensure_notification_tables(path)
    out['notify'] = n.refresh_notifications(path)['by_category']
    replies = []
    for i, text in enumerate(arg['replies']):
        p = os.path.join(d, 'r%d.db' % i); db.init_db(p)
        ids = {x['project_id']: x['confirmation_id'] for x in a.run_daily_check(db_path=p)['proposals']}
        res = a.submit_slack_reply(ids[arg['pids'][i % 3]], 'staff', text, p)
        res.pop('confirmation_id', None)
        replies.append(res)
    out['replies'] = replies
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))
`;
let py = null;
const pids = ['201', '202', '203'];
try {
  py = JSON.parse(execFileSync('python', ['-c', PY], { cwd: dir, input: JSON.stringify({ texts: TEXTS, replies: REPLIES, pairs: PAIRS, pids }),
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 1 << 24 }).toString('utf8'));
} catch (e) { console.log('확인 못 함: 파이썬 원본 비교를 실행하지 못했습니다.', String(e.stderr || e.message)); process.exitCode = 1; }

if (py) {
  const now = new Date(), s = fresh(now); // 원본은 오늘 날짜를 쓴다
  const pick = (o, keys) => Object.fromEntries(keys.map(k => [k, o[k]]));
  await test('원본 비교: 공휴일·영업일·월 근무일', () => {
    assert.deepEqual(RIO.listHolidays(s).map(h => [h.locdate, h.name]), py.holidays);
    assert.deepEqual(PAIRS.map(([f, t]) => RIO.businessDays(s, f, t).business_days), py.business);
    assert.deepEqual([2026, 2027].flatMap(y => Array.from({ length: 12 }, (_, i) => RIO.monthWorkingDays(s, y, i + 1, '2026-11-30'))).map(m => [m.total, m.elapsed, m.remaining]), py.months);
  });
  await test('원본 비교: 대시보드', () => assert.deepEqual(pick(RIO.dashboard(s, now), Object.keys(py.dash)), py.dash));
  // 9차-B: 기간·요약은 월~금 한 주 기준으로 바뀌어 원본(최근 7일)과 비교하지 않는다.
  await test('원본 비교: 주간 보고서', () => { const r = RIO.weeklyReport(s, now), { period, summary, ...same } = py.report; assert.deepEqual(pick(r, Object.keys(same)), same);
    const [from, to] = r.period.split(' ~ ').map(d => new Date(d + 'T00:00:00Z')); assert.equal(from.getUTCDay(), 1); assert.equal(to - from, 4 * 86400000); assert.match(r.summary, /해당 주 활동 \d+건/); });
  await test(`원본 비교: Slack 분석기 ${TEXTS.length}건`, () => assert.deepEqual(TEXTS.map(t => RIO.ruleAnalysis(t, s.projects)), py.rules));
  await test('원본 비교: 알림 분류별 개수', () => assert.deepEqual(RIO.refreshNotifications(clone(s), now).by_category, py.notify));
  await test(`원본 비교: 답글 해석·반영 ${REPLIES.length}건`, async () => {
    const mine = [];
    for (const [i, text] of REPLIES.entries()) {
      const c = client('p', fresh(now));
      const run = await RIO.runDailyCheck(c, true, now);
      const cid = run.proposals.find(p => p.project_id === pids[i % 3]).confirmation_id;
      const res = c.store.tx(st => RIO.submitReply(st, cid, 'staff', text, now));
      delete res.confirmation_id;
      mine.push(res);
    }
    assert.deepEqual(mine, py.replies);
  });
}
console.log(`\n통과 ${count}건${process.exitCode ? ' · 실패 있음' : ' · 모두 통과'}`);
