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
    await call('Page.navigate',{url:pathToFileURL(path.join(root,'RIO-AI-PM.html')).href});
    await wait("!document.getElementById('login-view').hidden",'로그인');
    await js(`document.getElementById('username').value=${JSON.stringify(username)};document.getElementById('password').value='rio2026!';document.getElementById('login-form').requestSubmit()`);
    await wait("!document.getElementById('app-view').hidden",`${label} 로그인`);
    for(const [section,tab] of [['JOURNAL','tasks'],['WEEKLY','report']]) {
      await js(`document.querySelector('[data-tab="${tab}"]').click()`);
      if(section==='JOURNAL'){await delay(300);await js("document.querySelector('[data-task-view=\"journals\"]').click()");await wait("document.getElementById('tj-journal')",'업무일지');}
      else await wait("document.querySelector('#report-body')?.textContent.includes('업무일지에서 가져옴')",'주간 일지 집계');
      if(section==='JOURNAL') {
        await js(`(() => { for (const k of ['today','plans','issues']) document.querySelector('[data-jt-add="'+k+'"]').click(); const f=document.getElementById('tj-journal'); for (const r of f.querySelectorAll('.jt-row')) { const p=r.querySelector('[data-key="project_id"]'); if(p && p.options.length>1) p.selectedIndex=1; const t=r.querySelector('[data-key="text"]'); if(t) t.value= r.dataset.kind==='today'?'설계 문서 검토':r.dataset.kind==='plans'?'도면 검토':'자료 확인 요청'; const h=r.querySelector('[data-key="hours"]');if(h)h.value='2';const v=r.querySelector('[data-key="progress"]');if(v)v.value='50'; } f.requestSubmit(); })()`);
        const buttons=await js(`(() => {const f=document.getElementById('tj-journal'), list=f.querySelector('[data-jt-list="today"]');const before=list.children.length;f.querySelector('[data-jt-add="today"]').click();const added=list.children.length;list.lastElementChild.querySelector('[data-jt-delete]').click();const removed=list.children.length;document.getElementById('tj-pull-work').click();const once=[...f.querySelectorAll('.jt-row')].length;document.getElementById('tj-pull-work').click();const twice=[...f.querySelectorAll('.jt-row')].length;f.requestSubmit();return {before,added,removed,once,twice};})()`);
        assert.equal(buttons.added,buttons.before+1,'줄 추가');assert.equal(buttons.removed,buttons.before,'줄 삭제');assert.equal(buttons.once,buttons.twice,'내 업무 중복 방지');
        await delay(3400); await wait("document.querySelector('[data-kind=today] [data-key=text]')?.value.includes('설계')",'일지 저장과 불러오기');
      } else { await wait("document.querySelector('#report-body')?.textContent.includes('설계 문서 검토')",'저장한 업무 집계'); await js("document.querySelector('[data-report=refresh-journal]').click()"); await wait("document.querySelector('#report-body')?.textContent.includes('설계 문서 검토')",'다시 가져오기'); }
      for(const [size,width,height] of [['PC',1280,900],['360',360,800]]) {
        await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await delay(400);
        const state=await js(`({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,title:document.querySelector('${section==='JOURNAL'?'#tj-journal':'#report-body'}')?.innerText.slice(0,300)})`);
        assert.ok(state.scrollWidth <= state.width,`${label} ${section} ${size} 가로 넘침 ${JSON.stringify(state)}`);
        const metrics=await call('Page.getLayoutMetrics');
        const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height:Math.max(height,Math.ceil(metrics.contentSize.height)),scale:1}});
        const suffix=username==='younghee'?'': '-MANAGER';
        const file=path.join(out,`RIO-R7-${section}-${size}-2026-12-01${suffix}.png`);
        fs.writeFileSync(file,Buffer.from(shot.data,'base64'));
        console.log(`${label} ${section} ${size}: 가로 넘침 0 · ${path.basename(file)}`);
      }
      if(section==='JOURNAL') {
        await js("store.tx(s => { const c=s.checklist.find(x=>x.assignee===me.name); if(!c) throw Error('담당 없음'); c.title='화면시험 체크리스트'; }); loadChecklists()");
        await js("document.querySelector('[data-task-view=project]').click()");
        await wait("document.querySelector('#cl-grid [data-cl-journal]')",'담당 체크리스트');
        const picked=await js(`(() => { const b=[...document.querySelectorAll('#cl-grid [data-cl-journal]')].find(b=>store.read().checklist.find(c=>String(c.id)===b.dataset.clJournal)?.title==='화면시험 체크리스트'); if(!b)return ''; const title='화면시험 체크리스트'; b.click(); return title; })()`);
        assert.ok(picked,'새로 넣을 체크리스트 확보');
        await wait(`!document.getElementById('tj-journals').hidden && [...document.querySelectorAll('#tj-journal [data-key=text]')].some(x=>x.value===${JSON.stringify(picked)})`,'체크리스트 일지에 넣기');
        await js("document.getElementById('tj-journal').requestSubmit()");
        await wait(`[...document.querySelectorAll('#tj-journal [data-key=text]')].some(x=>x.value===${JSON.stringify(picked)})`,'체크리스트 일지 저장 후 유지');
        console.log(`${label}: 체크리스트 일지에 넣기 및 저장 후 유지 통과`);
      }
    }
    assert.deepEqual(errors,[],`${label} 콘솔 오류`);console.log(`${label}: 콘솔 오류 0`);
  } finally {if(ws)ws.close();proc.kill();await delay(500);try{fs.rmSync(temp,{recursive:true,force:true,maxRetries:4,retryDelay:200});}catch{}}
}
(async()=>{for(const [id,label] of [['younghee','이영희 사원'],['chulsoo','김철수 매니저']])await checkUser(id,label);})().catch(e=>{console.error(e);process.exitCode=1;});
