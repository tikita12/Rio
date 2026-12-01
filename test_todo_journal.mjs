import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const html=readFileSync('RIO-AI-PM.html','utf8');
const code=html.match(/<script id="core">([\s\S]*?)<\/script>/)[1];
const R=new Function(`${code}\nreturn RIO;`)();
const s=R.seed('hash',new Date(2026,10,30,9)), member=s.users.find(x=>x.username==='chulsoo'), other=s.users.find(x=>x.username==='younghee'),admin=s.users[0];
const names=x=>x.map(t=>t.title);
assert(names(R.journalVisible(s,member)).includes('설계도면 검토 및 고객사 승인'));
assert(!names(R.journalVisible(s,other,member.id)).includes('설계도면 검토 및 고객사 승인'));
assert(names(R.journalVisible(s,admin,other.id)).includes('설치 확인서 고객사 서명 수령'));
assert(names(R.journalVisible(s,admin,'all')).includes('설치 확인서 고객사 서명 수령'));
s.projects.find(p=>p.id==='201').owner_name=other.name;assert(!names(R.journalVisible(s,member)).includes('설계도면 검토 및 고객사 승인'));s.projects.find(p=>p.id==='201').owner_name=member.name;
const groups=R.journalGroups([{due_date:'2026-11-29'},{due_date:'2026-11-30'},{due_date:'2026-12-01'},{due_date:'2026-12-07'},{done:1}], '2026-11-30');assert.deepEqual(Object.values(groups).map(x=>x.length),[1,1,1,1,1]);
assert.equal(R.journalNext(s,'2026-11-27'),'2026-11-30');assert.equal(R.journalNext(s,'2026-12-24'),'2026-12-28');
const before=structuredClone(s);s.checklist[2].done=1;s.projects[0].progress=70;R.journalDiff(before,s,member.id,new Date(2026,10,30,10));
assert.match(R.journalDraft(s,member,'2026-11-30').done_text,/설계도면/);assert.match(R.journalDraft(s,member,'2026-11-30').progress_text,/70%/);
const setting={id:member.id,user_id:member.id,time:'18:00',since:'2026-11-27'};assert.deepEqual(R.journalDue(s,setting,new Date(2026,10,30,17)),['2026-11-27']);assert.deepEqual(R.journalDue(s,setting,new Date(2026,10,30,18)),['2026-11-27','2026-11-30']);
const base=R.seed('hash',new Date(2026,10,30,9)), a=structuredClone(base),b=structuredClone(base);
a.todos.push({id:111,owner_id:member.id,title:'가',due_date:'',project_id:'',done:0,completed_at:''});b.todos.push({id:112,owner_id:other.id,title:'나',due_date:'',project_id:'',done:0,completed_at:''});R.stampChanges(base,a,'a');R.stampChanges(base,b,'b');let merged=R.mergeState(a,b);assert.equal(merged.todos.length,2);assert.deepEqual(R.journalVisible(merged,member).filter(x=>x.source==='todo').map(x=>x.title),['가']);
let old=structuredClone(merged);merged.todos=merged.todos.filter(x=>x.id!==111);R.stampChanges(old,merged,'a');assert.equal(R.mergeState(merged,a).todos.some(x=>x.id===111),false);
const legacy=structuredClone(base);for(const k of ['todos','activities','journals','journalSettings'])delete legacy[k];assert.equal(R.validateState(legacy).todos.length,0);
let state=structuredClone(base);const store={read:()=>structuredClone(state),tx(fn){const before=structuredClone(state),after=structuredClone(state),r=fn(after);R.stampChanges(before,after,'시험');state=after;return r},mine:()=>({}),replace(s){state=structuredClone(s)}};store.tx(x=>x.journalSettings.push(setting));
const ctx={store,clientId:'one'};assert.equal(await R.scheduledJournals(ctx,new Date(2026,10,30,18)),2);assert.equal(await R.scheduledJournals(ctx,new Date(2026,10,30,18)),0);assert.equal(state.journals.filter(x=>x.delayed).length,1);R.validateState(state);
const prev=structuredClone(base), after=structuredClone(base);after.todos.push({id:200,owner_id:member.id,title:'끝낸 일',due_date:'',project_id:'',done:0,completed_at:''});R.journalDiff(prev,after,member.id,new Date(2026,10,30,10));const snapshot=structuredClone(after);after.todos[0].done=1;R.journalDiff(snapshot,after,member.id,new Date(2026,10,30,11));assert.match(R.journalDraft(after,member,'2026-11-30').done_text,/끝낸 일/);assert.doesNotMatch(R.journalDraft(after,member,'2026-11-30').progress_text,/끝낸 일/);
let sharedText=R.serialize(base);const file={read:async()=>sharedText,write:async text=>{sharedText=text}};
function client(id){let data=structuredClone(base),mine={};const store={read:()=>structuredClone(data),mine:()=>structuredClone(mine),replace:(s,m)=>{data=structuredClone(s);mine=structuredClone(m)},tx(fn){const before=structuredClone(data),after=structuredClone(data),v=fn(after);for(const [key,at] of R.stampChanges(before,after,id))mine[key]=at;data=after;return v}};return {store,file,clientId:id,claimDelay:1}}
const c1=client('one'),c2=client('two');c1.store.tx(s=>s.journalSettings.push(setting));await R.syncShared(c1);await R.syncShared(c2);const count=await Promise.all([R.scheduledJournals(c1,new Date(2026,10,30,18)),R.scheduledJournals(c2,new Date(2026,10,30,18))]);assert.equal(count[0]+count[1],2);await R.syncShared(c1);await R.syncShared(c2);const shared=R.parseShared(sharedText);assert.equal(shared.journals.length,2);assert.equal(new Set(shared.journals.map(x=>`${x.user_id}|${x.date}`)).size,2);
// 4차 추가: 자동 프로젝트 번호 · 내 업무 가져오기 분류 · 중복 방지 append
const s4=R.seed('hash',new Date(2026,11,1,9));
assert.equal(R.nextProjectId(s4),'216');
s4.deleted.push({table:'projects',key:'216',updated_at:'2026-12-01T00:00:00.000Z',updated_by:'관리자',prev:[]});
assert.equal(R.nextProjectId(s4),'217');
s4.todos.push(
  {id:9001,owner_id:member.id,title:'오늘 끝낸 개인업무',due_date:'2026-12-01',project_id:'201',task_status:'done',done:1,completed_at:'2026-12-01T01:00:00.000Z'},
  {id:9002,owner_id:member.id,title:'지금 진행중인 업무',due_date:'2026-12-02',project_id:'201',task_status:'progress',done:0,completed_at:''},
  {id:9003,owner_id:member.id,title:'내일 예정 업무',due_date:'2026-12-02',project_id:'',task_status:'todo',done:0,completed_at:''},
  {id:9004,owner_id:member.id,title:'지연된 업무',due_date:'2026-11-29',project_id:'',task_status:'todo',done:0,completed_at:''},
  {id:9005,owner_id:other.id,title:'남의 완료 업무',due_date:'2026-12-01',project_id:'',task_status:'done',done:1,completed_at:'2026-12-01T01:00:00.000Z'}
);
const pulled=R.collectMyWork(s4,member,'2026-12-01');
assert(pulled.done_text.some(x=>x.includes('오늘 끝낸 개인업무')));
assert(!pulled.done_text.some(x=>x.includes('남의 완료 업무')));
assert(pulled.progress_text.some(x=>x.includes('지금 진행중인 업무')));
assert(pulled.tomorrow_text.some(x=>x.includes('내일 예정 업무')));
assert(pulled.issues_text.some(x=>x.includes('지연된 업무')));
const existing='직접 작성한 메모\n- 지금 진행중인 업무';
const once=R.journalAppendUnique(existing,['지금 진행중인 업무','새 항목']);
assert.equal(once,'직접 작성한 메모\n- 지금 진행중인 업무\n• 새 항목');
const twice=R.journalAppendUnique(once,['지금 진행중인 업무','• 새 항목','* 새 항목']);
assert.equal(twice,once);
console.log('통과: 통합 HTML 담당 범위·권한·분류·영업일·활동·일지·예약·병합·삭제·기존 데이터·4차 내업무가져오기/중복방지');
