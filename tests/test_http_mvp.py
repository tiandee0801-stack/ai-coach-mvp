import importlib.util,json,sys,tempfile,threading,unittest,urllib.request,urllib.error,http.cookiejar
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location('lf_mvp_http',ROOT/'server.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class HTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory();cls.server=module.ThreadingHTTPServer(('127.0.0.1',0),module.Handler);cls.server.app=module.App(cls.temp.name,rules_only=True)
  cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start();cls.base=f'http://127.0.0.1:{cls.server.server_port}'
 @classmethod
 def tearDownClass(cls):
  cls.server.shutdown();cls.server.server_close()
  for _,vision in cls.server.app.spaces.values():vision.pool.shutdown(wait=True)
  cls.temp.cleanup()
 def client(self):return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
 def req(self,client,path,data=None,method=None,headers=None):
  h={'Content-Type':'application/json',**(headers or {})};body=json.dumps(data).encode() if data is not None else None
  req=urllib.request.Request(self.base+path,body,h,method=method)
  try:
   with client.open(req,timeout=15) as r:return r.status,json.load(r),r.headers
  except urllib.error.HTTPError as e:return e.code,json.load(e),e.headers
 def test_no_code_health_and_private_headers(self):
  status,data,h=self.req(self.client(),'/api/health');self.assertEqual(status,200);self.assertEqual(data['app'],'life-coach-mvp');self.assertIn('no-store',h['Cache-Control']);self.assertIn('HttpOnly',h['Set-Cookie'])
 def test_independent_spaces(self):
  a,b=self.client(),self.client()
  profile=dict(goal='habit',experience='beginner',equipment='none',minutes=15,limitations='none',note='isolated-test')
  self.assertEqual(self.req(a,'/api/profile',profile)[0],200)
  self.assertIsNone(self.req(b,'/api/state')[1]['profile']);self.assertEqual(self.req(a,'/api/state')[1]['profile']['note'],'isolated-test')
 def test_foreign_origin_denied(self):
  status,data,_=self.req(self.client(),'/api/profile',{},headers={'Origin':'https://unrelated.example'});self.assertEqual(status,403);self.assertEqual(data['code'],'origin_denied')
 def test_malformed_body(self):
  req=urllib.request.Request(self.base+'/api/profile',b'{broken',{'Content-Type':'application/json'})
  with self.assertRaises(urllib.error.HTTPError) as cm:self.client().open(req)
  self.assertEqual(cm.exception.code,400)
 def test_missing_job_and_traversal(self):
  self.assertEqual(self.req(self.client(),'/api/jobs/'+'a'*32)[0],404)
  req=urllib.request.Request(self.base+'/../server.py')
  with self.assertRaises(urllib.error.HTTPError) as cm:self.client().open(req)
  self.assertEqual(cm.exception.code,404)
 def test_video_size_and_type(self):
  self.assertEqual(self.req(self.client(),'/api/video',{})[0],415)
 def test_disabled_coach_preserves_record(self):
  client=self.client();self.req(client,'/api/profile',dict(goal='habit',experience='beginner',equipment='none',minutes=15,limitations='none',note=''))
  state=self.req(client,'/api/state')[1];template=state['templates'][0]
  status,data,_=self.req(client,'/api/sessions',{'templateId':template['id'],'idempotencyKey':'http_create_key_123','acknowledged':True});self.assertEqual(status,200)
  sid=data['activeSessionId'];status,_,_=self.req(client,'/api/coach',{'sessionId':sid,'message':'动作如何拍摄？'});self.assertEqual(status,503)
  self.assertTrue(any(s['id']==sid for s in self.req(client,'/api/state')[1]['sessions']))
if __name__=='__main__':unittest.main()
