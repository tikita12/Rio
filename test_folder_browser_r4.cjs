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

// 1부: 실제 임시 디스크 핸들 대역으로 템플릿 복사 · 빈 템플릿 · 완료 이동 · 정리기록 · 복원 검증
class DiskFile {
  constructor(p) { this.path = p; this.kind = 'file'; this.name = path.basename(p); }
  async getFile() {
    const b = await fsp.readFile(this.path);
    const s = await fsp.stat(this.path);
    const blob = new Blob([b]);
    Object.defineProperty(blob, 'lastModified', { value: s.mtimeMs });
    return blob;
  }
  async createWritable() {
    const chunks = [];
    const target = this.path;
    return {
      async write(data) {
        if (typeof data === 'string') chunks.push(Buffer.from(data, 'utf8'));
        else if (data && typeof data.arrayBuffer === 'function') chunks.push(Buffer.from(await data.arrayBuffer()));
        else chunks.push(Buffer.from(data));
      },
      async close() { await fsp.writeFile(target, Buffer.concat(chunks)); },
      async abort() {}
    };
  }
}
class DiskDir {
  constructor(p) { this.path = p; this.kind = 'directory'; this.name = path.basename(p); }
  async getDirectoryHandle(n, opt = {}) {
    const p = path.join(this.path, n);
    try {
      const s = await fsp.stat(p);
      if (!s.isDirectory()) { const e = new Error('TypeMismatch'); e.name = 'TypeMismatchError'; throw e; }
      return new DiskDir(p);
    } catch (e) {
      if (e.code === 'ENOENT') {
        if (opt.create) { await fsp.mkdir(p, { recursive: true }); return new DiskDir(p); }
        const err = new Error('NotFound'); err.name = 'NotFoundError'; throw err;
      }
      throw e;
    }
  }
  async getFileHandle(n, opt = {}) {
    const p = path.join(this.path, n);
    try {
      const s = await fsp.stat(p);
      if (!s.isFile()) { const e = new Error('TypeMismatch'); e.name = 'TypeMismatchError'; throw e; }
      return new DiskFile(p);
    } catch (e) {
      if (e.code === 'ENOENT') {
        if (opt.create) { await fsp.writeFile(p, ''); return new DiskFile(p); }
        const err = new Error('NotFound'); err.name = 'NotFoundError'; throw err;
      }
      throw e;
    }
  }
  async removeEntry(n, opt = {}) {
    const p = path.join(this.path, n);
    if (opt.recursive) await fsp.rm(p, { recursive: true, force: false });
    else {
      const s = await fsp.stat(p);
      if (s.isDirectory()) await fsp.rmdir(p);
      else await fsp.unlink(p);
    }
  }
  async *entries() {
    for (const e of await fsp.readdir(this.path, { withFileTypes: true })) {
      const p = path.join(this.path, e.name);
      yield [e.name, e.isDirectory() ? new DiskDir(p) : new DiskFile(p)];
    }
  }
}

