"""Transactional AI Coach session domain. No video inference or LLM claims here."""
from __future__ import annotations
import copy
import hashlib
import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

CATALOG = json.loads((Path(__file__).parent/'data/catalog.json').read_text())
EXERCISES = {x['id']:x for x in CATALOG['exercises']}
TEMPLATES = {x['id']:x for x in CATALOG['templates']}
ID = re.compile(r'^[0-9a-f]{32}$')
OPEN = {'draft','active','paused','awaiting_feedback'}

class DomainError(Exception):
    def __init__(self,message,code='invalid_input',status=400):
        super().__init__(message)
        self.message,self.code,self.status=message,code,status

def now():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')

def dumps(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':'))

def text(b,key,maxlen,required=False,default=''):
    v=b.get(key,default)
    if not isinstance(v,str) or len(v)>maxlen:
        raise DomainError(f'{key} 文字格式不正确或过长。','invalid_text',422)
    v=v.strip()
    if required and not v:raise DomainError('请填写完整内容。','required',422)
    return v

def integer(v,lo,hi):
    if type(v) is not int or not lo<=v<=hi:raise DomainError(f'请输入 {lo}—{hi} 范围内的整数。','invalid_number',422)
    return v

def number(v,lo,hi):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:
        raise DomainError(f'请输入 {lo}—{hi} 范围内的数字。','invalid_number',422)
    return v

def choice(b,key,options):
    v=b.get(key)
    if not isinstance(v,str) or v not in options:raise DomainError(f'{key} 请选择有效选项。','invalid_choice',422)
    return v

def boolean(v):
    if type(v) is not bool:raise DomainError('请选择有效的开关状态。','invalid_boolean',422)
    return v

def elapsed(s):
    total=s.get('elapsedSeconds',0)
    if s.get('status')=='active' and s.get('activeSince'):
        total+=max(0,(datetime.now().astimezone()-datetime.fromisoformat(s['activeSince'])).total_seconds())
    return round(total)

