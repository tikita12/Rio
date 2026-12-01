import folder_api
from unittest import mock
from db import hash_password
import base64, json, os, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
import app, auth
from db import init_db

class FolderApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); os.environ['RIO_SHARED_ROOT']=str(Path(self.tmp.name)/'shared')
        Path(os.environ['RIO_SHARED_ROOT']).mkdir()
        db=str(Path(self.tmp.name)/'test.db'); init_db(db)
        auth.create_user('folderadmin','가상관리자','testpass1','admin','','',db_path=db)
        auth.create_user('folderowner','가상담당자','testpass1','member','','',db_path=db)
        auth.create_user('folderother','가상타인','testpass1','member','','',db_path=db)
        with auth.connect(db) as conn:
            conn.execute("INSERT INTO projects (id,name,client,line_type,owner_name,due_date,updated_at) VALUES (?,?,?,?,?,?,?)", ('test999','가상','가상','가상','가상담당자','2027-01-01','2026-12-01'))
        self.server=app.Server(('127.0.0.1',0),app.Handler)
        self.server.db_path=db
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
        login=lambda name: self.call('/api/folders/login',{'username':name,'password':'testpass1'},token='')['token']
        self.token=login('folderadmin'); self.owner=login('folderowner'); self.other=login('folderother')
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); os.environ.pop('RIO_SHARED_ROOT',None); self.tmp.cleanup()
    def call(self,path,body=None,origin=None,token=None):
        headers={}
        if origin: headers['Origin']=origin
        if token is None: token=self.token
        if token: headers['Authorization']='Bearer '+token
        data=None if body is None else json.dumps(body).encode()
        if data is not None: headers['Content-Type']='application/json'
        req=urllib.request.Request(self.url+path,data=data,headers=headers)
        with urllib.request.urlopen(req) as res: return json.load(res)
    def test_flow(self):
        self.call('/api/folders/status'); base=Path(os.environ['RIO_SHARED_ROOT'])
        self.assertTrue((base/'_템플릿'/'01_기획').is_dir()); self.assertTrue((base/'완료').is_dir())
        created=self.call('/api/folders/create',{'name':'123_테스트'}); self.assertFalse(created['existing'])
        self.assertTrue((base/'123_테스트'/'01_기획').is_dir()); self.assertTrue(self.call('/api/folders/create',{'name':'123_테스트'})['existing'])
        result=self.call('/api/folders/complete',{'name':'123_테스트','date':'2026-12-01'})
        self.assertTrue((base/result['path']/'정리기록.txt').is_file()); self.assertFalse((base/'123_테스트').exists())
        self.call('/api/folders/restore',result); self.assertTrue((base/'123_테스트').exists())
        for name in ('../escape', 'C:\\escape', '/escape'):
            with self.assertRaises(urllib.error.HTTPError): self.call('/api/folders/create',{'name':name})
        with self.assertRaises(urllib.error.HTTPError): self.call('/api/folders/status',origin='https://example.org')
    def test_binary_file(self):
        data = b"%PDF-1.7\x00\xff\x80"
        (Path(os.environ['RIO_SHARED_ROOT']) / 'sample.pdf').write_bytes(data)
        result = self.call('/api/folders/file?path=sample.pdf')
        self.assertEqual(base64.b64decode(result['base64']), data)
        self.assertEqual(result['mime'], 'application/pdf')
        self.assertNotIn('content', result)

    def test_symlink_escape(self):
        outside=tempfile.TemporaryDirectory()
        try:
            try: (Path(os.environ['RIO_SHARED_ROOT'])/'link').symlink_to(outside.name,target_is_directory=True)
            except OSError: self.skipTest('심볼릭 링크 생성 권한 없음')
            with self.assertRaises(urllib.error.HTTPError): self.call('/api/folders/list?path=link')
        finally: outside.cleanup()

    def test_auth_and_member_permissions(self):
        with self.assertRaises(urllib.error.HTTPError) as e: self.call('/api/folders/status',token='')
        self.assertEqual(e.exception.code,401)
        login=self.call('/api/folders/login',{'username':'folderowner','password':'testpass1'},origin='null',token='')
        self.assertTrue(login['token'])
        self.call('/api/folders/create',{'name':'test999_가상'},origin='null',token=self.owner)
        with self.assertRaises(urllib.error.HTTPError) as e: self.call('/api/folders/create',{'name':'test999_가상'},token=self.other)
        self.assertEqual(e.exception.code,403)
        self.assertEqual(self.call('/api/folders/list',token=self.other)['entries'],[])
        with self.assertRaises(urllib.error.HTTPError) as e: self.call('/api/folders/config',{'root':self.tmp.name},token=self.owner)
        self.assertEqual(e.exception.code,403)
        result=self.call('/api/folders/complete',{'name':'test999_가상','date':'2026-12-01','actor':'위조'},token=self.owner)
        self.assertIn('가상담당자',(Path(os.environ['RIO_SHARED_ROOT'])/result['path']/'정리기록.txt').read_text(encoding='utf-8'))
        self.call('/api/folders/restore',result,token=self.owner)
        self.call('/api/folders/logout',{},token=self.owner)
        with self.assertRaises(urllib.error.HTTPError) as e: self.call('/api/folders/status',token=self.owner)
        self.assertEqual(e.exception.code,401)

    def fails(self,code,*args,**kw):
        with self.assertRaises(urllib.error.HTTPError) as e: self.call(*args,**kw)
        self.assertEqual(e.exception.code,code)

    def test_null_origin_needs_token_and_cookie_is_ignored(self):
        for path,body in (('status',None),('list',None),('shared-data',None),('create',{'name':'x'}),('complete',{'name':'x'}),('slack/status',None),('slack/token',{'token':''})):
            self.fails(401,'/api/folders/'+path,body,origin='null',token='')
        cookie=auth.authenticate('folderadmin','testpass1',self.server.db_path)['token']
        req=urllib.request.Request(self.url+'/api/folders/status',headers={'Cookie':'rio_session='+cookie,'Origin':'null'})
        with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(req)
        self.assertEqual(e.exception.code,401)

    def test_shared_file_is_account_and_project_source(self):
        state={'dataset_id':'t','users':[{'id':7,'username':'newbie','name':'새사원','role':'member','is_active':1,'password_hash':hash_password('changed1')}],
               'projects':[{'id':'901','name':'새 과제','owner_name':'다른사람','participants':['새사원 선임']},{'id':'902','name':'남의 과제','owner_name':'다른사람','participants':[]}]}
        first=self.call('/api/folders/shared-data',{'content':json.dumps(state,ensure_ascii=False),'revision':None})
        self.fails(401,'/api/folders/status')  # 공용 파일에 없는 계정의 이전 세션은 끊긴다
        self.fails(401,'/api/folders/login',{'username':'folderowner','password':'testpass1'},token='')
        token=self.call('/api/folders/login',{'username':'newbie','password':'changed1'},token='')['token']
        self.assertEqual(self.call('/api/folders/shared-data',token=token)['revision'],first['revision'])
        self.call('/api/folders/create',{'name':'901_새 과제'},token=token)
        self.fails(403,'/api/folders/create',{'name':'902_남의 과제'},token=token)
        self.fails(403,'/api/folders/create',{'name':'902_다른 이름'},token=token)
        self.fails(403,'/api/folders/create',{'name':'903_새 폴더/../902_남의 과제'},token=token)
        self.call('/api/folders/create',{'name':'903_방금 만든 과제'},token=token)
        self.fails(403,'/api/folders/complete',{'name':'903_방금 만든 과제'},token=token)
        self.fails(403,'/api/folders/complete',{'name':'902_남의 과제'},token=token)
        body={'content':json.dumps(state),'revision':'old'}
        self.fails(409,'/api/folders/shared-data',body,token=token)
        lock=Path(os.environ['RIO_SHARED_ROOT'])/'.rio-data.lock'; lock.write_text('')
        body['revision']=first['revision']
        self.fails(409,'/api/folders/shared-data',body,token=token)
        os.utime(lock,(0,0))
        self.call('/api/folders/shared-data',body,token=token)
        self.assertFalse(lock.exists())

    def test_shared_read_retries_windows_sharing_violation(self):
        self.call('/api/folders/shared-data',{'content':'{}','revision':None})
        real=Path.read_bytes; calls=[]
        def busy(p):
            if p.name=='rio-data.json' and not calls: calls.append(1); raise PermissionError(13,'busy')
            return real(p)
        with mock.patch.object(Path,'read_bytes',busy):
            self.assertEqual(folder_api.shared_read()['content'],'{}')
        self.assertTrue(calls)

    def test_traversal_400_and_login_throttle(self):
        for name in ('../escape','C:\\escape','/escape'): self.fails(400,'/api/folders/create',{'name':name})
        for _ in range(10): self.fails(401,'/api/folders/login',{'username':'folderadmin','password':'wrong'},token='')
        self.fails(429,'/api/folders/login',{'username':'folderadmin','password':'testpass1'},token='')

    def test_slack_token_stays_on_server(self):
        secret='xoxb-test-0000'
        self.fails(403,'/api/folders/slack/token',{'token':secret},token=self.owner)
        reply=mock.Mock(); reply.json.return_value={'ok':True,'team':'T','user':'bot'}
        with mock.patch('requests.post',return_value=reply):  # 실제 Slack 전송 없음
            self.assertNotIn(secret,json.dumps(self.call('/api/folders/slack/token',{'token':secret})))
        status=self.call('/api/folders/slack/status'); self.assertTrue(status['configured']); self.assertNotIn(secret,json.dumps(status))
        self.assertNotIn(secret.encode(),Path(self.server.db_path).read_bytes())
        self.assertTrue(self.call('/api/folders/slack/token',{'token':''})['removed'])
        self.assertFalse(self.call('/api/folders/slack/status')['configured'])

if __name__ == '__main__': unittest.main()