async function runDiskOpsTest() {
  const html = await fsp.readFile(APP_HTML, 'utf8');
  const script2 = [...html.matchAll(/<script(?:\s+[^>]*)?>([\s\S]*?)<\/script>/g)][1][1];
  // 실제 함수 정의 추출
  const fnNames = ['projectFolderName', 'projectArchiveName', 'existingEntry', 'treeSnapshot', 'copyProjectTree', 'verifiedProjectCopy', 'pruneEmptyProjectDirs', 'createProjectFolder', 'archiveProjectFolder', 'restoreProjectArchive'];
  const lines = script2.split(/\r?\n/);
  const extracted = lines.filter(l => fnNames.some(fn => l.startsWith(`const ${fn} `) || l.startsWith(`async function ${fn}(`))).join('\n');
  const ops = new Function(`${extracted}\nreturn { createProjectFolder, archiveProjectFolder, restoreProjectArchive, treeSnapshot };`)();

  const temp = await fsp.mkdtemp(path.join(os.tmpdir(), 'rio-r4-disk-'));
  try {
    const root = new DiskDir(temp);
    // _템플릿 생성 (하위폴더 + 빈폴더 + 파일 2개)
    await fsp.mkdir(path.join(temp, '_템플릿', '01_기획'), { recursive: true });
    await fsp.mkdir(path.join(temp, '_템플릿', '02_도면'), { recursive: true });
    await fsp.mkdir(path.join(temp, '_템플릿', '빈폴더'), { recursive: true });
    await fsp.writeFile(path.join(temp, '_템플릿', '01_기획', '기획서.md'), '# 프로젝트 기획서\n내용 테스트', 'utf8');
    await fsp.writeFile(path.join(temp, '_템플릿', '02_도면', '체크리스트.txt'), '도면 확인 완료', 'utf8');

    const p1 = { id: '216', name: '신규 프레스 라인' };
    const created = await ops.createProjectFolder(root, p1);
    assert.equal(created.name, '216_신규 프레스 라인');
    assert.equal(created.count, 2);
    assert.equal(created.missingTemplate, false);
    assert.equal(await fsp.readFile(path.join(temp, created.name, '01_기획', '기획서.md'), 'utf8'), '# 프로젝트 기획서\n내용 테스트');

    // 완료 이동 + 빈 폴더 정리 + 정리기록.txt + 원본 제거 검증
    const archived = await ops.archiveProjectFolder(root, { ...p1, folder_name: created.name }, '2026-12-01', '김철수');
    assert.equal(archived.archived, '216_신규 프레스 라인_완료-2026-12-01');
    assert.equal(fs.existsSync(path.join(temp, created.name)), false);
    const arcPath = path.join(temp, '완료', '2026', archived.archived);
    assert.equal(fs.existsSync(path.join(arcPath, '빈폴더')), false);
    const logTxt = await fsp.readFile(path.join(arcPath, '정리기록.txt'), 'utf8');
    assert.match(logTxt, /완료일: 2026-12-01/);
    assert.match(logTxt, /누른 사람: 김철수/);
    assert.match(logTxt, /파일 수: 2/);

    // 복원 검증
    await ops.restoreProjectArchive(root, { ...p1, folder_name: created.name, archive_date: '2026-12-01' });
    assert.equal(fs.existsSync(path.join(temp, created.name, '01_기획', '기획서.md')), true);
    assert.equal(fs.existsSync(arcPath), false);

    // _템플릿 없을 때 빈 폴더 생성 + missingTemplate: true 검증
    await fsp.rm(path.join(temp, '_템플릿'), { recursive: true, force: true });
    const p2 = { id: '217', name: '템플릿없는 프로젝트' };
    const emptyCreated = await ops.createProjectFolder(root, p2);
    assert.equal(emptyCreated.count, 0);
    assert.equal(emptyCreated.missingTemplate, true);
    assert.equal(fs.existsSync(path.join(temp, emptyCreated.name)), true);
  } finally {
    await fsp.rm(temp, { recursive: true, force: true });
  }
}