class Store:
    def __init__(self,db_path):
        self.path=Path(db_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS lf_settings(key TEXT PRIMARY KEY,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lf_sessions(id TEXT PRIMARY KEY,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lf_issues(id TEXT PRIMARY KEY,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lf_operations(key TEXT PRIMARY KEY,hash TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS video_jobs(id TEXT PRIMARY KEY,data TEXT NOT NULL);
            ''')
    def db(self):
        return sqlite3.connect(str(self.path),timeout=10)
    def _profile(self,db):
        r=db.execute("SELECT data FROM lf_settings WHERE key='profile'").fetchone()
        return json.loads(r[0]) if r else None
    def _get(self,db,table,ident):
        if table not in ('lf_sessions','lf_issues','video_jobs'):raise ValueError('invalid table')
        if not isinstance(ident,str) or not ID.fullmatch(ident):raise DomainError('记录不存在。','not_found',404)
        r=db.execute(f'SELECT data FROM {table} WHERE id=?',(ident,)).fetchone()
        if not r:raise DomainError('记录不存在或已删除。','not_found',404)
        return json.loads(r[0])
    def _all(self,db,table):
        return [json.loads(r[0]) for r in db.execute(f'SELECT data FROM {table} ORDER BY rowid DESC')]
    def _put(self,db,table,obj):
        db.execute(f'INSERT OR REPLACE INTO {table}(id,data) VALUES(?,?)',(obj['id'],dumps(obj)))
    def _bump(self,s):
        s['revision']+=1;s['updatedAt']=now()
    def _revision(self,s,b):
        if integer(b.get('expectedRevision'),1,2**31-1)!=s['revision']:
            raise DomainError('记录已更新，请读取最新版本后重试。','stale_revision',409)
    def _public_session(self,db,s):
        s=copy.deepcopy(s)
        s['elapsedSeconds']=elapsed(s)
        for slot in s['exercises']:
            for obs in slot['observations']:
                try:j=self._get(db,'video_jobs',obs['jobId'])
                except DomainError:j=None
                src=(j or {}).get('result',{}).get('sourceUrl')
                exists=bool(src and (self.path.with_suffix('.assets')/'media'/f"{obs['jobId']}.mp4").is_file())
                obs['sourceUrl']=src if exists else None
                obs['mediaDeleted']=not exists
        return s
    def _state(self,db):
        sessions=[self._public_session(db,s) for s in self._all(db,'lf_sessions')]
        jobs=[]
        for j in self._all(db,'video_jobs'):
            j=copy.deepcopy(j)
            if isinstance(j.get('result'),dict):j['result']={k:v for k,v in j['result'].items() if k not in ('frames','events')}
            jobs.append(j)
        return {'profile':self._profile(db),'exercises':copy.deepcopy(CATALOG['exercises']),
                'templates':copy.deepcopy(CATALOG['templates']),'sessions':sessions,'issues':self._all(db,'lf_issues'),
                'videoJobs':jobs,'activeSessionId':next((s['id'] for s in sessions if s['status'] in OPEN),None),
                'knowledge':{'version':'pending-runtime','count':0,'method':'由知识服务返回实际索引元数据'},
                'catalogVersion':CATALOG['version']}
    def state(self):
        with self.db() as db:return self._state(db)
    def _session_result(self,db,s):
        result=self._state(db);result.update(session=self._public_session(db,s),activeSessionId=s['id']);return result
    def context(self,session_id):
        with self.db() as db:
            s=self._public_session(db,self._get(db,'lf_sessions',session_id))
            history=[]
            for a in s.get('chats',[])[-4:]:history.extend([{'role':'user','content':a['message']},{'role':'assistant','content':a['text']}])
            return {'session':s,'profile':s['profileSnapshot'],'history':history,'currentProfile':self._profile(db)}
    def append_answer(self,session_id,message,answer,expected_revision=None):
        if not isinstance(answer,dict) or answer.get('mode') not in ('local-model','rule-boundary') or answer.get('kind') not in ('answer','clarify','review','out_of_scope','limited'):
            raise DomainError('Coach 输出格式不正确。','invalid_model_result',502)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            s=self._get(db,'lf_sessions',session_id)
            if expected_revision is not None:self._revision(s,{'expectedRevision':expected_revision})
            if len(s['chats'])>=200:raise DomainError('本次会话对话较多，请新建会话。','chat_limit',409)
            a=copy.deepcopy(answer)
            a.update(id=uuid.uuid4().hex,createdAt=now(),message=text({'message':message},'message',800,True))
            a['text']=text(a,'text',6000,True)
            if not isinstance(a.get('sources',[]),list):raise DomainError('来源格式不正确。','invalid_model_result',502)
            s['chats'].append(a);self._bump(s);self._put(db,'lf_sessions',s)
            result=self._session_result(db,s);result['answer']=a;return result
    def save_summary(self,session_id,summary,expected_revision):
        if not isinstance(summary,dict) or summary.get('mode') not in ('local-model','rule-boundary'):
            raise DomainError('总结输出格式不正确。','invalid_model_result',502)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');s=self._get(db,'lf_sessions',session_id)
            self._revision(s,{'expectedRevision':expected_revision})
            if not s['feedback'] or s['status']!='completed':raise DomainError('先保存实际训练反馈，再生成总结。','feedback_required',409)
            summary=copy.deepcopy(summary);summary.update(createdAt=now(),basedOnRevision=s['revision'])
            summary['text']=text(summary,'text',8000,True)
            summary['facts']={'completedSets':sum(1 for slot in s['exercises'] for st in slot['completedSets'] if st['completed']),
                              'totalPlannedSets':sum(slot['sets'] for slot in s['exercises']),
                              'videoObservations':sum(len(slot['observations']) for slot in s['exercises']),
                              'feedback':copy.deepcopy(s['feedback']),'elapsedSeconds':elapsed(s)}
            s['summary']=summary;self._bump(s);self._put(db,'lf_sessions',s)
            result=self._session_result(db,s);result['summary']=summary;return result
    def _profile_save(self,db,b):
        p={k:choice(b,k,opts) for k,opts in {'goal':('habit','strength','learn'),'experience':('beginner','regular'),
            'equipment':('none','dumbbell','gym'),'limitations':('none','needs_review')}.items()}
        p.update(minutes=integer(b.get('minutes'),5,120),note=text(b,'note',500),updatedAt=now())
        db.execute("INSERT OR REPLACE INTO lf_settings VALUES('profile',?)",(dumps(p),))
        # Historical snapshots are immutable; current profile edits don't alter old training facts.
    def _create(self,db,b):
        p=self._profile(db)
        if not p:raise DomainError('先保存你的训练条件。','profile_required',409)
        if b.get('acknowledged') is not True:raise DomainError('请先确认使用本人已有方案并核对训练内容。','acknowledgement_required',422)
        template=text(b,'templateId',80,True)
        if template not in TEMPLATES:raise DomainError('训练模板不存在。','not_found',404)
        key=text(b,'idempotencyKey',128,True)
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,128}',key):raise DomainError('提交编号不正确。','invalid_key',422)
        try:
            digest=hashlib.sha256(json.dumps(b,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        except (ValueError,TypeError):
            raise DomainError('提交内容包含无效数据。','invalid_payload',422)
        prior=db.execute('SELECT hash,data FROM lf_operations WHERE key=?',(key,)).fetchone()
        if prior:
            if prior[0]!=digest:raise DomainError('这个提交编号已经用于其他内容。','idempotency_conflict',409)
            return self._get(db,'lf_sessions',json.loads(prior[1])['sessionId'])
        if len(self._all(db,'lf_sessions'))>=200:raise DomainError('记录较多，请先导出并清理旧记录。','storage_limit',409)
        supplied=b.get('exercises',TEMPLATES[template]['exercises'])
        if not isinstance(supplied,list) or not 1<=len(supplied)<=10:raise DomainError('请选择1—10个训练动作。','invalid_exercises',422)
        slots=[]
        for slot in supplied:
            if not isinstance(slot,dict):raise DomainError('训练动作格式不正确。','invalid_exercises',422)
            ex=choice(slot,'exercise',EXERCISES)
            slots.append({'exercise':ex,'name':EXERCISES[ex]['name'],'sets':integer(slot.get('sets',1),1,10),
                          'reps':integer(slot.get('reps',0),0,100),'weight':number(slot.get('weight',0),0,300),
                          'completedSets':[],'observations':[]})
        at=now();s={'id':uuid.uuid4().hex,'title':text(b,'title',120) or TEMPLATES[template]['title'],'templateId':template,
                  'status':'draft','revision':1,'createdAt':at,'updatedAt':at,'profileSnapshot':copy.deepcopy(p),
                  'exercises':slots,'chats':[],'feedback':None,'summary':None,'elapsedSeconds':0,'startedAt':None,
                  'activeSince':None,'pausedAt':None,'finishedAt':None,'source':'本人确认的可编辑编排示例'}
        self._put(db,'lf_sessions',s)
        db.execute('INSERT INTO lf_operations VALUES(?,?,?)',(key,digest,dumps({'sessionId':s['id']})))
        return s
    def _action(self,s,b,current_profile=None):
        self._revision(s,b)
        action=choice(b,'action',('start','pause','resume','finish','abandon'))
        allowed={'start':{'draft'},'pause':{'active'},'resume':{'paused'},'finish':{'active','paused'},'abandon':{'draft','active','paused','awaiting_feedback'}}
        if s['status'] not in allowed[action]:raise DomainError('当前训练状态无法执行此操作。','invalid_transition',409)
        if action in ('start','resume') and (s['profileSnapshot']['limitations']=='needs_review' or (current_profile or {}).get('limitations')=='needs_review' or (s.get('feedback') or {}).get('discomfort') in ('yes','unsure')):
            raise DomainError('已记录需要专业确认的限制，请先确认训练适用性后重新建立会话。','professional_review_required',409)
        at=now()
        if s['status']=='active':s['elapsedSeconds']=elapsed(s);s['activeSince']=None
        if action=='start':s.update(status='active',startedAt=at,activeSince=at,pausedAt=None)
        elif action=='pause':s.update(status='paused',pausedAt=at)
        elif action=='resume':s.update(status='active',activeSince=at,pausedAt=None)
        elif action=='finish':s.update(status='awaiting_feedback',finishedAt=at)
        else:s.update(status='abandoned',finishedAt=at)
        self._bump(s)
    def _slot(self,s,b):
        return s['exercises'][integer(b.get('slotIndex'),0,len(s['exercises'])-1)]
    def _set(self,s,b):
        self._revision(s,b)
        if s['status'] not in ('active','paused','awaiting_feedback','completed'):raise DomainError('请先开始训练。','training_not_started',409)
        slot=self._slot(s,b);i=integer(b.get('setIndex'),0,slot['sets']-1)
        record={'setIndex':i,'completed':boolean(b.get('completed')),'actualReps':integer(b.get('actualReps'),0,1000),
                'weight':number(b.get('weight'),0,300),'updatedAt':now()}
        slot['completedSets']=[r for r in slot['completedSets'] if r['setIndex']!=i]+[record]
        slot['completedSets'].sort(key=lambda r:r['setIndex']);s['summary']=None;self._bump(s)
    def _observation(self,db,s,b):
        self._revision(s,b)
        if s['status'] not in ('active','paused','awaiting_feedback','completed'):raise DomainError('请先开始训练。','training_not_started',409)
        slot=self._slot(s,b);job=self._get(db,'video_jobs',text(b,'jobId',64,True))
        if job['status']!='done' or not isinstance(job.get('result'),dict):raise DomainError('请等待视频分析完成。','analysis_pending',409)
        r=job['result']
        if job.get('exercise','bicep_curl')!=slot['exercise']:raise DomainError('视频动作与当前训练动作不同。','exercise_mismatch',422)
        if r.get('quality') not in ('usable','insufficient'):raise DomainError('没有可保存的观察结果。','invalid_observation',422)
        original=r.get('count') if r['quality']=='usable' else None
        if original is not None:integer(original,0,1000)
        confirmed=b.get('correctedCount',original)
        if confirmed is not None:integer(confirmed,0,1000)
        reason=text(b,'correctionReason',600)
        if confirmed!=original and not reason:raise DomainError('更改模型次数时，请填写核对原因。','correction_reason_required',422)
        obs={'jobId':job['jobId'],'originalCount':original,'confirmedCount':confirmed,'quality':r['quality'],
             'correctionReason':reason,'exercise':slot['exercise'],'summary':str(r.get('summary',''))[:2000],
             'sourceUrl':r.get('sourceUrl'),'mediaDeleted':False,'side':job.get('side'),'duration':r.get('duration'),
             'validRatio':r.get('validRatio'),'ruleVersion':r.get('ruleVersion'),'modelVersion':r.get('modelVersion'),
             'recordedAt':now()}
        slot['observations']=[o for o in slot['observations'] if o['jobId']!=job['jobId']]+[obs]
        s['summary']=None;self._bump(s)
    def _feedback(self,s,b):
        self._revision(s,b)
        if s['status'] not in ('awaiting_feedback','completed'):raise DomainError('请先结束本次训练，再填写反馈。','finish_required',409)
        effort=b.get('perceivedEffort')
        if effort is not None:integer(effort,1,10)
        f={'completion':choice(b,'completion',('completed','partial','not_done')),'perceivedEffort':effort,
           'discomfort':choice(b,'discomfort',('none','yes','unsure')),'note':text(b,'note',600),'updatedAt':now()}
        f['reviewNeeded']=f['discomfort']!='none'
        s['feedback']=f;s['reviewNeeded']=f['reviewNeeded'];s['summary']=None;s['status']='completed';self._bump(s)
    def _issue(self,db,b):
        s=self._get(db,'lf_sessions',text(b,'sessionId',64,True))
        consent=boolean(b.get('consent'))
        category=choice(b,'category',('answer','count','analysis','upload','record','other'))
        desc=text(b,'description',600,True)
        answer_id=text(b,'answerId',64);job_id=text(b,'jobId',64)
        answer=next((a for a in s['chats'] if a['id']==answer_id),None) if answer_id else None
        if answer_id and not answer:raise DomainError('回答不属于本次训练。','answer_not_found',404)
        job=self._get(db,'video_jobs',job_id) if job_id else None
        at=now();issue={'id':uuid.uuid4().hex,'sessionId':s['id'],'category':category,'description':desc,'consent':consent,
            'status':'open','revision':1,'createdAt':at,'updatedAt':at,'reviewerMode':'local-demo',
            'reviewerLabel':'本体验空间操作者复核','note':'','audit':[{'status':'open','at':at,'note':'问题已提交，尚未复核。'}]}
        if consent:
            material={'sessionTitle':s['title']}
            if answer:material.update(answerId=answer_id,question=answer['message'],answer=answer['text'],sources=answer.get('sources',[]))
            if job:material.update(jobId=job_id,exercise=job.get('exercise'),status=job['status'],error=job.get('error'),
                                   observation={k:v for k,v in (job.get('result') or {}).items() if k in ('quality','count','summary','ruleVersion','modelVersion')})
            issue['material']=material
        self._put(db,'lf_issues',issue);return issue
    def _review(self,issue,b):
        self._revision(issue,b)
        status=choice(b,'status',('open','reviewing','resolved'));note=text(b,'note',600)
        if status=='resolved' and not note:raise DomainError('完成复核时请填写处理说明。','resolution_required',422)
        # A transition records an action taken by the local operator, never a fabricated professional response.
        issue.update(status=status,note=note)
        self._bump(issue);issue['audit'].append({'status':status,'at':now(),'note':note})
    def handle(self,method,path,body=None):
        b={} if body is None else body
        if not isinstance(b,dict):raise DomainError('请求内容须为对象。','bad_json',422)
        if method=='GET' and path=='/api/state':return self.state()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if method=='GET' and path=='/api/export':
                return dict(self._state(db),exportedAt=now(),mediaNote='包含本空间结构化记录，不含视频文件。')
            if method=='POST' and path=='/api/profile':self._profile_save(db,b);return self._state(db)
            if method=='POST' and path=='/api/sessions':return self._session_result(db,self._create(db,b))
            if method=='POST' and path=='/api/issues':
                issue=self._issue(db,b);result=self._state(db);result['issue']=issue;return result
            match=re.fullmatch(r'/api/issues/([0-9a-f]{32})/review',path)
            if method=='POST' and match:
                issue=self._get(db,'lf_issues',match[1]);self._review(issue,b);self._put(db,'lf_issues',issue);return self._state(db)
            match=re.fullmatch(r'/api/sessions/([0-9a-f]{32})(?:/(action|set|observation|feedback))?',path)
            if match:
                s=self._get(db,'lf_sessions',match[1]);action=match[2]
                if method=='DELETE' and action is None:
                    db.execute('DELETE FROM lf_sessions WHERE id=?',(s['id'],))
                    # Delete linked issue material together with the originating conversation.
                    for issue in self._all(db,'lf_issues'):
                        if issue.get('sessionId')==s['id']:db.execute('DELETE FROM lf_issues WHERE id=?',(issue['id'],))
                    return self._state(db)
                if method=='POST' and action:
                    if action=='action':self._action(s,b,self._profile(db))
                    elif action=='set':self._set(s,b)
                    elif action=='observation':self._observation(db,s,b)
                    else:self._feedback(s,b)
                    self._put(db,'lf_sessions',s);return self._session_result(db,s)
            raise DomainError('接口不存在。','not_found',404)
