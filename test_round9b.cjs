// 9차-B: 보고 기간 통일 · 기타 업무 · 가져오기 중복 없음 · 진척 값 · 최근 수정 한국 시간 · 서버 꺼짐 버튼
// 격리 Chrome + 임시 복사본(8765 → 빈 포트). `--capture`면 상위 폴더에 RIO-R9B-*.png 저장.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const OUT = path.resolve(__dirname, '..'), CAPTURE = process.argv.includes('--capture');
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const delay = ms => new Promise(r => setTimeout(r, ms));

async function checkUser(username, suffix) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-r9b-')), profile = path.join(temp, 'profile'), html = path.join(temp, 'app.html');
  fs.writeFileSync(html, fs.readFileSync(path.join(__dirname, 'RIO-AI-PM.html'), 'utf8').replaceAll('127.0.0.1:8765', '127.0.0.1:9'));
  const proc = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
  let ws; const errors = [];
  try {
    let port;
    for (let i = 0; i < 150 && !port; i++) { try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim(); } catch {} if (!port) await delay(100); }
    assert(port, 'Chrome 시작 실패');
    const tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    ws = new WebSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl);
    await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = bad; });
    let seq = 0; const pending = new Map();
    ws.onmessage = e => {
      const m = JSON.parse(e.data), p = m.params;
      if (m.id && pending.has(m.id)) { const [ok, bad] = pending.get(m.id); pending.delete(m.id); m.error ? bad(new Error(m.error.message)) : ok(m.result); }
      else if (m.method === 'Runtime.consoleAPICalled' && p.type === 'error') errors.push(p.args.map(a => a.value || a.description || '').join(' '));
      else if (m.method === 'Runtime.exceptionThrown') errors.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text);
      // 서버가 꺼진 상황 자체를 시험하므로 빈 포트 연결 거부 기록만 제외한다.
      else if (m.method === 'Log.entryAdded' && p.entry.level === 'error' && !String(p.entry.url).startsWith('http://127.0.0.1:9/')) errors.push(p.entry.text + ' ' + (p.entry.url || ''));
    };
    const call = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; pending.set(id, [ok, bad]); ws.send(JSON.stringify({ id, method, params })); });
    const js = async expression => { const r = await call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
    const wait = async (expr, label) => { for (let i = 0; i < 150; i++) { if (await js(`Boolean(${expr})`)) return; await delay(100); } throw Error(`대기 실패: ${label}; ${JSON.stringify(errors)}`); };
    const shoot = async name => {
      for (const [size, width, height] of [['PC', 1280, 900], ['360', 360, 800]]) {
        await call('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false }); await delay(300);
        const d = await js('({w:innerWidth,s:document.documentElement.scrollWidth})'); assert.ok(d.s <= d.w, `${name} ${size} 가로 넘침 ${JSON.stringify(d)}`);
        if (CAPTURE) { const m = await call('Page.getLayoutMetrics'); const s = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: Math.max(height, Math.ceil(m.contentSize.height)), scale: 1 } });
          fs.writeFileSync(path.join(OUT, `RIO-R9B-${name}-${size}-2026-12-01${suffix}.png`), Buffer.from(s.data, 'base64')); }
      }
    };
    await call('Runtime.enable'); await call('Log.enable'); await call('Page.enable');
    await call('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await call('Page.navigate', { url: pathToFileURL(html).href });
    await wait("document.getElementById('login-view') && !document.getElementById('login-view').hidden", '로그인');
    await js(`document.getElementById('username').value=${JSON.stringify(username)};document.getElementById('password').value='rio2026!';document.getElementById('login-form').requestSubmit()`);
    await wait("!document.getElementById('app-view').hidden", '앱');

    // 가져오기: 내일 마감인 진행중·미시작·완료 항목, 프로젝트 없음
    await js(`store.tx(s=>{const d=n=>RIO.numDay(RIO.dayNum(RIO.isoDate(new Date()))+n);for(const c of s.checklist){c.done=1;c.completed_at='';}s.todos=s.todos.filter(t=>t.owner_id!==me.id);s.journals=s.journals.filter(j=>j.user_id!==me.id);
      [['진행 항목','progress',0],['미시작 항목','todo',0],['완료 항목','todo',1]].forEach(([title,task_status,done],i)=>s.todos.push({id:900+i,owner_id:me.id,title,task_status,done,due_date:d(1),project_id:'',completed_at:done?new Date().toISOString():''}));})`);
    await js(`document.querySelector('[data-tab="tasks"]').click()`);
    await js(`document.querySelector('[data-task-view="journals"]').click()`);
    await wait("document.getElementById('tj-pull-work')", '업무일지');
    const rows = await js(`(()=>{const click=()=>document.getElementById('tj-pull-work').click();click();click();return [...document.querySelectorAll('#tj-journal [data-kind=today],#tj-journal [data-kind=plans]')].map(r=>({kind:r.dataset.kind,text:r.querySelector('[data-key=text]').value,progress:r.querySelector('[data-key=progress]')?.value}))})()`);
    const of = t => rows.filter(r => r.text.startsWith(t));
    for (const [title, kind, progress] of [['진행 항목', 'today', '50'], ['완료 항목', 'today', '100'], ['미시작 항목', 'plans', undefined]]) {
      assert.equal(of(title).length, 1, `${title} 한 번만: ${JSON.stringify(rows)}`); assert.equal(of(title)[0].kind, kind, title); assert.equal(of(title)[0].progress, progress, title);
    }
    assert.deepEqual(await js(`[RIO.journalDraft(store.read(),me,RIO.isoDate(new Date())).tomorrow_text.includes('진행 항목')]`), [false], '자동 초안 내일 계획에 진행중 없음');
    await shoot('JOURNAL');
    await js(`document.getElementById('tj-journal').requestSubmit()`); await delay(300);

    // 카드에서 일지에 넣기: 프로젝트 진행률이 아니라 내 체크리스트 진척
    const card = await js(`(()=>{let pid;store.tx(s=>{pid=s.projects.find(p=>p.progress===62).id;s.checklist=s.checklist.filter(c=>!(c.project_id===pid&&c.assignee===me.name));[1,0].forEach((done,i)=>s.checklist.push({...s.checklist[0],id:950+i,project_id:pid,assignee:me.name,title:'카드 시험 '+i,done}));s.journals=s.journals.filter(j=>j.user_id!==me.id);});journalEditing=false;journalAddCardToJournal(pid);return RIO.journalTable(store.read(),store.read().journals.find(j=>j.user_id===me.id)).today.find(r=>r.project_id===pid&&r.text===store.read().projects.find(p=>p.id===pid).name).progress})()`);
    assert.equal(card, '50');

    // 보고서: 위·일지 기간 동일(월~금), 지난주 선택, 기타 업무
    await js(`document.querySelector('[data-tab="report"]').click()`);
    await wait("document.querySelector('#report-body')?.textContent.includes('업무일지에서 가져옴') && document.getElementById('report-week')", '보고서');
    const periods = () => js(`(()=>{const t=document.getElementById('report-body').textContent;return [...t.matchAll(/(\\d{4}-\\d{2}-\\d{2}) ~ (\\d{4}-\\d{2}-\\d{2})/g)].map(m=>m[0])})()`);
    const now = await periods(); assert.ok(now.length >= 2 && new Set(now).size === 1, JSON.stringify(now));
    assert.equal(new Date(now[0].slice(0, 10) + 'T00:00:00Z').getUTCDay(), 1);
    const body = await js(`document.getElementById('report-body').textContent`);
    assert.ok(body.includes('기타 업무') && !body.includes('· 프로젝트 없음'), '기타 업무 표시');
    await shoot('REPORT');
    await js(`(()=>{const s=document.getElementById('report-week');s.value='last';s.dispatchEvent(new Event('change',{bubbles:true}))})()`);
    await wait(`!document.getElementById('report-body').textContent.includes(${JSON.stringify(now[0])})`, '지난주');
    const last = await periods(); assert.ok(last.length >= 2 && new Set(last).size === 1, JSON.stringify(last));
    assert.equal(Date.parse(now[0].slice(0, 10)) - Date.parse(last[0].slice(0, 10)), 7 * 86400000);

    // 서버 꺼짐
    await js(`document.querySelector('[data-tab="folders"],[data-tab="folder"]').click()`);
    await wait("document.querySelector('[data-folder-action=complete]')", '공용 폴더');
    const off = await js(`({create:document.getElementById('pf-create-btn').disabled,notice:!document.getElementById('pf-create-server-notice').hidden,
      buttons:[...document.querySelectorAll('[data-folder-action=complete],[data-folder-action=restore]')].every(b=>b.disabled&&b.nextElementSibling?.textContent.includes('서버를 켜야 해요')),
      meta:[...document.querySelectorAll('.pf-row-meta')].map(e=>e.textContent)})`);
    assert.ok(off.create && off.notice && off.buttons, JSON.stringify(off));
    assert.ok(off.meta.every(t => t.includes('최근 수정 확인 못 함') && !t.includes('확인 중')), JSON.stringify(off.meta[0]));
    await shoot('FOLDER');

    // 연결된 폴더(가짜 핸들): 한국 시간, 실패·시간 초과는 '확인 중'에 남지 않음
    assert.equal(await js(`formatFolderTime(Date.UTC(2026,11,1,2,30))`), '2026-12-01 11:30');
    await js(`(()=>{const file={kind:'file',getFile:async()=>({lastModified:Date.UTC(2026,11,1,2,30),size:1,name:'a.txt'})},dir={kind:'directory',async*entries(){yield ['a.txt',file]}};let n=0;
      projectFolder.handle={name:'시험',getDirectoryHandle:()=>{n++;if(n===1)return Promise.resolve(dir);if(n===2)return Promise.reject(new Error('x'));return n===3?new Promise(()=>{}):Promise.resolve(dir)}};projectFolder.permitted=true;folderOpened.clear();renderProjectActions();})()`);
    await delay(11000);
    const meta = await js(`[...document.querySelectorAll('.pf-row-meta')].map(e=>e.textContent)`);
    assert.ok(meta.some(t => t.includes('2026-12-01 11:30 (한국 시간)')), JSON.stringify(meta));
    assert.equal(meta.filter(t => t.includes('조회 실패')).length, 2, JSON.stringify(meta));
    assert.ok(meta.every(t => !t.includes('확인 중')), JSON.stringify(meta));
    assert.deepEqual(errors, [], '콘솔 오류');
    console.log(`통과: ${username} 기간 통일·기타 업무·중복 없음·진척·한국 시간·서버 꺼짐 버튼·PC/360 넘침 0·콘솔 오류 0`);
  } finally { if (ws) ws.close(); proc.kill(); await delay(500); try { fs.rmSync(temp, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 }); } catch {} }
}
(async () => { await checkUser('younghee', ''); await checkUser('chulsoo', '-MANAGER'); })().catch(e => { console.error(e); process.exitCode = 1; });
