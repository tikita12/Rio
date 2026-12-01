// 9차-C 체크리스트 시험·화면 확인. 실행: node test_round9_checklist.cjs
// 계정마다 임시 크롬 프로필(격리 localStorage)을 쓰고 공유 데이터 파일은 연결하지 않는다.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const root = __dirname, out = path.resolve(root, '..');
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const delay = ms => new Promise(r => setTimeout(r, ms));
const J = JSON.stringify;
const PID = '211', GRID = '#cl-grid', TODOS = '#tj-todos', OUTSIDER = '박민준';
const CONTROLS = 'input[type=checkbox][data-id],select[data-cl-status],button[data-cl-edit],button[data-cl-delete]';
const FIELDS = ['id', 'project_id', 'stage_name', 'title', 'assignee', 'due_on', 'task_status', 'done', 'completed_at'];
const pick = c => c && Object.fromEntries(FIELDS.map(k => [k, c[k]]));

async function checkUser(username, label) {
  const member = username === 'younghee', myName = member ? '이영희' : '김철수', otherName = member ? '김철수' : '이영희';
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-r9c-qa-'));
  const profile = path.join(temp, 'profile');
  const proc = spawn(chrome, ['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'], {stdio:'ignore'});
  let ws, step = '시작'; const errors = [];
  try {
    let port;
    for(let i=0;i<150;i++){try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0].trim();if(port)break;}catch{}await delay(100);}
    assert(port, 'Chrome 시작 실패');
    const tabs=await(await fetch(`http://127.0.0.1:${port}/json`)).json();
    ws=new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
    await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let seq=0; const pending=new Map();
    ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pending.has(m.id)){const [ok,bad]=pending.get(m.id);pending.delete(m.id);m.error?bad(new Error(m.error.message)):ok(m.result);} else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')errors.push((m.params.args||[]).map(a=>a.value||a.description||'').join(' ')); else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails?.exception?.description||m.params.exceptionDetails?.text||'exception'); else if(m.method==='Log.entryAdded'&&m.params.entry.level==='error')errors.push(m.params.entry.text);};
    const call=(method,params={})=>new Promise((ok,bad)=>{const id=++seq;pending.set(id,[ok,bad]);ws.send(J({id,method,params}));});
    const js=async expression=>{const r=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(`[${step}] `+(r.exceptionDetails.exception?.description||r.exceptionDetails.text));return r.result.value;};
    const wait=async(expr,what)=>{for(let i=0;i<100;i++){if(await js(`Boolean(${expr})`))return;await delay(100);}const toast=await js(`document.getElementById('toast')?.textContent`);throw Error(`[${step}] 대기 실패: ${what}; 알림=${toast}; 콘솔=${J(errors)}`);};
    const settle=()=>delay(300); // 저장 뒤 다시 그리기를 기다린다
    const seen=sel=>`[...document.querySelectorAll(${J(sel)})].find(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden')`;
    const click=async sel=>{await wait(`(()=>{const e=${seen(sel)};return e&&!e.disabled})()`,'누를 수 있는 '+sel);await js(`${seen(sel)}.click()`);await settle();};
    const fill=async(sel,values)=>{await wait(seen(sel),'보이는 폼 '+sel);await js(`(()=>{const f=${seen(sel)};for(const [k,v] of Object.entries(${J(values)})){const e=f.elements[k];if(!e)throw Error('입력칸 없음 '+k);e.value=v;if(e.value!==v)throw Error('선택할 수 없는 값 '+k+'='+v);e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));}})()`);};
    const submit=async sel=>{await js(`${seen(sel)}.requestSubmit()`);await settle();};
    const row=id=>js(`store.read().checklist.find(c=>c.id===${id})||null`);
    const byTitle=title=>js(`store.read().checklist.filter(c=>c.title===${J(title)})`);
    const snapshot=()=>js(`JSON.stringify(store.read().checklist)`);
    const item=(r,id)=>`${r} [data-cl-item="${id}"]`;
    const refresh=async()=>{await js(`(async()=>{await loadChecklists();renderTaskViews();})()`);await settle();};
    const closeIf=async sel=>{if(await js(`Boolean(${seen(sel)})`))await click(sel);};
    const openNew=async()=>{const f=`${GRID} form[data-cl-add=""]`;if(!(await js(`Boolean(${seen(f)})`)))await click(`${GRID} button[data-cl-new]`);await wait(seen(f),'새 체크리스트 폼');};
    const view=async name=>{await click(`[data-task-view="${name}"]`);};

    const setStatus=async(r,id,value)=>{const sel=item(r,id)+' select[data-cl-status]';await wait(`(()=>{const e=${seen(sel)};return e&&!e.disabled})()`,'상태 선택 '+id);
      assert.deepEqual(await js(`[...${seen(sel)}.options].map(o=>o.value)`),['todo','progress','done'],'상태 3값');
      await js(`(()=>{const e=${seen(sel)};e.value=${J(value)};e.dispatchEvent(new Event('change',{bubbles:true}));})()`);
      await wait(`(()=>{const c=store.read().checklist.find(c=>c.id===${id});return c&&c.task_status===${J(value)}&&!!c.done===${value==='done'}&&!!c.completed_at===${value==='done'}})()`,`상태 ${value} 와 done/completed_at 연동`);
      await settle();await wait(`${seen(sel)}?.value===${J(value)}`,'화면 상태값 '+value);};

    async function editFlow(r,id,tag){
      const before=pick(await row(id)), form=`${r} form[data-cl-edit-form="${id}"]`;
      await click(item(r,id)+' button[data-cl-edit]');
      await fill(form,{title:tag+' 취소될 값',stage:'설치',assignee:otherName,due:'2026-12-24'});
      await click(form+' [data-cl-cancel]');
      await wait(`!${seen(form)}`,'수정 취소 후 폼 닫힘');
      assert.deepEqual(pick(await row(id)),before,'취소는 저장하지 않음');
      await click(item(r,id)+' button[data-cl-edit]');
      await fill(form,{title:tag+' 수정됨',stage:'개발',assignee:myName,due:'2026-12-22'});
      await submit(form);
      await wait(`store.read().checklist.find(c=>c.id===${id})?.title===${J(tag+' 수정됨')}`,'수정 저장');
      const after=await row(id);
      assert.deepEqual([after.stage_name,after.assignee,after.due_on],['개발',myName,'2026-12-22'],'단계·담당·마감 저장');
      await wait(`!${seen(form)}`,'저장 후 폼 닫힘');
      await wait(`${seen(item(r,id))}?.textContent.includes(${J(tag+' 수정됨')})`,'화면에 새 이름');
    }
    async function deleteUndoFlow(r,id){
      const it=item(r,id), before=pick(await row(id));
      await click(it+' button[data-cl-delete]');await click(it+' [data-cl-delete-no]');
      assert.deepEqual(pick(await row(id)),before,'삭제 취소');await wait(`!${seen(it+' [data-cl-delete-yes]')}`,'삭제 확인 닫힘');
      await click(it+' button[data-cl-delete]');await click(it+' [data-cl-delete-yes]');
      await wait(`!store.read().checklist.some(c=>c.id===${id})`,'삭제 확정');
      assert.ok(await js(`store.read().deleted.some(d=>d.table==='checklist'&&d.key===${J(String(id))})`),'지운 표시');
      await wait(`!document.querySelector(${J(it)})`,'화면에서 제거');
      await js(`window.__deleted=store.read()`);
      await click('#cl-undo button[data-cl-undo]');
      await wait(`store.read().checklist.some(c=>c.id===${id})`,'되돌리기');
      assert.deepEqual(pick(await row(id)),before,'같은 id·값 복구');
      assert.deepEqual(await js(`[RIO.mergeState(store.read(),window.__deleted),RIO.mergeState(window.__deleted,store.read())].map(s=>s.checklist.filter(c=>c.id===${id}).length)`),[1,1],'합친 뒤에도 복구 유지');
      await wait(seen(it),'복구 항목 표시');
    }

    step='로그인';
    await call('Runtime.enable');await call('Log.enable');await call('Page.enable');
    await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
    // 켜져 있을 수 있는 실제 로컬 서버(8765)에는 절대 닿지 않는다
    await call('Page.addScriptToEvaluateOnNewDocument',{source:"{const f=window.fetch;window.fetch=(u,...a)=>String(u).includes('127.0.0.1:8765')?Promise.reject(new TypeError('시험: 실제 서버 차단')):f(u,...a);}"});
    await call('Page.navigate',{url:pathToFileURL(path.join(root,'RIO-AI-PM.html')).href});
    await wait("document.getElementById('login-view')&&!document.getElementById('login-view').hidden",'로그인 화면');
    await js(`document.getElementById('username').value=${J(username)};document.getElementById('password').value='rio2026!';document.getElementById('login-form').requestSubmit()`);
    await wait("!document.getElementById('app-view').hidden",`${label} 로그인`);

    step='픽스처';
    const ids={others:900001,mine:900002,unassigned:900003};
    await js(`store.tx(s=>{const p=s.projects.find(p=>p.id===${J(PID)});p.owner_name='김철수';p.participants=['이영희'];
      for(const [id,title,assignee] of [[${ids.others},'남의 항목','김철수'],[${ids.mine},'내 담당 항목','이영희'],[${ids.unassigned},'미배정 항목','']])s.checklist.push({id,project_id:p.id,stage_name:'설계',title,assignee,due_on:'2026-12-18',task_status:'todo',done:0,completed_at:'',updated_at:''});})`);
    // 구현이 새 항목을 자동 기록하더라도 픽스처는 '내가 만든 것'이 아니어야 한다
    await js(`store.tx(s=>{s.activities=s.activities.filter(a=>!(a.kind==='cl_add'&&${J(Object.values(ids).map(String))}.includes(a.ref)));})`);
    const myId=await js('me.id');
    const added=id=>js(`store.read().activities.filter(a=>a.kind==='cl_add'&&a.ref===${J(String(id))}).map(a=>a.user_id)`);
    await click('[data-tab="tasks"]');await view('project');await refresh();

    step='새 체크리스트';
    const NEW=`${GRID} form[data-cl-add=""]`, newTitle=label+' 새 체크리스트';
    await openNew();
    await fill(NEW,{project_id:PID});await fill(NEW,{stage:'설계',title:newTitle,assignee:myName,due:'2026-12-20'});await submit(NEW);
    await wait(`store.read().checklist.some(c=>c.title===${J(newTitle)})`,'새 체크리스트 저장');
    const created=(await byTitle(newTitle))[0];
    assert.deepEqual([created.project_id,created.stage_name,created.assignee,created.due_on,created.task_status,created.done,created.updated_by],[PID,'설계',myName,'2026-12-20','todo',0,myName]);
    assert.deepEqual(await added(created.id),[myId],'새 체크리스트 cl_add');
    await wait(seen(item(GRID,created.id)),'새 항목 표시');

    step='단계 아래 추가';
    const opener=`${GRID} button[data-cl-add-open="${PID}|설계"]`, ADD=`${GRID} form[data-cl-add="${PID}"][data-cl-stage="설계"]`, stageTitle=label+' 단계 추가';
    await click(opener);await wait(seen(ADD),'추가 폼');await click(ADD+' [data-cl-add-cancel]');await wait(`!${seen(ADD)}`,'추가 취소');
    await click(opener);await fill(ADD,{title:stageTitle,stage:'설계',assignee:myName,due:'2026-12-21'});await submit(ADD);
    await wait(`store.read().checklist.some(c=>c.title===${J(stageTitle)})`,'단계 항목 저장');
    const second=(await byTitle(stageTitle))[0];
    assert.deepEqual([second.project_id,second.stage_name,second.assignee,second.due_on],[PID,'설계',myName,'2026-12-21']);
    assert.deepEqual(await added(second.id),[myId],'단계 추가 cl_add');
    await wait(seen(item(GRID,second.id)),'단계 항목 표시');

    step='프로젝트 화면 수정';await editFlow(GRID,created.id,label+' 프로젝트');
    step='프로젝트 화면 삭제·되돌리기';await deleteUndoFlow(GRID,created.id);
    assert.deepEqual(await added(created.id),[myId],'되돌린 뒤 만든 사람 유지');
    step='프로젝트 화면 상태';for(const v of ['progress','done','todo'])await setStatus(GRID,created.id,v);
    step='체크박스';
    for(const checked of [true,false]){await click(item(GRID,created.id)+' input[type=checkbox][data-id]');
      await wait(`(()=>{const c=store.read().checklist.find(c=>c.id===${created.id});return !!c.done===${checked}&&!!c.completed_at===${checked}&&(c.task_status==='done')===${checked}})()`,'체크 '+checked);
      await settle();await wait(`${seen(item(GRID,created.id)+' select[data-cl-status]')}?.value===${J(checked?'done':'todo')}`,'체크와 상태 선택 일치');}

    step='내 할 일 화면';await view('todos');
    await wait(seen(item(TODOS,second.id)),'내 할 일에 표시');
    for(const v of ['progress','done','todo'])await setStatus(TODOS,second.id,v);
    await editFlow(TODOS,second.id,label+' 내할일');
    await deleteUndoFlow(TODOS,second.id);
    await view('project');await refresh();

    step='담당 넘긴 뒤 계속 수정';
    const handForm=`${GRID} form[data-cl-edit-form="${second.id}"]`;
    await click(item(GRID,second.id)+' button[data-cl-edit]');await fill(handForm,{assignee:otherName});await submit(handForm);
    await wait(`store.read().checklist.find(c=>c.id===${second.id})?.assignee===${J(otherName)}`,'담당 넘김');
    await setStatus(GRID,second.id,'progress');
    await click(item(GRID,second.id)+' button[data-cl-edit]');await fill(handForm,{title:label+' 넘긴 뒤 수정'});await submit(handForm);
    await wait(`store.read().checklist.find(c=>c.id===${second.id})?.title===${J(label+' 넘긴 뒤 수정')}`,'넘긴 뒤 이름 수정');
    await deleteUndoFlow(GRID,second.id);

    step='권한';
    const controls=id=>js(`[...document.querySelectorAll(${J(item(GRID,id))}+' :is('+${J(CONTROLS)}+')')].map(e=>e.disabled)`);
    await wait(seen(item(GRID,ids.others)),'남의 항목 표시');
    assert.deepEqual(await controls(ids.mine),[false,false,false,false],'내 담당 항목 사용 가능');
    if(!member){ // ids.mine 은 이영희 담당 = 매니저에게는 남의 항목
      await setStatus(GRID,ids.mine,'done');await setStatus(GRID,ids.mine,'todo');
      await editFlow(GRID,ids.mine,'매니저가 남의 항목');await deleteUndoFlow(GRID,ids.mine);
    } else {
      for(const id of [ids.others,ids.unassigned]){
        assert.deepEqual(await controls(id),[true,true,true,true],'권한 없는 컨트롤은 disabled '+id);
        await wait(`${seen(item(GRID,id)+' .cl-why')}?.textContent.trim()`,'거부 이유 표시');
        const before=await snapshot();
        // disabled 를 풀고 누르거나, 폼·확인 버튼을 직접 만들어 넣어도 저장은 그대로여야 한다
        const force=async code=>{await refresh();await js(`(()=>{const it=document.querySelector(${J(item(GRID,id))});it.querySelectorAll('[disabled]').forEach(e=>e.disabled=false);${code}})()`);await delay(500);assert.equal(await snapshot(),before,'강제 조작 저장 거부: '+code.slice(0,60));};
        await force(`it.querySelector('input[type=checkbox][data-id]').click()`);
        for(const v of ['progress','done'])await force(`const e=it.querySelector('select[data-cl-status]');e.value=${J(v)};e.dispatchEvent(new Event('change',{bubbles:true}))`);
        await force(`it.querySelector('button[data-cl-edit]').click()`);
        await force(`const f=document.createElement('form');f.dataset.clEditForm=${J(String(id))};f.innerHTML='<input name="title" value="강제 수정"><input name="stage" value="설계"><input name="assignee" value="이영희"><input name="due" value="">';it.append(f);f.requestSubmit()`);
        await force(`it.querySelector('button[data-cl-delete]').click()`);
        await force(`const b=document.createElement('button');b.type='button';b.setAttribute('data-cl-delete-yes','');b.dataset.id=${J(String(id))};it.append(b);b.click()`);
      }
      await refresh();
    }

    step='비멤버 거부';
    assert.ok(await js(`!RIO.taskProjectMember(store.read(),store.read().projects.find(p=>p.id===${J(PID)}),store.read().users.find(u=>u.name===${J(OUTSIDER)}))`),'시험용 비멤버');
    const inject=(form,name,value)=>js(`(()=>{const e=${seen(form)}.elements[${J(name)}];if(e.tagName==='SELECT')e.add(new Option(${J(value)},${J(value)}));e.value=${J(value)};})()`);
    const rejected=async(form,what)=>{const before=await snapshot();await submit(form);await delay(300);assert.equal(await snapshot(),before,what);};
    await refresh();
    const editForm=`${GRID} form[data-cl-edit-form="${ids.mine}"]`;
    await click(item(GRID,ids.mine)+' button[data-cl-edit]');await wait(seen(editForm),'수정 폼');
    assert.ok(!(await js(`[...${seen(editForm)}.elements.assignee.options].some(o=>o.value===${J(OUTSIDER)})`)),'수정 담당 목록은 멤버만');
    await inject(editForm,'assignee',OUTSIDER);await rejected(editForm,'수정에서 비멤버 담당 거부');
    await closeIf(editForm+' [data-cl-cancel]');
    await click(opener);await fill(ADD,{title:'비멤버 추가'});await inject(ADD,'assignee',OUTSIDER);await rejected(ADD,'추가에서 비멤버 담당 거부');
    await closeIf(ADD+' [data-cl-add-cancel]');
    await openNew();await fill(NEW,{project_id:PID});await fill(NEW,{title:'비멤버 새로 만들기'});await inject(NEW,'assignee',OUTSIDER);await rejected(NEW,'새로 만들기에서 비멤버 담당 거부');
    const foreign=await js(`store.read().projects.find(p=>!RIO.taskProjectMember(store.read(),p,me)).id`);
    await openNew();await fill(NEW,{project_id:PID});await fill(NEW,{title:'비참여 프로젝트',assignee:myName});await inject(NEW,'project_id',foreign);await rejected(NEW,'비참여 프로젝트 생성 거부');

    step='화면 확인';
    // 열려 있던 폼은 새로 읽어 닫고 시작한다
    await call('Page.reload');await wait("document.getElementById('app-view')&&!document.getElementById('app-view').hidden",'새로고침 로그인 유지');
    await click('[data-tab="tasks"]');await view('project');await refresh();
    const layout=async(r,what)=>{
      const d=await js(`({w:innerWidth,s:document.documentElement.scrollWidth,bad:[...document.querySelectorAll(${J(r+' *')})].filter(e=>{if(!e.getClientRects().length||getComputedStyle(e).visibility==='hidden')return false;const b=e.getBoundingClientRect();return b.width>0&&b.height>0&&(b.left<-0.5||b.right>innerWidth+0.5)}).slice(0,8).map(e=>{const b=e.getBoundingClientRect();return e.tagName+'.'+e.className+' '+Math.round(b.left)+'~'+Math.round(b.right)+' '+e.textContent.trim().slice(0,20)})})`);
      assert.ok(d.s<=d.w,`${what} 가로 넘침 ${J(d)}`);assert.deepEqual(d.bad,[],`${what} 화면 밖 요소`);};
    const shoot=async name=>{const {width,height}=await js('({width:innerWidth,height:innerHeight})');const m=await call('Page.getLayoutMetrics');const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height:Math.max(height,Math.ceil((m.cssContentSize||m.contentSize).height)),scale:1}});fs.writeFileSync(path.join(out,`RIO-R9C-CHECKLIST-${name}-2026-12-01.png`),Buffer.from(shot.data,'base64'));};
    const suffix=member?'':'-MANAGER';
    for(const [size,width,height] of [['PC',1280,900],['360',360,800]]){
      await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await settle();
      for(const [name,r,tag] of [['project',GRID,''],['todos',TODOS,'-TODOS']]){
        await view(name);await refresh();await layout(r,`${size} ${name} 기본`);
        // 이영희는 내 할 일에 '내 담당 항목'이 있고, 매니저는 '남의 항목'(김철수 담당)이 있다
        const id=member?ids.mine:ids.others, form=`${r} form[data-cl-edit-form="${id}"]`;
        await click(item(r,id)+' button[data-cl-edit]');await wait(seen(form),'수정 폼 열림');
        if(member&&name==='project')await wait(`${seen(item(r,ids.others)+' button[data-cl-edit]')}?.disabled`,'캡처에 비활성 항목');
        await layout(r,`${size} ${name} 수정 폼`);
        await js(`document.getElementById('toast').classList.remove('show');scrollTo(0,0)`);await delay(350);
        await shoot(size+suffix+tag);
        await click(form+' [data-cl-cancel]');
        await click(item(r,id)+' button[data-cl-delete]');await layout(r,`${size} ${name} 삭제 확인`);await click(item(r,id)+' [data-cl-delete-no]');
      }
      await view('project');
      await openNew();await layout(GRID,`${size} 새 체크리스트 폼`);
      await click(opener);await wait(seen(ADD),'추가 폼');await layout(GRID,`${size} 항목 추가 폼`);await click(ADD+' [data-cl-add-cancel]');
    }
    step='콘솔';
    assert.deepEqual(errors,[],`${label} 콘솔 오류`);
    console.log(`${label}: 생성·추가·수정·삭제·되돌리기·상태·체크·내 할 일·권한·비멤버 거부·PC/360 통과, 콘솔 오류 0`);
  } catch (e) { e.message=`${label} [${step}] ${e.message}`; throw e; }
  finally {if(ws)ws.close();proc.kill();await delay(500);try{fs.rmSync(temp,{recursive:true,force:true,maxRetries:4,retryDelay:200});}catch{}}
}
(async()=>{for(const [id,label] of [['younghee','이영희 사원'],['chulsoo','김철수 매니저']])await checkUser(id,label);})().catch(e=>{console.error(e);process.exitCode=1;});
