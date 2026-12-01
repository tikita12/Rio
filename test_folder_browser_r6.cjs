const assert = require('node:assert/strict');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const APP_HTML = path.join(__dirname, 'RIO-AI-PM.html');
const OUT_DIR = path.resolve(__dirname, '..');
const CAPTURE = process.argv.includes('--capture');
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';

async function runChromeE2E() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-r4-chrome-'));
  const profile = path.join(temp, 'profile');
  const proc = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'
  ], { stdio: 'ignore' });

  const sharedRoot = path.join(temp, 'shared');
  const pythonCode = 'import app,os; app.create_server(port=18765,db_path=os.environ["RIO_TEST_DB"],start_scheduler=False).serve_forever()';
  const server = spawn('python', ['-c', pythonCode], {cwd: __dirname, env: {...process.env, RIO_TEST_DB: path.join(temp, 'test.db'), RIO_SHARED_ROOT: sharedRoot}, stdio: 'ignore'});
  const errors = [];
  let ws;
  try {
    let port;
    for (let i = 0; i < 120; i++) {
      try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim(); break; }
      catch { await new Promise(r => setTimeout(r, 100)); }
    }
    assert(port, 'Chrome 시작 실패');
    const tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    ws = new WebSocket(tabs[0].webSocketDebuggerUrl);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });

    let seq = 0;
    const pending = new Map();
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pending.has(m.id)) {
        const [resolve, reject] = pending.get(m.id);
        pending.delete(m.id);
        m.error ? reject(new Error(m.error.message)) : resolve(m.result);
      } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
        errors.push('console.error: ' + (m.params.args || []).map(a => a.value || a.description || '').join(' '));
      } else if (m.method === 'Runtime.exceptionThrown') {
        errors.push('exception: ' + (m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text || 'unknown'));
      } else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
        errors.push('log.error: ' + m.params.entry.text);
      }
    };
    const call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, [resolve, reject]);
      ws.send(JSON.stringify({ id, method, params }));
    });
    const evalJS = async (expression) => {
      const r = await call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error('eval error: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      return r.result.value;
    };
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    const shot = async (filePath) => {
      const res = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
      fs.writeFileSync(filePath, Buffer.from(res.data, 'base64'));
    };

    await call('Runtime.enable');
    await call('Log.enable');
    await call('Page.enable');
    await call('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    const testHtml = path.join(temp, 'test.html');
    fs.writeFileSync(testHtml, fs.readFileSync(APP_HTML, 'utf8').replaceAll('127.0.0.1:8765', '127.0.0.1:18765'));
    for (let i = 0; i < 100; i++) { try { await fetch('http://127.0.0.1:18765/'); break; } catch { await sleep(100); } }
    await call('Page.navigate', { url: pathToFileURL(testHtml).href });

    const waitFor = async (expr, label, timeoutMs = 15000) => {
      const start = Date.now();
      while (Date.now() - start < timeoutMs) {
        if (await evalJS(`Boolean(${expr})`)) return;
        await sleep(150);
      }
      throw new Error(`대기 시간 초과: ${label} (errors=${JSON.stringify(errors)})`);
    };

    await waitFor("!document.getElementById('login-view').hidden", '로그인 화면 표시');

    // 로그인 (chulsoo / rio2026!)
    await evalJS(`(() => {
      document.getElementById('username').value = 'younghee';
      document.getElementById('password').value = 'rio2026!';
      document.getElementById('login-form').requestSubmit();
    })()`);
    await waitFor("!document.getElementById('app-view').hidden", '앱 로그인 완료');

    await evalJS(`document.querySelector('[data-tab="folders"]').click()`);
    await waitFor("document.getElementById('pf-create-form') && !document.getElementById('pf-create-form').hidden", '자동 폴더 준비');
    await waitFor('projectFolder.server', '서버 연결');
    assert(await evalJS(`document.querySelector('.pf-topbar #pf-create-form') && !document.getElementById('project-folder-permission').offsetParent && document.querySelectorAll('#project-folder-list [data-folder-action=complete]').length > 1`), '사원 생성 및 전체 완료 버튼');
    await evalJS(`(() => { const f = document.getElementById('pf-create-form'); f.elements.name.value = '\uC2E4\uC81C \uC5F0\uB3D9 \uC2DC\uD5D8'; f.elements.id.value = 'R6TEST'; f.requestSubmit(); })()`);
    await waitFor("document.querySelector('[data-folder-row=\"R6TEST\"]')", '프로젝트 행');
    const active = path.join(sharedRoot, 'R6TEST_실제 연동 시험');
    for (let i = 0; i < 100 && !fs.existsSync(active); i++) await sleep(100);
    if (!fs.existsSync(active)) console.log('상태:', await evalJS(`({status:document.getElementById('project-folder-status').textContent, notice:document.getElementById('pf-notice')?.textContent, row:document.querySelector('[data-folder-row="R6TEST"]')?.textContent})`), 'errors:', errors);
    assert(fs.existsSync(active), '실제 프로젝트 폴더 생성');
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
    const pdf = Buffer.from('%PDF-1.4\n%\x80\xff\n%%EOF', 'binary');
    fs.writeFileSync(path.join(active, 'sample.png'), png);
    fs.writeFileSync(path.join(active, 'sample.pdf'), pdf);
    await evalJS(`document.querySelector('[data-folder-row="R6TEST"] [data-folder-action="toggle"]').click()`);
    await waitFor(`Array.from(document.querySelectorAll('[data-folder-drawer="R6TEST"] button')).some(x=>x.textContent.includes('sample.png'))`, '파일 목록');
    await evalJS(`Array.from(document.querySelectorAll('[data-folder-drawer="R6TEST"] button')).find(x=>x.textContent.includes('sample.png')).click()`);
    await waitFor(`document.querySelector('[data-folder-drawer="R6TEST"] .pf-preview img')?.complete`, '이미지 미리보기');
    const imageBytes = await evalJS(`document.querySelector('[data-folder-drawer="R6TEST"] .pf-preview img').src.split(',')[1]`);
    assert.equal(imageBytes, png.toString('base64'), '이미지 바이트 보존');
    await evalJS(`Array.from(document.querySelectorAll('[data-folder-drawer="R6TEST"] button')).find(x=>x.textContent.includes('sample.pdf')).click()`);
    await waitFor(`document.querySelector('[data-folder-drawer="R6TEST"] .pf-preview a[download="sample.pdf"]')`, 'PDF 내려받기');
    const pdfBytes = await evalJS(`(async()=>{const f=await serverFile('R6TEST_실제 연동 시험/sample.pdf').getFile(); return btoa(String.fromCharCode(...new Uint8Array(await f.arrayBuffer())));})()`);
    assert.equal(pdfBytes, pdf.toString('base64'), 'PDF 바이트 보존');
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R6-FOLDER-PC-2026-12-01.png'));
    await call('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: true });
    await sleep(300);
    const dims = await evalJS('({w: innerWidth, sw: document.documentElement.scrollWidth})');
    assert(dims.sw <= 360, `360px 가로 넘침 ${dims.sw}`);
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R6-FOLDER-360-2026-12-01.png'));
    await evalJS(`document.querySelector('[data-folder-row="R6TEST"] [data-folder-action="complete"]').click()`);
    await waitFor("document.getElementById('ask-ok') && !document.getElementById('ask-ok').closest('[hidden]')", '완료 확인');
    await evalJS(`document.getElementById('ask-ok').click()`);
    for (let i = 0; i < 100 && fs.existsSync(active); i++) await sleep(100);
    assert(!fs.existsSync(active), '완료 후 진행 폴더 이동');
    const done = path.join(sharedRoot, '완료');
    const years = fs.readdirSync(done);
    assert(years.some(y => fs.readdirSync(path.join(done, y)).some(n => n.startsWith('R6TEST_실제 연동 시험_완료-'))), '완료 폴더 확인');
    assert.equal(await evalJS(`store.read().projects.find(p=>p.id==='R6TEST').status`), 'complete', '앱 완료 상태');
    await evalJS(`document.getElementById('pf-archived-details').open=true; document.querySelector('[data-folder-row="R6TEST"] [data-folder-action="restore"]').click()`);
    await waitFor("document.getElementById('ask-ok') && !document.getElementById('ask-ok').closest('[hidden]')", '복원 확인');
    await evalJS(`document.getElementById('ask-ok').click()`);
    for (let i=0;i<100 && !fs.existsSync(active);i++) await sleep(100);
    assert(fs.existsSync(active), '폴더 복원');
    await waitFor(`store.read().projects.find(p=>p.id==='R6TEST').status === 'progress'`, '앱 상태 복원');
    const archivedTest = path.join(temp, 'archived-test');
    assert(!fs.existsSync(archivedTest), '시험 보관 위치 중복 없음');
    fs.renameSync(active, archivedTest);
    assert.deepEqual(errors, [], '콘솔 오류');
    console.log('통과: 실제 서버와 디스크 생성·완료 이동, PC/360 캡처, 가로 넘침 0, 콘솔 오류 0');
  } finally {
    if (ws) ws.close();
    proc.kill();
    if (server) server.kill();
  }
}
runChromeE2E().catch(e => { console.error(e); process.exitCode = 1; });
