const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const root = __dirname, out = path.resolve(root, '..');
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const delay = ms => new Promise(r => setTimeout(r, ms));
async function checkUser(username, label) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-r7-qa-'));
  const profile = path.join(temp, 'profile');
  const proc = spawn(chrome, ['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'], {stdio:'ignore'});
  let ws; const errors = [];
  const server = spawn('python', ['-c', 'import app,os; app.create_server(port=18766,db_path=os.environ["RIO_TEST_DB"],start_scheduler=False).serve_forever()'], {cwd: root, env: {...process.env, RIO_TEST_DB: path.join(temp, 'test.db'), RIO_SHARED_ROOT: path.join(temp, 'shared')}, stdio: 'ignore'});
  const testHtml = path.join(temp, 'test.html');
  fs.writeFileSync(testHtml, fs.readFileSync(path.join(root, 'RIO-AI-PM.html'), 'utf8').replaceAll('127.0.0.1:8765', '127.0.0.1:18766'));
  try {
    let port;
    for(let i=0;i<150;i++){try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0].trim();break;}catch{await delay(100);}}
    assert(port, 'Chrome 시작 실패');
    const tabs=await(await fetch(`http://127.0.0.1:${port}/json`)).json();
    ws=new WebSocket(tabs[0].webSocketDebuggerUrl);
    await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let seq=0; const pending=new Map();
    ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pending.has(m.id)){const [ok,bad]=pending.get(m.id);pending.delete(m.id);m.error?bad(new Error(m.error.message)):ok(m.result);} else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')errors.push((m.params.args||[]).map(a=>a.value||a.description||'').join(' ')); else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails?.exception?.description||m.params.exceptionDetails?.text||'exception'); else if(m.method==='Log.entryAdded'&&m.params.entry.level==='error')errors.push(m.params.entry.text);};
    const call=(method,params={})=>new Promise((ok,bad)=>{const id=++seq;pending.set(id,[ok,bad]);ws.send(JSON.stringify({id,method,params}));});
    const js=async expression=>{const r=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;};
    const wait=async(expr,label)=>{for(let i=0;i<150;i++){if(await js(`Boolean(${expr})`))return;await delay(100);}throw Error(`대기 실패: ${label}; ${JSON.stringify(errors)}`);};
    await call('Runtime.enable');await call('Log.enable');await call('Page.enable');
    await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
    for (let i = 0; i < 100; i++) { try { await fetch('http://127.0.0.1:18766/login'); break; } catch { await delay(100); } }
    await call('Page.navigate',{url:pathToFileURL(testHtml).href});
    await wait("!document.getElementById('login-view').hidden",'로그인');
    await js(`document.getElementById('username').value=${JSON.stringify(username)};document.getElementById('password').value='rio2026!';document.getElementById('login-form').requestSubmit()`);
    await wait("!document.getElementById('app-view').hidden",`${label} 로그인`);
    await js(`document.querySelector('[data-tab="tasks"]').click()`);
    await wait("document.querySelector('form[data-cl-add]')",'체크리스트 추가');
    await js(`(()=>{const f=document.querySelector('form[data-cl-add]');f.elements.project_id.selectedIndex=1;f.elements.stage.value='개발';f.elements.title.value='새 체크리스트 시험';f.elements.due.value=RIO.numDay(RIO.dayNum(RIO.isoDate(new Date()))+1);f.requestSubmit();})()`);
    await wait("store.read().checklist.some(c=>c.title==='새 체크리스트 시험')",'항목 추가 저장');await wait("document.getElementById('cl-grid').textContent.includes('개발 단계')",'프로젝트 단계 묶음');
    const created=await js(`store.read().checklist.find(c=>c.title==='새 체크리스트 시험')`);assert.equal(created.updated_by,username==='younghee'?'이영희':'김철수');
    if(username==='younghee'){for(const [size,width,height] of [['PC',1280,900],['360',360,800]]){await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await delay(250);const d=await js(`({w:innerWidth,s:document.documentElement.scrollWidth})`);assert.ok(d.s<=d.w,JSON.stringify(d));const metrics=await call('Page.getLayoutMetrics');const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height:Math.max(height,Math.ceil(metrics.contentSize.height)),scale:1}});fs.writeFileSync(path.join(out,`RIO-R8-CHECKLIST-${size}-2026-12-01.png`),Buffer.from(shot.data,'base64'));}}
    await js(`document.querySelector('[data-task-view="todos"]').click()`);await wait("document.getElementById('tj-todos').textContent.includes('새 체크리스트 시험')",'칸반 표시');
    await js(`document.querySelector('[data-task-view="journals"]').click()`);
    await wait("document.getElementById('tj-pull-work')",'업무일지');
    await js(`store.tx(s=>{const c=s.checklist.find(x=>x.assignee===me.name);c.assignee='';c.title='가져오기 시험';c.done=0;c.task_status='progress';c.due_on=RIO.isoDate(new Date());const p=s.projects.find(x=>x.id===c.project_id);p.owner_name=me.name+' 선임';});`);
    const result=await js(`(()=>{const f=document.getElementById('tj-journal');document.getElementById('tj-pull-work').click();const rows=[...f.querySelectorAll('[data-kind=today]')];const hit=rows.find(r=>r.querySelector('[data-key=text]').value==='가져오기 시험');const before=f.querySelectorAll('.jt-row').length;document.getElementById('tj-pull-work').click();return {found:!!hit,stage:hit?.querySelector('[data-key=stage]').value,before,after:f.querySelectorAll('.jt-row').length};})()`);
    assert.equal(await js("[...document.querySelectorAll('[data-kind=plans]')].find(r=>r.querySelector('[data-key=text]').value==='새 체크리스트 시험')?.querySelector('[data-key=stage]')?.value"),'개발','추가 항목과 단계 가져오기');assert.ok(result.found,JSON.stringify(result));assert.ok(result.stage,'단계 없음');assert.equal(result.before,result.after,'중복 방지');
    for(const [size,width,height] of [['PC',1280,900],['360',360,800]]) {await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await delay(300);const dims=await js(`({w:innerWidth,s:document.documentElement.scrollWidth})`);assert.ok(dims.s<=dims.w,JSON.stringify(dims));if(username==='younghee'){const metrics=await call('Page.getLayoutMetrics');const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height:Math.max(height,Math.ceil(metrics.contentSize.height)),scale:1}});fs.writeFileSync(path.join(out,`RIO-R8-IMPORT-${size}-2026-12-01.png`),Buffer.from(shot.data,'base64'));}}
    await js(`store.tx(s=>{for(const c of s.checklist){c.done=0;c.task_status='todo';c.due_on='';}for(const t of s.todos){t.done=0;t.task_status='todo';t.due_date='';}});document.getElementById('tj-pull-work').click()`);
    assert.match(await js("document.getElementById('toast').textContent"),/가져올 업무가 없어요:.*오늘/);
    await js(`document.querySelector('[data-task-view="todos"]').click()`);
    const labels=await js(`Array.from(document.querySelectorAll('[data-tj-move]'),e=>e.textContent)`);
    assert.ok(labels.includes('진행중'),JSON.stringify(labels));assert.ok(labels.includes('완료'),JSON.stringify(labels));assert.ok(!labels.some(x=>x.endsWith('로')),JSON.stringify(labels));
    console.log(label+' 가져오기·없음 안내·단계·중복 방지·버튼 글자·360px 통과');
    assert.deepEqual(errors,[],`${label} 콘솔 오류`);console.log(`${label}: 콘솔 오류 0`);
  } finally {if(ws)ws.close();proc.kill();server.kill();await delay(500);try{fs.rmSync(temp,{recursive:true,force:true,maxRetries:4,retryDelay:200});}catch{}}
}
(async()=>{for(const [id,label] of [['younghee','이영희 사원'],['chulsoo','김철수 매니저']])await checkUser(id,label);})().catch(e=>{console.error(e);process.exitCode=1;});
