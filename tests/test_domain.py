import copy
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from domain import Store,DomainError

PROFILE={'goal':'habit','experience':'beginner','equipment':'dumbbell','minutes':20,'limitations':'none','note':''}

class DomainTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'coach.sqlite3';self.store=Store(self.path)
        self.store.handle('POST','/api/profile',PROFILE)
    def tearDown(self):self.temp.cleanup()
    def create(self,**patches):
        body={'templateId':'dumbbell','idempotencyKey':'test-key-00001','acknowledged':True,**patches}
        r=self.store.handle('POST','/api/sessions',body)
        return r['session']
    def mutate(self,s,route,**b):
        return self.store.handle('POST',f"/api/sessions/{s['id']}/{route}",{'expectedRevision':s['revision'],**b})['session']
    def start(self,s):return self.mutate(s,'action',action='start')
    def finish(self,s):return self.mutate(s,'action',action='finish')
    def feedback(self,s,**b):
        return self.mutate(s,'feedback',completion='partial',perceivedEffort=5,discomfort='none',note='本次记录',**b)
    def job(self,exercise='bicep_curl',quality='usable',count=4,status='done'):
        ident='a'*32
        job={'jobId':ident,'status':status,'exercise':exercise,'side':'left','result':{'quality':quality,'count':count,'summary':'观察到动作周期','sourceUrl':f'/media/{ident}.mp4','frames':[{'t':0}],'events':[{}],'duration':10,'validRatio':1,'ruleVersion':'qa'}}
        with sqlite3.connect(self.path) as db:db.execute('INSERT OR REPLACE INTO video_jobs VALUES(?,?)',(ident,json.dumps(job)))
        media=self.path.with_suffix('.assets')/'media';media.mkdir(parents=True,exist_ok=True);(media/f'{ident}.mp4').write_bytes(b'private-test-placeholder')
        return job
    def test_fresh_and_profile(self):
        s=self.store.state();self.assertEqual(s['sessions'],[]);self.assertEqual(len(s['exercises']),5)
        self.assertTrue(all(x['kind']=='editable-example' for x in s['templates']))
        self.assertEqual(s['profile']['equipment'],'dumbbell')
    def test_profile_missing_blocks_create(self):
        other=Store(Path(self.temp.name)/'other.sqlite')
        with self.assertRaises(DomainError) as e:other.handle('POST','/api/sessions',{'templateId':'dumbbell','idempotencyKey':'test-1234','acknowledged':True})
        self.assertEqual(e.exception.code,'profile_required')
    def test_acknowledgement_is_explicit(self):
        for flag in (False,1,'yes',None):
            with self.subTest(flag=flag),self.assertRaises(DomainError):self.create(acknowledged=flag)
    def test_session_creation_idempotent_and_payload_conflict(self):
        a=self.create();b=self.create();self.assertEqual(a['id'],b['id']);self.assertEqual(len(self.store.state()['sessions']),1)
        with self.assertRaises(DomainError) as e:self.create(title='不同内容')
        self.assertEqual(e.exception.status,409)
    def test_creation_keeps_existing_draft(self):
        a=self.create();b=self.create(idempotencyKey='new-key-00002')
        s=self.store.state();self.assertEqual(len(s['sessions']),2);self.assertNotEqual(a['id'],b['id'])
    def test_profile_snapshot_immutable(self):
        a=self.create();self.store.handle('POST','/api/profile',{**PROFILE,'goal':'strength'})
        self.assertEqual(self.store.context(a['id'])['profile']['goal'],'habit')
        self.assertEqual(self.store.state()['profile']['goal'],'strength')
    def test_actions_state_machine(self):
        a=self.create()
        with self.assertRaises(DomainError):self.mutate(a,'action',action='pause')
        a=self.start(a);self.assertEqual(a['status'],'active');self.assertTrue(a['startedAt'])
        a=self.mutate(a,'action',action='pause');self.assertEqual(a['status'],'paused');self.assertIsNone(a['activeSince'])
        a=self.mutate(a,'action',action='resume');a=self.finish(a);self.assertEqual(a['status'],'awaiting_feedback')
        a=self.feedback(a);self.assertEqual(a['status'],'completed')
        with self.assertRaises(DomainError):self.mutate(a,'action',action='start')
    def test_abandon_not_counted_completed(self):
        a=self.create();a=self.mutate(a,'action',action='abandon');self.assertEqual(a['status'],'abandoned');self.assertIsNone(a['feedback'])
    def test_professional_limit_blocks_start(self):
        self.store.handle('POST','/api/profile',{**PROFILE,'limitations':'needs_review'});a=self.create()
        with self.assertRaises(DomainError) as e:self.start(a)
        self.assertEqual(e.exception.code,'professional_review_required');self.assertEqual(self.store.state()['sessions'][0]['status'],'draft')
    def test_new_profile_limitation_blocks_existing_draft_and_resume(self):
        a=self.create();self.store.handle('POST','/api/profile',{**PROFILE,'limitations':'needs_review'})
        with self.assertRaises(DomainError) as e:self.start(a)
        self.assertEqual(e.exception.code,'professional_review_required')
        self.store.handle('POST','/api/profile',PROFILE);a=self.start(a);a=self.mutate(a,'action',action='pause')
        self.store.handle('POST','/api/profile',{**PROFILE,'limitations':'needs_review'})
        with self.assertRaises(DomainError):self.mutate(a,'action',action='resume')
        self.assertEqual(self.store.state()['sessions'][0]['status'],'paused')
    def test_saved_discomfort_feedback_cannot_be_resumed(self):
        a=self.start(self.create());a=self.feedback(self.finish(a));a=self.mutate(a,'feedback',completion='partial',perceivedEffort=5,discomfort='yes',note='需复核')
        with self.assertRaises(DomainError):self.mutate(a,'action',action='resume')
        # Defensive guard also covers an older/inconsistent paused record with saved discomfort.
        with sqlite3.connect(self.path) as db:
            raw=json.loads(db.execute('select data from lf_sessions where id=?',(a['id'],)).fetchone()[0]);raw['status']='paused'
            db.execute('update lf_sessions set data=? where id=?',(json.dumps(raw),a['id']))
        with self.assertRaises(DomainError) as e:self.mutate(a,'action',action='resume')
        self.assertEqual(e.exception.code,'professional_review_required')
    def test_revision_conflict_no_overwrite(self):
        a=self.create();b=self.start(a)
        with self.assertRaises(DomainError) as e:self.start(a)
        self.assertEqual(e.exception.code,'stale_revision');self.assertEqual(self.store.state()['sessions'][0]['revision'],b['revision'])
    def test_set_record_is_explicit_and_update_not_duplicate(self):
        a=self.start(self.create());self.assertEqual(a['exercises'][0]['completedSets'],[])
        a=self.mutate(a,'set',slotIndex=0,setIndex=0,completed=True,actualReps=8,weight=5)
        a=self.mutate(a,'set',slotIndex=0,setIndex=0,completed=False,actualReps=4,weight=4)
        rows=a['exercises'][0]['completedSets'];self.assertEqual(len(rows),1);self.assertEqual(rows[0]['actualReps'],4);self.assertFalse(rows[0]['completed'])
    def test_invalid_set_weight_and_indexes(self):
        a=self.start(self.create())
        for patch in ({'weight':float('nan')},{'weight':True},{'weight':-1},{'weight':'5'},{'slotIndex':-1},{'setIndex':1},{'actualReps':False}):
            b={'slotIndex':0,'setIndex':0,'completed':True,'actualReps':8,'weight':5,**patch}
            with self.subTest(patch=patch),self.assertRaises(DomainError):self.mutate(a,'set',**b)
        self.assertEqual(self.store.state()['sessions'][0]['exercises'][0]['completedSets'],[])
    def test_observation_preserves_model_and_manual_counts(self):
        a=self.start(self.create());j=self.job()
        a=self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0,correctedCount=5,correctionReason='回放核对')
        o=a['exercises'][0]['observations'][0];self.assertEqual(o['originalCount'],4);self.assertEqual(o['confirmedCount'],5);self.assertFalse(o['mediaDeleted'])
        self.assertEqual(a['exercises'][0]['completedSets'],[],'Video must not silently mark actual training complete')
    def test_correction_requires_reason(self):
        a=self.start(self.create());j=self.job()
        with self.assertRaises(DomainError) as e:self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0,correctedCount=7)
        self.assertEqual(e.exception.code,'correction_reason_required')
    def test_observation_rejects_unknown_wrong_exercise_pending(self):
        a=self.start(self.create())
        with self.assertRaises(DomainError):self.mutate(a,'observation',jobId='b'*32,slotIndex=0)
        j=self.job(exercise='squat')
        with self.assertRaises(DomainError):self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0)
        j=self.job(status='running')
        with self.assertRaises(DomainError):self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0)
    def test_insufficient_observation_has_null_original(self):
        a=self.start(self.create());j=self.job(quality='insufficient',count=99)
        a=self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0,correctedCount=None)
        self.assertIsNone(a['exercises'][0]['observations'][0]['originalCount'])
        self.assertIsNone(a['exercises'][0]['observations'][0]['confirmedCount'])
    def test_deleted_media_keeps_structured_observation(self):
        a=self.start(self.create());j=self.job();a=self.mutate(a,'observation',jobId=j['jobId'],slotIndex=0,correctedCount=4)
        with sqlite3.connect(self.path) as db:db.execute('DELETE FROM video_jobs')
        o=self.store.state()['sessions'][0]['exercises'][0]['observations'][0]
        self.assertEqual(o['originalCount'],4);self.assertIsNone(o['sourceUrl']);self.assertTrue(o['mediaDeleted'])
    def test_feedback_requires_finish_and_allows_unknown_effort(self):
        a=self.start(self.create())
        with self.assertRaises(DomainError):self.feedback(a)
        a=self.finish(a);a=self.mutate(a,'feedback',completion='partial',perceivedEffort=None,discomfort='unsure',note='待确认')
        self.assertIsNone(a['feedback']['perceivedEffort']);self.assertTrue(a['feedback']['reviewNeeded'])
    def test_summary_cites_factual_counts_and_is_invalidated(self):
        a=self.start(self.create());a=self.mutate(a,'set',slotIndex=0,setIndex=0,completed=True,actualReps=5,weight=3);a=self.feedback(self.finish(a))
        r=self.store.save_summary(a['id'],{'text':'基于实际记录的总结','mode':'local-model','sources':[]},a['revision']);s=r['session']
        self.assertEqual(s['summary']['facts']['completedSets'],1);self.assertEqual(s['summary']['facts']['totalPlannedSets'],3)
        s=self.mutate(s,'feedback',completion='partial',perceivedEffort=6,discomfort='none',note='修改反馈');self.assertIsNone(s['summary'])
    def test_summary_after_context_change_rejected(self):
        a=self.feedback(self.finish(self.start(self.create())));old=a
        a=self.mutate(a,'set',slotIndex=0,setIndex=0,completed=True,actualReps=1,weight=0)
        with self.assertRaises(DomainError) as e:self.store.save_summary(a['id'],{'text':'旧总结','mode':'local-model'},old['revision'])
        self.assertEqual(e.exception.status,409)
    def test_summary_requires_real_feedback(self):
        a=self.start(self.create())
        with self.assertRaises(DomainError):self.store.save_summary(a['id'],{'text':'不能凭空总结','mode':'local-model'},a['revision'])
    def test_answer_scoped_revision_and_history(self):
        a=self.start(self.create());r=self.store.append_answer(a['id'],'视频说明什么',{'kind':'answer','mode':'local-model','text':'只解释提供的观察','sources':[]},a['revision'])
        self.assertTrue(r['answer']['id']);self.assertEqual(len(self.store.context(a['id'])['history']),2)
        with self.assertRaises(DomainError):self.store.append_answer(a['id'],'过期回答',{'kind':'answer','mode':'local-model','text':'旧数据','sources':[]},a['revision'])
        other=self.create(idempotencyKey='other-0002');self.assertEqual(self.store.context(other['id'])['history'],[])
    def test_no_consent_issue_contains_no_answer_or_video_material(self):
        a=self.create();r=self.store.append_answer(a['id'],'问题',{'kind':'answer','mode':'local-model','text':'私人回答','sources':[]});j=self.job()
        result=self.store.handle('POST','/api/issues',{'sessionId':a['id'],'answerId':r['answer']['id'],'jobId':j['jobId'],'category':'count','description':'次数问题','consent':False})
        issue=result['issue'];self.assertNotIn('material',issue);self.assertNotIn('answerId',issue);self.assertNotIn('jobId',issue)
    def test_consent_material_and_review_audit(self):
        a=self.create();r=self.store.append_answer(a['id'],'问题',{'kind':'answer','mode':'local-model','text':'私人回答','sources':[]})
        issue=self.store.handle('POST','/api/issues',{'sessionId':a['id'],'answerId':r['answer']['id'],'category':'answer','description':'回答需核对','consent':True})['issue']
        self.assertEqual(issue['material']['answer'],'私人回答');self.assertEqual(issue['status'],'open')
        with self.assertRaises(DomainError):self.store.handle('POST',f"/api/issues/{issue['id']}/review",{'expectedRevision':1,'status':'resolved','note':''})
        r=self.store.handle('POST',f"/api/issues/{issue['id']}/review",{'expectedRevision':1,'status':'reviewing','note':'本地操作者核对来源'})
        issue=r['issues'][0];self.assertEqual(len(issue['audit']),2)
        r=self.store.handle('POST',f"/api/issues/{issue['id']}/review",{'expectedRevision':2,'status':'resolved','note':'已确认需要补充说明'})
        self.assertEqual(r['issues'][0]['status'],'resolved');self.assertEqual(r['issues'][0]['reviewerMode'],'local-demo')
    def test_issue_cannot_link_another_session_answer(self):
        a=self.create();r=self.store.append_answer(a['id'],'问题',{'kind':'answer','mode':'local-model','text':'回答','sources':[]});b=self.create(idempotencyKey='other-0002')
        with self.assertRaises(DomainError):self.store.handle('POST','/api/issues',{'sessionId':b['id'],'answerId':r['answer']['id'],'category':'answer','description':'不能串会话','consent':True})
    def test_space_isolation_and_export_has_no_video_bytes(self):
        a=self.create();self.job();other=Store(Path(self.temp.name)/'other.sqlite3');self.assertEqual(other.state()['sessions'],[])
        with self.assertRaises(DomainError):other.context(a['id'])
        exported=self.store.handle('GET','/api/export',{});self.assertEqual(len(exported['sessions']),1);self.assertNotIn('frames',exported['videoJobs'][0]['result'])
    def test_delete_session_removes_linked_issues_not_other_sessions(self):
        a=self.create();b=self.create(idempotencyKey='other-0002');self.store.handle('POST','/api/issues',{'sessionId':a['id'],'category':'record','description':'问题','consent':False})
        r=self.store.handle('DELETE',f"/api/sessions/{a['id']}",{});self.assertEqual([x['id'] for x in r['sessions']],[b['id']]);self.assertEqual(r['issues'],[])
    def test_bad_input_does_not_mutate(self):
        for field,value in (('minutes',True),('minutes',-1),('equipment','other'),('note',{'x':1})):
            with self.subTest(field=field),self.assertRaises(DomainError):self.store.handle('POST','/api/profile',{**PROFILE,field:value})
        self.assertEqual(self.store.state()['profile']['minutes'],20)

if __name__=='__main__':unittest.main()