// 2부: 헤드리스 Chrome file:// E2E 검증 + PC/360px 스크린샷
async function runChromeE2E() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'rio-r4-chrome-'));
  const profile = path.join(temp, 'profile');
  const proc = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'
  ], { stdio: 'ignore' });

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
      } else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error' && !m.params.entry.text.includes('ERR_CONNECTION_REFUSED')) {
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
    // 이 시험은 서버 없는 폴더 핸들 모드다. 실제 8765 서버에 닿지 않게 빈 포트로 바꾼다.
    const testHtml = path.join(temp, 'test.html');
    fs.writeFileSync(testHtml, fs.readFileSync(APP_HTML, 'utf8').replaceAll('127.0.0.1:8765', '127.0.0.1:18767'));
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
      document.getElementById('username').value = 'chulsoo';
      document.getElementById('password').value = 'rio2026!';
      document.getElementById('login-form').requestSubmit();
    })()`);
    await waitFor("!document.getElementById('app-view').hidden", '앱 로그인 완료');

    // 임시 디스크 대역 핸들 주입 (showDirectoryPicker 모의)
    await evalJS(`(() => {
      function mkFile(name, text, mtime = Date.now()) {
        let data = typeof text === 'string' ? new TextEncoder().encode(text) : text;
        let lm = mtime;
        return {
          kind: 'file', name,
          async getFile() {
            const b = new Blob([data]);
            Object.defineProperty(b, 'lastModified', { value: lm });
            return b;
          },
          async createWritable() {
            const parts = [];
            return {
              async write(chunk) {
                if (typeof chunk === 'string') parts.push(new TextEncoder().encode(chunk));
                else if (chunk && typeof chunk.arrayBuffer === 'function') parts.push(new Uint8Array(await chunk.arrayBuffer()));
                else parts.push(new Uint8Array(chunk));
              },
              async close() {
                const len = parts.reduce((a, b) => a + b.length, 0);
                const out = new Uint8Array(len);
                let off = 0; for (const p of parts) { out.set(p, off); off += p.length; }
                data = out; lm = Date.now();
              },
              async abort() {}
            };
          }
        };
      }
      function mkDir(name, init = {}) {
        const map = new Map(Object.entries(init));
        const dir = {
          kind: 'directory', name, _map: map,
          async queryPermission() { return 'granted'; },
          async requestPermission() { return 'granted'; },
          async getDirectoryHandle(n, opt = {}) {
            if (map.has(n)) {
              const v = map.get(n);
              if (v.kind !== 'directory') { const e = new Error('TypeMismatch'); e.name = 'TypeMismatchError'; throw e; }
              return v;
            }
            if (opt.create) { const d = mkDir(n); map.set(n, d); return d; }
            const e = new Error('NotFound'); e.name = 'NotFoundError'; throw e;
          },
          async getFileHandle(n, opt = {}) {
            if (map.has(n)) {
              const v = map.get(n);
              if (v.kind !== 'file') { const e = new Error('TypeMismatch'); e.name = 'TypeMismatchError'; throw e; }
              return v;
            }
            if (opt.create) { const f = mkFile(n, ''); map.set(n, f); return f; }
            const e = new Error('NotFound'); e.name = 'NotFoundError'; throw e;
          },
          async removeEntry(n) { map.delete(n); },
          async *entries() { for (const [k, v] of map.entries()) yield [k, v]; }
        };
        return dir;
      }
      const root = mkDir('리오공용폴더', {
        '_템플릿': mkDir('_템플릿', {
          '01_기획': mkDir('01_기획', { '기획서.md': mkFile('기획서.md', '# 표준 기획서\\n1. 개요\\n2. 일정') }),
          '02_도면': mkDir('02_도면', { '체크리스트.txt': mkFile('체크리스트.txt', '도면 검토 항목 목록') }),
          '빈폴더': mkDir('빈폴더')
        }),
        '201_스마트공장 P3초기': mkDir('201_스마트공장 P3초기', {
          '설계도면.txt': mkFile('설계도면.txt', 'P3 초기 설계 승인본'),
          '견적서.md': mkFile('견적서.md', '창원정밀 견적 요약')
        })
      });
      window.__mockRoot = root;
      window.showDirectoryPicker = async () => root;
    })()`);

    // 1. 공용 폴더 탭 이동 및 폴더 연결
    await evalJS(`document.querySelector('[data-tab="folders"]').click()`);
    await sleep(300);
    await evalJS(`document.getElementById('project-folder-connect').click()`);
    await sleep(500);
    const connState = await evalJS(`({ status: document.getElementById('project-folder-status').textContent, btn: document.getElementById('project-folder-connect').textContent })`);
    assert.match(connState.status, /리오공용폴더/);
    assert.equal(connState.btn, '폴더 바꾸기');

    // 2. [+ 새 프로젝트] 1줄 폼으로 프로젝트 생성 (번호 자동 216, _템플릿 복사)
    await evalJS(`(() => {
      const f = document.getElementById('pf-create-form');
      f.elements.name.value = '신규 프레스 라인';
      f.elements.id.value = '';
      f.requestSubmit();
    })()`);
    await sleep(700);
    const createdRow = await evalJS(`(() => {
      const r = document.querySelector('[data-folder-row="216"]');
      return r ? { name: r.querySelector('.pf-row-name').textContent, count: r.querySelector('[data-folder-count]').textContent } : null;
    })()`);
    assert(createdRow, '자동 번호 216 프로젝트 행이 생성되어야 함');
    assert.equal(createdRow.name, '216 신규 프레스 라인');
    assert.equal(createdRow.count, '파일 2개');

    // 3. [열기] 클릭 → 인라인 파일 펼침 확인
    await evalJS(`document.querySelector('[data-folder-row="216"] [data-folder-action="toggle"]').click()`);
    await sleep(400);
    const drawerText = await evalJS(`document.querySelector('[data-folder-drawer="216"]').textContent`);
    assert.match(drawerText, /01_기획/);
    assert.match(drawerText, /02_도면/);

    // PC 스크린샷 (공용 폴더)
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R4-FOLDER-PC-2026-12-01.png'));

    // 360px 모바일 확인 & 스크린샷 (공용 폴더)
    await call('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: true });
    await sleep(300);
    const folder360 = await evalJS(`({ w: window.innerWidth, sw: document.documentElement.scrollWidth })`);
    assert.equal(folder360.w, 360);
    assert(folder360.sw <= 360, `공용 폴더 360px 가로 넘침: ${folder360.sw}`);
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R4-FOLDER-360-2026-12-01.png'));

    await call('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(200);

    // 4. 오른쪽 구석 파일 검색 → 결과만 덮어 표시 → 지우면 원복
    await evalJS(`(() => { const s = document.getElementById('pf-search'); s.value = '기획서'; s.dispatchEvent(new Event('input', { bubbles: true })); })()`);
    await sleep(450);
    const searchRes = await evalJS(`({ mainHidden: document.getElementById('pf-main-view').hidden, searchHidden: document.getElementById('pf-search-view').hidden, text: document.getElementById('pf-search-results').textContent })`);
    assert.equal(searchRes.mainHidden, true);
    assert.equal(searchRes.searchHidden, false);
    assert.match(searchRes.text, /기획서\.md/);
    await evalJS(`document.getElementById('pf-search-clear').click()`);
    await sleep(250);
    const backRes = await evalJS(`({ mainHidden: document.getElementById('pf-main-view').hidden, searchHidden: document.getElementById('pf-search-view').hidden })`);
    assert.equal(backRes.mainHidden, false);
    assert.equal(backRes.searchHidden, true);

    // 5. [완료] 클릭 → 1회 확인 → 완료 폴더 이동 + 정리기록.txt + 토스트 되돌리기
    await evalJS(`document.querySelector('[data-folder-row="216"] [data-folder-action="complete"]').click()`);
    await sleep(250);
    await evalJS(`document.getElementById('ask-ok').click()`);
    await sleep(700);
    const afterComplete = await evalJS(`(async () => {
      const inActive = !!document.querySelector('#project-folder-list [data-folder-row="216"]');
      const inArchived = !!document.querySelector('#pf-archived-list [data-folder-row="216"]');
      const toastHasUndo = document.getElementById('toast').textContent.includes('되돌리기');
      const rootHasOrig = window.__mockRoot._map.has('216_신규 프레스 라인');
      const doneDir = window.__mockRoot._map.get('완료');
      const yearDir = doneDir && [...doneDir._map.values()][0];
      const arcDir = yearDir && [...yearDir._map.values()][0];
      const hasEmpty = arcDir ? arcDir._map.has('빈폴더') : true;
      const logHandle = arcDir ? arcDir._map.get('정리기록.txt') : null;
      const logText = logHandle ? await (await logHandle.getFile()).text() : '';
      return { inActive, inArchived, toastHasUndo, rootHasOrig, hasEmpty, logText };
    })()`);
    assert.equal(afterComplete.inActive, false);
    assert.equal(afterComplete.inArchived, true);
    assert.equal(afterComplete.toastHasUndo, true);
    assert.equal(afterComplete.rootHasOrig, false);
    assert.equal(afterComplete.hasEmpty, false);
    assert.match(afterComplete.logText, /누른 사람: 김철수/);

    // 6. _템플릿 없는 경우 빈 폴더 + 한 줄 안내 확인
    await evalJS(`(() => {
      window.__mockRoot._map.delete('_템플릿');
      const f = document.getElementById('pf-create-form');
      f.elements.name.value = '빈템플릿 프로젝트';
      f.elements.id.value = '';
      f.requestSubmit();
    })()`);
    await sleep(600);
    const missingTpl = await evalJS(`({ notice: document.getElementById('project-folder-progress').textContent, hidden: document.getElementById('project-folder-progress').hidden })`);
    assert.equal(missingTpl.hidden, false);
    assert.match(missingTpl.notice, /_템플릿/);

    // 7. 프로젝트형 표 입력, 내 업무 중복 방지, 저장 및 재열기
    await evalJS(`store.tx(s => { const t=s.checklist.find(x => x.assignee===me.name); t.task_status='progress'; t.done=0; });`);
    await evalJS(`document.querySelector('[data-tab="tasks"]').click()`);
    await sleep(250);
    await evalJS(`document.querySelector('[data-task-view="journals"]').click()`);
    await sleep(350);
    const jInit = await evalJS(`(() => {const f=document.getElementById('tj-journal');return {hasForm:!!f, sections:[...f.querySelectorAll('[data-jt-list]')].map(x=>x.dataset.jtList), memo:!!f.querySelector('[name=memo]'),pull:!!document.getElementById('tj-pull-work'),save:!!document.getElementById('tj-save-btn'),pastOpen:document.getElementById('tj-past-details').open,advOpen:document.getElementById('tj-adv-details').open};})()`);
    assert.equal(jInit.hasForm,true); assert.deepEqual(jInit.sections,['today','plans','issues']); assert(jInit.memo && jInit.pull && jInit.save); assert.equal(jInit.pastOpen,false); assert.equal(jInit.advOpen,false);
    await evalJS(`(() => {document.querySelector('[data-jt-add="today"]').click();const row=[...document.querySelectorAll('[data-kind="today"]')].at(-1);const v=row.querySelector('[data-key="text"]');v.value='직접 작성한 오늘 업무';v.dispatchEvent(new Event('input',{bubbles:true}));row.querySelector('[data-key="hours"]').value='2';})()`);
    await evalJS(`document.getElementById('tj-pull-work').click()`); await sleep(100);
    const afterPull1=await evalJS(`readJournalForm(document.getElementById('tj-journal'))`);
    assert(afterPull1.today.some(x=>x.text==='직접 작성한 오늘 업무'));
    assert(afterPull1.today.some(x=>x.text!=='직접 작성한 오늘 업무'),'본인 진행 중 체크리스트를 가져와야 함');
    await evalJS(`document.getElementById('tj-pull-work').click()`); await sleep(100);
    const afterPull2=await evalJS(`readJournalForm(document.getElementById('tj-journal'))`); assert.deepEqual(afterPull2,afterPull1,'두 번 가져와도 중복 없이 기존 줄 유지');
    await evalJS(`document.getElementById('tj-journal').requestSubmit()`); await sleep(400);
    const saved=await evalJS(`readJournalForm(document.getElementById('tj-journal'))`); assert.deepEqual(saved,afterPull1,'저장 후 다시 읽으면 표가 유지됨');

    // PC 스크린샷 (업무일지)
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R4-JOURNAL-PC-2026-12-01.png'));

    // 360px 모바일 확인 & 스크린샷 (업무일지)
    await call('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: true });
    await sleep(300);
    const journal360 = await evalJS(`({ w: window.innerWidth, sw: document.documentElement.scrollWidth })`);
    assert.equal(journal360.w, 360);
    assert(journal360.sw <= 360, `업무일지 360px 가로 넘침: ${journal360.sw}`);
    if (CAPTURE) await shot(path.join(OUT_DIR, 'RIO-R4-JOURNAL-360-2026-12-01.png'));

    assert.deepEqual(errors, [], '콘솔 오류 발생: ' + errors.join('; '));
  } finally {
    if (ws) try { ws.close(); } catch {}
    proc.kill();
    setTimeout(() => { try { fs.rmSync(temp, { recursive: true, force: true }); } catch {} }, 500);
  }
}

(async () => {
  await runDiskOpsTest();
  await runChromeE2E();
  console.log(`통과: 4차 공용 폴더(임시 디스크 템플릿 복사·완료·정리기록·복원·검색)·업무일지(즉시 템플릿·내업무가져오기 중복방지·저장)·360px 넘침 0·콘솔 오류 0${CAPTURE ? ' · 스크린샷 4장 저장' : ''}`);
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
