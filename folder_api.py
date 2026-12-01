import os, re, json, shutil, threading, time
from pathlib import Path, PureWindowsPath
from datetime import date

CONFIG = Path(__file__).resolve().parent / 'data' / 'folder-config.json'
LOCK = threading.RLock()

def root():
    value = os.environ.get('RIO_SHARED_ROOT')
    if not value:
        try: value = json.loads(CONFIG.read_text(encoding='utf-8')).get('root')
        except (OSError, ValueError): pass
    return Path(value or (Path.home() / 'Documents' / '리오공용폴더')).expanduser().resolve()

def initialize():
    base = root(); base.mkdir(parents=True, exist_ok=True)
    template = base / '_템플릿'; template.mkdir(exist_ok=True)
    (base / '완료').mkdir(exist_ok=True)
    if not any(template.iterdir()):
        for name in ('01_기획', '02_설계', '03_개발', '04_시험', '05_납품'):
            (template / name).mkdir(exist_ok=True)
    return base

def safe(path, allow_root=False):
    if not isinstance(path, str) or '\x00' in path or PureWindowsPath(path).is_absolute() or PureWindowsPath(path).drive or Path(path).is_absolute(): raise ValueError('상대 경로만 사용할 수 있습니다.')
    parts = path.replace('\\', '/').split('/')
    if any(p in ('..', '.') for p in parts): raise ValueError('상위 경로는 사용할 수 없습니다.')
    base = root().resolve(); target = (base / path.replace('\\', '/')).resolve()
    if not target.is_relative_to(base) or (target == base and not allow_root): raise ValueError('공용 폴더 밖의 경로는 사용할 수 없습니다.')
    return target

def name_check(name):
    if not isinstance(name, str) or not name.strip() or name != name.strip() or name in ('.','..','_템플릿','완료') or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith('.'):
        raise ValueError('폴더 이름이 올바르지 않습니다.')
    safe(name)
    return name

def create(name):
    name_check(name)
    with LOCK:
        base = initialize(); target = safe(name)
        if target.exists():
            if not target.is_dir(): raise ValueError('같은 이름의 파일이 있습니다.')
            return {'ok':True,'path':name,'name':name,'count':0,'existing':True}
        shutil.copytree(base / '_템플릿', target, symlinks=False)
        return {'ok':True,'path':name,'name':name,'count':sum(1 for _ in target.rglob('*')),'existing':False}

def complete(name, day=None, actor=''):
    name_check(name)
    with LOCK:
        base=initialize(); src=safe(name)
        if not src.is_dir(): raise ValueError('프로젝트 폴더가 없습니다.')
        day=date.fromisoformat(day).isoformat() if day else date.today().isoformat()
        dest=base/'완료'/day[:4]/(name+'_완료-'+day); safe(str(dest.relative_to(base)))
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists(): raise ValueError('같은 완료 폴더가 이미 있습니다.')
        shutil.move(str(src),str(dest))
        try:
            record=dest/'정리기록.txt'
            if record.exists():
                with record.open('a',encoding='utf-8') as f: f.write('\n')
            with record.open('a',encoding='utf-8') as f: f.write(f'완료일: {day}\n원래 폴더: {name}\n담당: {actor}\n')
        except Exception:
            shutil.move(str(dest),str(src)); raise
        return {'ok':True,'path':dest.relative_to(base).as_posix(),'original':name}

def restore(path, original):
    name_check(original)
    with LOCK:
        src=safe(path); base=initialize(); dest=safe(original)
        if not str(path).replace('\\','/').startswith('완료/'): raise ValueError('완료 폴더만 복원할 수 있습니다.')
        if not src.is_dir() or dest.exists(): raise ValueError('복원할 폴더가 없거나 원래 위치에 같은 폴더가 있습니다.')
        shutil.move(str(src),str(dest)); return {'ok':True,'path':original}

def _retry(fn):
    # Windows는 다른 쪽이 파일을 바꾸는 순간의 읽기·교체를 PermissionError로 거절한다
    for _ in range(40):
        try: return fn()
        except PermissionError: time.sleep(0.05)
    raise BlockingIOError('공유 데이터를 다른 PC가 쓰는 중입니다. 잠시 후 다시 시도합니다.')

# rio-data.json은 고정 경로만 사용한다. 잠금 파일은 여러 PC의 저장을 직렬화한다.
def shared_read():
    import hashlib
    target = safe('rio-data.json')
    if not target.exists(): return {'content': None, 'revision': None}
    data = _retry(target.read_bytes)
    if len(data) > 20 * 1024 * 1024: raise ValueError('공유 데이터가 너무 큽니다.')
    return {'content': data.decode('utf-8'), 'revision': hashlib.sha256(data).hexdigest()}

def shared_write(content, revision):
    import tempfile
    if not isinstance(content, str) or not isinstance(json.loads(content), dict): raise ValueError('공유 데이터 형식이 올바르지 않습니다.')
    raw = content.encode('utf-8')
    if len(raw) > 20 * 1024 * 1024: raise ValueError('공유 데이터가 너무 큽니다.')
    base = root()
    if not base.is_dir(): raise ValueError('공용 폴더가 없습니다.')
    lock = safe('.rio-data.lock')
    try:
        if time.time() - lock.stat().st_mtime > 60: lock.unlink()  # 저장 중 꺼진 PC가 남긴 잠금
    except FileNotFoundError: pass
    try: fd = _retry(lambda: os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError: raise BlockingIOError('다른 PC에서 저장 중입니다. 잠시 후 다시 시도합니다.')
    tmp = None
    try:
        os.close(fd)
        if shared_read()['revision'] != revision: raise BlockingIOError('다른 PC가 먼저 저장했습니다. 다시 읽고 합칩니다.')
        target = safe('rio-data.json')
        with tempfile.NamedTemporaryFile(dir=base, prefix='.rio-data-', suffix='.tmp', delete=False) as f:
            tmp = f.name; f.write(raw); f.flush(); os.fsync(f.fileno())
        _retry(lambda: os.replace(tmp, target)); tmp = None
        return shared_read()
    finally:
        if tmp and os.path.exists(tmp): os.unlink(tmp)
        _retry(lambda: os.unlink(lock))
