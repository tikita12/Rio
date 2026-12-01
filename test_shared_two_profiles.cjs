// 두 브라우저 프로필 공유 시험. 임시 DB·임시 공용 폴더·임시 포트만 쓴다. 외부(Slack) 요청은 서버에서 차단한다.
const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const { pathToFileURL } = require('url');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 18768;
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-share-'));
  const shared = path.join(temp, 'shared');
  const db = path.join(temp, 'test.db');
  const html = path.join(temp, 'test.html');
  fs.writeFileSync(html, fs.readFileSync(path.join(__dirname, 'RIO-AI-PM.html'), 'utf8').replaceAll('127.0.0.1:8765', '127.0.0.1:' + PORT));
  const py = `import os, requests
def blocked(*a, **k): raise requests.ConnectionError('시험: 외부 요청 차단')
requests.post = requests.get = blocked
import app
s = app.create_server(port=${PORT}, db_path=os.environ['RIO_TEST_DB'], start_scheduler=False)
app._slack_secret(os.environ['RIO_TEST_DB'], 'xoxb-test-0000')
s.serve_forever()`;
  const server = spawn('python', ['-c', py], { cwd: __dirname, env: { ...process.env, RIO_TEST_DB: db, RIO_SHARED_ROOT: shared }, stdio: 'ignore' });
  const browsers = [], errors = [];

  async function open(name) {
    const profile = path.join(temp, 'profile-' + name);
    const proc = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', 'about:blank'], { stdio: 'ignore' });
    browsers.push(proc);
    let port;
    for (let i = 0; i < 150 && !port; i++) { try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim(); } catch { await sleep(100); } }
    const tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    const ws = new WebSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
    let seq = 0; const pending = new Map(); const page = { offline: false };
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pending.has(m.id)) { const [r, j] = pending.get(m.id); pending.delete(m.id); m.error ? j(new Error(m.error.message)) : r(m.result); return; }
      if (page.offline) return;
      if (m.method === 'Runtime.exceptionThrown') errors.push(name + ' exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push(name + ' console: ' + m.params.args.map(a => a.value || a.description).join(' '));
      if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') errors.push(name + ' log: ' + m.params.entry.text + ' ' + (m.params.entry.url || ''));
    };
    const call = (method, params = {}) => new Promise((r, j) => { const id = ++seq; pending.set(id, [r, j]); ws.send(JSON.stringify({ id, method, params })); });
    page.js = async expression => {
      const r = await call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(name + ': ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      return r.result.value;
    };
    page.wait = async (expr, label) => {
      for (let i = 0; i < 150; i++) { try { if (await page.js(`Boolean(${expr})`)) return; } catch (_) {} await sleep(100); }
      throw new Error(`${name} 대기 시간 초과: ${label} ${JSON.stringify(errors)}`);
    };
    page.load = async () => {
      await call('Page.navigate', { url: pathToFileURL(html).href }); await sleep(300);
      await page.wait("document.readyState === 'complete' && typeof RIO === 'object' && (!document.getElementById('login-view').hidden || !document.getElementById('app-view').hidden)", '화면 표시');
      await page.js(`window.__notes = []; window.__downloads = []; notify = m => __notes.push(m); download = (c, n) => __downloads.push(n); true`);
    };
    page.login = async (user, pw) => {
      await page.js(`document.getElementById('username').value=${JSON.stringify(user)}; document.getElementById('password').value=${JSON.stringify(pw)}; document.getElementById('login-form').requestSubmit(); true`);
      await page.wait("!document.getElementById('app-view').hidden", user + ' 로그인');
    };
    await call('Runtime.enable'); await call('Log.enable'); await call('Page.enable');
    return page;
  }
  const sharedData = () => JSON.parse(fs.readFileSync(path.join(shared, 'rio-data.json'), 'utf8'));
  const noToken = p => p.js(`!JSON.stringify(Object.entries(localStorage)).includes('xoxb-') && !JSON.stringify(Object.entries(sessionStorage)).includes('xoxb-') && localStorage.getItem('rio-slack-token') === null`);

  try {
    for (let i = 0; i < 100; i++) { try { await fetch(`http://127.0.0.1:${PORT}/login`); break; } catch { await sleep(100); } }

    const a = await open('A');
    await a.load();
    assert.deepStrictEqual(await a.js(`[document.getElementById('username').value, document.getElementById('password').value, document.getElementById('login-view').textContent.includes('rio2026')]`), ['', '', false], '로그인 화면에 자동 입력·초기 비밀번호 없음');
    console.log('통과: 로그인 화면 자동 입력·초기 비밀번호 안내 없음');
    await a.js(`localStorage.setItem('rio-slack-token', 'xoxb-old-plain'); true`);
    await a.load();
    assert(await noToken(a), '옛 평문 토큰 삭제');
    await a.login('chulsoo', 'rio2026!');
    await a.wait("shared.state === 'connected' && shared.handle.server", 'A 자동 연결');
    assert(sharedData().projects.length > 0);
    console.log('통과: A 로그인만으로 서버 공유 자동 연결, 공용 파일 생성');

    await a.js(`store.tx(s => { s.projects.push({ ...s.projects[0], id: 'SHARE1', name: 'A가 만든 과제', participants: ['이영희'], updated_at: new Date().toISOString() }); }); syncNow(true)`);
    assert(sharedData().projects.some(p => p.id === 'SHARE1'));

    const b = await open('B');
    await b.load();
    await b.login('younghee', 'rio2026!');
    await b.wait("shared.state === 'connected' && store.read().projects.some(p => p.id === 'SHARE1')", 'B가 A의 과제를 봄');
    const first = await b.js(`({ d: __downloads, n: __notes })`);
    assert(first.d.some(n => n.startsWith('rio-pms-서버연결전-백업-')) && first.n.some(n => n.includes('백업 파일')), '처음 연결 백업·안내 ' + JSON.stringify(first));
    console.log('통과: B(다른 프로필)가 A의 과제를 보고, 처음 연결 때 기존 데이터 백업·안내');

    await b.js(`store.tx(s => { const p = s.projects.find(p => p.id === 'SHARE1'); p.client = 'B가 고침'; p.updated_at = new Date().toISOString(); p.updated_by = '이영희'; }); syncNow(true)`);
    await a.js('syncNow(true)');
    assert.strictEqual(await a.js(`store.read().projects.find(p => p.id === 'SHARE1').client`), 'B가 고침');
    console.log('통과: B의 수정이 A에 반영');

    await a.js(`api('/api/auth/change-password', { old_password: 'rio2026!', new_password: 'changed-9a!' }).then(() => syncNow(true))`);
    b.offline = true; // 로그아웃 순간 이미 보낸 조회는 401로 거절되는 것이 맞다
    await b.js(`document.getElementById('logout-btn').click(); true`);
    await b.wait("!document.getElementById('login-view').hidden && !window.rioServerToken", 'B 로그아웃');
    await sleep(500); b.offline = false;
    await b.login('chulsoo', 'changed-9a!');
    await b.wait("shared.state === 'connected' && window.rioServerToken", 'B가 바뀐 비밀번호로 서버 로그인');
    console.log('통과: A에서 바꾼 비밀번호로 B에서 로그인·서버 연결');

    await b.js(`document.querySelector('[data-tab="slack"]').click(); true`);
    await b.wait("document.getElementById('s-token').placeholder === '저장됨'", '저장됨 표시');
    assert.match(await b.js(`document.getElementById('s-token-note').textContent`), /^저장됨/);
    assert.strictEqual(await b.js(`document.getElementById('s-token').value`), '');
    assert(await noToken(a) && await noToken(b), '토큰이 브라우저 저장소에 없음');
    assert(!fs.readFileSync(path.join(shared, 'rio-data.json'), 'utf8').includes('xoxb-'), '공용 파일에 토큰 없음');
    console.log('통과: Slack 화면은 "저장됨"만 표시, 브라우저 저장소·공용 파일에 토큰 없음');
    assert.deepStrictEqual(errors, [], '서버 켜진 동안 콘솔 오류');
    console.log('통과: 서버 켜진 동안 콘솔 오류 0');

    a.offline = b.offline = true; // 서버를 끈 뒤의 연결 실패 로그는 예상된 것
    server.kill(); await sleep(800);
    await b.js(`store.tx(s => { s.projects.find(p => p.id === 'SHARE1').client = '서버 꺼짐 중 수정'; }); syncNow(true)`);
    assert.match(await b.js(`shared.error`), /이 브라우저에만 저장 중.*서버가 꺼져/);
    assert.strictEqual(await b.js(`store.read().projects.find(p => p.id === 'SHARE1').client`), '서버 꺼짐 중 수정');
    console.log('통과: 연결 중 서버가 꺼지면 브라우저에 저장하고 안내');

    const c = await open('C'); c.offline = true;
    await c.load();
    await c.login('chulsoo', 'rio2026!');
    await c.wait("__notes.some(n => n.includes('서버 공유에 연결하지 못했습니다') && n.includes('서버가 꺼져'))", '서버 꺼짐 안내');
    await c.js(`document.querySelector('[data-tab="slack"]').click(); true`);
    await c.wait("document.getElementById('s-token-note').textContent.includes('저장할 수 없습니다')", '토큰 저장 불가 안내');
    console.log('통과: 서버 꺼진 상태 로그인은 브라우저 저장 + 공유·토큰 저장 불가 안내');
  } finally {
    server.kill();
    for (const p of browsers) p.kill();
    await sleep(800);
    try { fs.rmSync(temp, { recursive: true, force: true }); } catch (_) {}
  }
})().catch(e => { console.error(e); process.exit(1); });
