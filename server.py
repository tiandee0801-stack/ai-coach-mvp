#!/usr/bin/env python3
"""AI Coach session MVP. Isolated visitor workspaces and shared bounded vision."""
from __future__ import annotations
import argparse,hashlib,json,os,re,secrets,socket,sys,threading
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs
ROOT=Path(__file__).resolve().parent
WORKSPACE_PIVOT=ROOT.parent.parent/'pivot-agent'
PIVOT=WORKSPACE_PIVOT if (WORKSPACE_PIVOT/'mobile_backend.py').is_file() else ROOT/'vendor'/'pivot_mobile'
sys.path.insert(0,str(PIVOT))
from mobile_backend import VideoManager,MAX_VIDEO
from engine import RequestError
from domain import DomainError
from coach_service import CoachService,CoachServiceError,knowledge_info
from consultation_store import ConsultationStore
from standalone_coach import answer_standalone
WEB=ROOT/'web'
MIME={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.webmanifest':'application/manifest+json'}
CONSULTATION_PATH = re.compile(r'/api/consultations/([0-9a-f]{32})')
CONSULTATION_TURNS_PATH = re.compile(r'/api/consultations/([0-9a-f]{32})/turns')
CONSULTATION_FEEDBACK_PATH = re.compile(r'/api/consultations/([0-9a-f]{32})/feedback')
PRIVATE_NETWORKS = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def private_lan_address(value):
    try:
        address = IPv4Address(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Use the private IPv4 address of this Mac.') from exc
    if not any(address in network for network in PRIVATE_NETWORKS):
        raise argparse.ArgumentTypeError('Use the private IPv4 address of this Mac.')
    return str(address)

class App:
 def __init__(self,path,origin='',rules_only=False,lan_address=None):
  self.root=Path(path).expanduser().resolve();self.root.mkdir(parents=True,exist_ok=True)
  self.origin=origin.rstrip('/');self.lock=threading.Lock();self.vision_lock=threading.Lock();self.spaces={}
  self.lan_address=lan_address
  self.coach=CoachService() if not rules_only else None
 def allowed_origins(self,port):
  if self.lan_address:
   host=f'{self.lan_address}:{port}'
   return {host:f'http://{host}'}
  hosts=(f'127.0.0.1:{port}',f'localhost:{port}')
  origins={host:f'http://{host}' for host in hosts}
  if self.origin:origins[urlsplit(self.origin).netloc.lower()]=self.origin
  return origins
 def space(self,token):
  key=hashlib.sha256(token.encode()).hexdigest()
  with self.lock:
   if key not in self.spaces:
    if len(self.spaces)>=40:raise DomainError('当前体验人数较多，请稍后再试。','capacity',503)
    db=self.root/key/'coach.sqlite3';db.parent.mkdir(parents=True,exist_ok=True)
    vision=VideoManager(db);vision.lock=self.vision_lock
    store=ConsultationStore(db)
    self.spaces[key]=(store,vision)
   return self.spaces[key]
 def info(self):
  from video_engine.exercises import public_exercises
  return {'app':'life-coach-mvp','version':'1.5.0','coach':self.coach.info() if self.coach else {'available':False,'label':'模型未开启'},'vision':{'available':True,'exercises':public_exercises()},'knowledge':knowledge_info()}

class Handler(BaseHTTPRequestHandler):
 server_version='LifeCoach/1.0'
 def setup(self):
  super().setup();self.connection.settimeout(100)
 def log_message(self,*_):pass
 def send(self,status,data,mime='application/json; charset=utf-8',headers=None):
  if isinstance(data,dict) and 'sessions' in data:data={**data,'knowledge':knowledge_info()}
  if isinstance(data,(dict,list)):data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
  elif isinstance(data,str):data=data.encode()
  self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)))
  self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
  if getattr(self,'new_cookie',None):self.send_header('Set-Cookie',self.new_cookie)
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers()
  if self.command!='HEAD':
   try:self.wfile.write(data)
   except (BrokenPipeError,ConnectionResetError):pass
 def fail(self,status,message,code='invalid_input'):self.send(status,{'error':message,'code':code})
 def guard(self,fn):
  try:
   app=self.server.app;port=self.server.server_port
   origin=app.allowed_origins(port).get(self.headers.get('Host','').lower())
   if origin is None:return self.fail(403,'请从已配置的AI Coach地址访问。','host_denied')
   if self.command not in ('GET','HEAD') and ((self.headers.get('Origin') and self.headers['Origin']!=origin) or self.headers.get('Sec-Fetch-Site')=='cross-site'):return self.fail(403,'请从AI Coach页面内操作。','origin_denied')
   try:
    cookie=SimpleCookie(self.headers.get('Cookie',''));token=cookie['lf_space'].value if 'lf_space'in cookie else ''
   except Exception:token=''
   new_token=not re.fullmatch('[0-9a-f]{48}',token)
   if new_token:token=secrets.token_hex(24)
   consultation_route=urlsplit(self.path).path.startswith('/api/consultations')
   if new_token or consultation_route:
    max_age=34560000 if consultation_route else 604800
    secure='; Secure' if urlsplit(origin).scheme=='https' else ''
    self.new_cookie=f'lf_space={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}'
   self.store,self.vision=app.space(token);fn()
  except (DomainError,RequestError) as e:self.fail(getattr(e,'status',400),str(e),getattr(e,'code','invalid_input'))
  except (TimeoutError,socket.timeout):self.fail(408,'请求超时，请在历史中核对最新结果。','timeout')
  except (BrokenPipeError,ConnectionResetError):pass
  except Exception as e:
   print('AI Coach request failure: '+type(e).__name__,flush=True);self.fail(500,'服务暂时不可用，请刷新后核对。','service_error')
 def do_GET(self):self.guard(self.get)
 do_HEAD=do_GET
 def get(self):
  path=urlsplit(self.path).path
  if path=='/api/health':
   d=self.server.app.info();d['vision']=self.vision.info();return self.send(200,d)
  if path=='/api/state':return self.send(200,self.store.state())
  if path=='/api/consultations':return self.send(200,{'consultations':self.store.list_consultations()})
  if (match:=CONSULTATION_PATH.fullmatch(path)):
   return self.send(200,{'consultation':self.store.get_consultation(match[1])})
  if path=='/api/export':return self.send(200,self.store.handle('GET',path,{}),headers={'Content-Disposition':'attachment; filename="AI-Coach-records.json"'})
  if path.startswith('/api/jobs/'):return self.send(200,self.vision.get(path.rsplit('/',1)[-1]))
  if path.startswith('/media/'):return self.media(path)
  if path.startswith('/api/'):return self.fail(404,'接口不存在。','not_found')
  f=(WEB/('index.html' if path=='/' else path.lstrip('/'))).resolve()
  if WEB not in f.parents or not f.is_file() or f.suffix not in MIME:return self.fail(404,'页面不存在。','not_found')
  return self.send(200,f.read_bytes(),MIME[f.suffix])
 def media(self,path):
  name=path.rsplit('/',1)[-1]
  if not re.fullmatch('[0-9a-f]{32}\.mp4',name):return self.fail(404,'视频不存在。','not_found')
  job=self.vision.get(name[:-4]);f=self.vision.media/name
  if job['status']!='done' or not f.is_file():return self.fail(404,'视频不存在或已经删除。','not_found')
  size=f.stat().st_size;start=0;end=size-1;status=200
  if self.headers.get('Range'):
   match=re.fullmatch(r'bytes=(\d*)-(\d*)',self.headers['Range'])
   if not match or not any(match.groups()):return self.send(416,b'','video/mp4',{'Content-Range':f'bytes */{size}'})
   first,last=match.groups()
   if first:start=int(first);end=min(int(last),end) if last else end
   else:start=max(0,size-int(last))
   if start>end or start>=size:return self.send(416,b'','video/mp4',{'Content-Range':f'bytes */{size}'})
   status=206
  self.send_response(status)
  for k,v in {'Content-Type':'video/mp4','Content-Length':str(end-start+1),'Cache-Control':'no-store','Accept-Ranges':'bytes','X-Content-Type-Options':'nosniff'}.items():self.send_header(k,v)
  if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
  self.end_headers()
  if self.command!='HEAD':
   with f.open('rb') as stream:
    stream.seek(start);remaining=end-start+1
    while remaining:
     block=stream.read(min(65536,remaining))
     if not block:break
     self.wfile.write(block);remaining-=len(block)
 def read_json(self,*,strip_internal=True):
  try:n=int(self.headers.get('Content-Length','0'))
  except ValueError:n=0
  if not 0<n<=100000:raise DomainError('请求内容为空或过大。','bad_body',413)
  try:data=json.loads(self.rfile.read(n))
  except (ValueError,UnicodeDecodeError):raise DomainError('请求格式不正确。','bad_json',400)
  if not isinstance(data,dict):raise DomainError('请求须为对象。')
  return {k:v for k,v in data.items() if not k.startswith('_')} if strip_internal else data
 def do_POST(self):self.guard(self.post)
 def post(self):
  parsed=urlsplit(self.path);path=parsed.path
  if path=='/api/video':
   try:n=int(self.headers.get('Content-Length','0'))
   except ValueError:n=0
   if not 1<=n<=MAX_VIDEO:raise DomainError('请选择60 MB以内的视频。','video_size',413)
   mime=self.headers.get_content_type()
   if not mime.startswith('video/') and mime!='application/octet-stream':raise DomainError('请选择视频文件。','bad_video',415)
   q=parse_qs(parsed.query)
   return self.send(202,self.vision.upload(self.rfile,n,q.get('side',['left'])[0],q.get('exercise',['bicep_curl'])[0]))
  if (match:=CONSULTATION_FEEDBACK_PATH.fullmatch(path)):
   feedback=self.store.set_consultation_feedback(match[1],self.read_json(strip_internal=False))
   return self.send(200,{'feedback':feedback})
  body=self.read_json()
  if (match:=CONSULTATION_TURNS_PATH.fullmatch(path)):
   return self.post_consultation_turn(match[1],body)
  if path=='/api/coach' or re.fullmatch('/api/sessions/[0-9a-f]{32}/summary',path):
   sid=body.get('sessionId') if path=='/api/coach' else path.split('/')[3]
   context=self.store.context(sid)
   if not self.server.app.coach:raise DomainError('Coach模型未开启。','coach_unavailable',503)
   try:
    if path=='/api/coach':
     message=body.get('message','')
     if not isinstance(message,str) or not message.strip() or len(message)>800:raise DomainError('请输入800字以内的问题。')
     result=self.server.app.coach.answer(context,message)
     if (self.store.state().get('profile') or {}).get('updatedAt')!=(context.get('currentProfile') or {}).get('updatedAt'):
      raise DomainError('训练条件已更新，请按最新条件重新提问。','profile_changed',409)
     state=self.store.append_answer(sid,message,result,expected_revision=context['session']['revision'])
     return self.send(200,{'answer':result,**state})
    if not context['session'].get('feedback'):raise DomainError('请先填写实际训练反馈。','feedback_required',409)
    result=self.server.app.coach.summarize(context)
    if (self.store.state().get('profile') or {}).get('updatedAt')!=(context.get('currentProfile') or {}).get('updatedAt'):
     raise DomainError('训练条件已更新，请核对后重新生成总结。','profile_changed',409)
    state=self.store.save_summary(sid,result,context['session']['revision'])
    return self.send(200,{'summary':result,**state})
   except (DomainError,RequestError):raise
   except Exception as e:
    print('Coach inference failure: '+type(e).__name__,flush=True)
    if hasattr(e,'status') and hasattr(e,'code'):
     raise DomainError(str(e),e.code,e.status)
    raise DomainError('本次Coach生成未通过检查，请重试。原训练记录仍已保留。','coach_failed',502)
  return self.send(200,self.store.handle('POST',path,body))
 def post_consultation_turn(self,ident,body):
  def answer(turns,turn_input,language):
   try:
    return answer_standalone(self.server.app.coach,turns,turn_input,language)
   except CoachServiceError as exc:
    raise DomainError(str(exc),exc.code,exc.status) from exc
  consultation=self.store.append_consultation_turn(ident,body,answer)
  return self.send(200,{'consultation':consultation})
 def do_DELETE(self):self.guard(self.delete)
 def delete(self):
  path=urlsplit(self.path).path
  if (match:=CONSULTATION_PATH.fullmatch(path)):
   self.store.delete_consultation(match[1])
   return self.send(200,{'deleted':True})
  if path.startswith('/api/jobs/'):
   self.vision.delete(path.rsplit('/',1)[-1]);return self.send(200,self.store.state())
  self.send(200,self.store.handle('DELETE',path,{}))

def main():
 p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8870);p.add_argument('--data',type=Path,default=ROOT/'runtime');p.add_argument('--rules-only',action='store_true')
 p.add_argument('--lan-address',type=private_lan_address,help='Bind to this Mac’s private IPv4 address for a phone on the same network.')
 args=p.parse_args()
 origin=os.environ.get('LIFE_COACH_ORIGIN','')
 if args.lan_address and origin:
  p.error('--lan-address cannot be combined with LIFE_COACH_ORIGIN.')
 os.umask(0o077)
 app=App(args.data,origin,args.rules_only,args.lan_address)
 bind=args.lan_address or '127.0.0.1'
 with ThreadingHTTPServer((bind,args.port),Handler) as server:
  server.app=app;print(f'AI Coach MVP http://{bind}:{server.server_port}/',flush=True)
  try:server.serve_forever()
  except KeyboardInterrupt:pass
if __name__=='__main__':main()
