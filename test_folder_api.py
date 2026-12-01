import base64, json, os, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
import app

class FolderApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); os.environ['RIO_SHARED_ROOT']=self.tmp.name
        self.server=app.Server(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); os.environ.pop('RIO_SHARED_ROOT',None); self.tmp.cleanup()
    def call(self,path,body=None,origin=None):
        headers={}
        if origin: headers['Origin']=origin
        data=None if body is None else json.dumps(body).encode()
        if data is not None: headers['Content-Type']='application/json'
        req=urllib.request.Request(self.url+path,data=data,headers=headers)
        with urllib.request.urlopen(req) as res: return json.load(res)
    def test_flow(self):
        self.call('/api/folders/status'); base=Path(self.tmp.name)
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
        (Path(self.tmp.name) / 'sample.pdf').write_bytes(data)
        result = self.call('/api/folders/file?path=sample.pdf')
        self.assertEqual(base64.b64decode(result['base64']), data)
        self.assertEqual(result['mime'], 'application/pdf')
        self.assertNotIn('content', result)

    def test_symlink_escape(self):
        outside=tempfile.TemporaryDirectory()
        try:
            try: (Path(self.tmp.name)/'link').symlink_to(outside.name,target_is_directory=True)
            except OSError: self.skipTest('심볼릭 링크 생성 권한 없음')
            with self.assertRaises(urllib.error.HTTPError): self.call('/api/folders/list?path=link')
        finally: outside.cleanup()

if __name__ == '__main__': unittest.main()
