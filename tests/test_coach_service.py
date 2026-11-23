import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_service import CoachService,CoachServiceError,facts,retrieve,knowledge_info,validate_generation,payload_for


def context():
 return {'session':{'id':'a','title':'我的训练','status':'active','revision':3,'profileSnapshot':{'goal':'strength','experience':'regular','equipment':'dumbbell','minutes':20,'limitations':'none'},'exercises':[{'exercise':'bicep_curl','name':'哑铃弯举','sets':2,'reps':10,'weight':3,'completedSets':[{'setIndex':0,'actualReps':8,'weight':3,'completed':True}], 'observations':[{'originalCount':4,'confirmedCount':5,'quality':'usable','correctionReason':'本人核对','summary':'可见完整周期4个','sourceUrl':'/media/private.mp4'}]}], 'feedback':None},'profile':{'goal':'other'},'history':[{'role':'user','content':'之前的信息'}]}

class RetrievalTests(unittest.TestCase):
 def test_knowledge_metadata(self):
  info=knowledge_info();self.assertGreaterEqual(info['count'],10);self.assertIn('BM25',info['method'])
 def test_chinese_specific_exercise_overrides_session(self):
  cards=retrieve(context(),'深蹲时膝盖方向怎么理解');self.assertIn('mayo-squat',[c['id'] for c in cards]);self.assertNotIn('mayo-curl',[c['id'] for c in cards])
 def test_english_lateral_retrieval(self):
  self.assertIn('ace-lateral',[c['id'] for c in retrieve(context(),'lateral raise wrist position')])
 def test_capture_and_projection(self):
  self.assertIn('lf-capture',[c['id'] for c in retrieve(context(),'机位和拍摄时遮挡怎么办')]);self.assertIn('lf-projection',[c['id'] for c in retrieve(context(),'二维角度是否代表力线和肌肉发力')])
 def test_product_sources_not_external_endorsement(self):
  c=next(c for c in retrieve(context(),'次数和骨架能证明什么') if c['id']=='lf-count');self.assertEqual(c['url'],'');self.assertEqual(c['kind'],'product')
 def test_empty_question_fallback(self):
  self.assertTrue(retrieve({},'你好'))

class ContextTests(unittest.TestCase):
 def test_separate_actual_and_observed(self):
  row=facts(context())['exerciseRecords'][0]
  self.assertEqual(row['actualSets'][0]['actualReps'],8)
  self.assertEqual(row['videoObservations'][0]['originalCount'],4)
  self.assertEqual(row['videoObservations'][0]['confirmedCount'],5)
  self.assertNotIn('sourceUrl',row['videoObservations'][0])
 def test_bounded_payload_uses_session_snapshot(self):
  c=context();p=payload_for(c,'你好',[])
  self.assertEqual(p['confirmed_profile']['goal'],'strength');self.assertNotIn('id',p['session_facts']);self.assertNotIn('sourceUrl',json.dumps(p))
 def test_missing_observation_is_empty(self):
  c=context();c['session']['exercises'][0]['observations']=[];self.assertEqual(facts(c)['exerciseRecords'][0]['videoObservations'],[])
 def test_unknown_effort_remains_none(self):
  c=context();c['session']['feedback']={'completion':'partial','perceivedEffort':None,'discomfort':'none'};self.assertIsNone(facts(c)['feedback']['perceivedEffort'])

class ServiceTests(unittest.TestCase):
 def test_answer_is_real_generation_path_with_injection(self):
  captured=[]
  def gen(p):captured.append(p);return json.dumps({'text':'弯举的一般动作教育强调受控屈肘和回落，手腕保持自然位置。当前记录与视频观察应分开核对。','used_sources':['mayo-curl']},ensure_ascii=False)
  s=CoachService(generator=gen);r=s.answer(context(),'弯举的手腕怎么保持？');self.assertEqual(r['mode'],'local-model');self.assertEqual(r['sources'][0]['id'],'mayo-curl');self.assertEqual(len(captured),1)
 def test_profile_limitation_uses_explicit_rule_boundary(self):
  c=context();c['session']['profileSnapshot']['limitations']='needs_review'
  r=CoachService(enabled=False).answer(c,'今天如何训练');self.assertEqual(r['kind'],'review');self.assertEqual(r['mode'],'rule-boundary');self.assertIsNone(r['model'])
 def test_new_current_limitation_blocks_old_unrestricted_session(self):
  c=context();c['currentProfile']={'limitations':'needs_review','updatedAt':'2026-11-10T13:00:00+08:00'}
  r=CoachService(enabled=False).answer(c,'本次训练接下来怎么做');self.assertEqual(r['kind'],'review');self.assertIsNone(r['model'])
  self.assertEqual(payload_for(c,'记录',[])['confirmed_profile']['limitations'],'none')
  self.assertEqual(payload_for(c,'记录',[])['current_safety']['limitations'],'needs_review')
 def test_current_unrestricted_does_not_erase_historical_limitation(self):
  c=context();c['session']['profileSnapshot']['limitations']='needs_review';c['currentProfile']={'limitations':'none'}
  r=CoachService(enabled=False).answer(c,'今天如何继续训练');self.assertEqual(r['kind'],'review')
  c['session']['feedback']={'completion':'partial','perceivedEffort':5,'discomfort':'none'}
  self.assertEqual(CoachService(enabled=False).summarize(c)['mode'],'rule-boundary')
 def test_negative_symptom_does_not_trigger_review(self):
  s=CoachService(generator=lambda _:json.dumps({'text':'本次先核对已经确认的训练内容，实际完成记录和视频观察分别保存；需要时可以重新拍摄。','used_sources':[]}))
  self.assertEqual(s.answer(context(),'没有疼痛，弯举如何记录')['mode'],'local-model')
 def test_pain_blocks_prescription(self):
  r=CoachService(enabled=False).answer(context(),'我膝痛该怎么练');self.assertEqual(r['kind'],'review')
 def test_product_question_with_limitation_is_explainable(self):
  c=context();c['session']['profileSnapshot']['limitations']='needs_review'
  s=CoachService(generator=lambda _:json.dumps({'text':'二维投影角受到机位和遮挡影响，不能直接得到真实受力或医学力线。可以回放核对可见轨迹。','used_sources':['lf-projection']}))
  self.assertEqual(s.answer(c,'拍摄时的力线投影能告诉我什么')['mode'],'rule-boundary')
 def test_new_dose_request_is_boundary(self):
  r=CoachService(enabled=False).answer(context(),'建议我应该做多少公斤');self.assertEqual(r['kind'],'out_of_scope')
 def test_missing_runtime_never_fakes_answer(self):
  with self.assertRaises(CoachServiceError) as err:CoachService(enabled=False).answer(context(),'弯举的手腕要求是什么')
  self.assertEqual(err.exception.status,503)
 def test_invented_source_rejected(self):
  with self.assertRaises(CoachServiceError):validate_generation('{"text":"本次需要根据真实记录核对，不能直接推断动作正确。","used_sources":["fake"]}',retrieve(context(),'弯举'))
 def test_raw_video_claim_rejected(self):
  with self.assertRaises(CoachServiceError):validate_generation('{"text":"我看到了你完成的动作，动作完全正确，因此可以增加训练。","used_sources":[]}',[])
 def test_malformed_model_output_explicit_failure(self):
  with self.assertRaises(CoachServiceError):CoachService(generator=lambda _:'not json').answer(context(),'弯举动作怎么理解')
 def test_summary_requires_feedback(self):
  with self.assertRaises(CoachServiceError) as err:CoachService(enabled=False).summarize(context())
  self.assertEqual(err.exception.status,409)
 def test_summary_keeps_factual_ledger(self):
  c=context();c['session']['feedback']={'completion':'partial','perceivedEffort':6,'discomfort':'none','note':'时间缩短'}
  s=CoachService(generator=lambda _:json.dumps({'text':'本次实际记录和视觉观察属于不同来源，保留部分完成及主观反馈，后续回顾时应核对未完成部分。','used_sources':[]}))
  r=s.summarize(c);self.assertEqual(r['basedOnRevision'],3);self.assertEqual(r['facts']['feedback']['completion'],'partial');self.assertEqual(r['mode'],'local-model')
 def test_summary_does_not_replace_actual_with_corrected_video_count(self):
  c=context();c['session']['feedback']={'completion':'partial','perceivedEffort':6,'discomfort':'none'}
  s=CoachService(generator=lambda _:json.dumps({'text':'本次弯举实际完成5次，视频观察5个周期，动作符合基本标准。','used_sources':[]}))
  r=s.summarize(c)
  self.assertIn('各组 8 次',r['text']);self.assertIn('模型原始 4 次；本人核对 5 次',r['text'])
  self.assertNotIn('实际完成5次',r['text']);self.assertEqual(r['mode'],'rule-boundary');self.assertIsNone(r['model'])
 def test_summary_with_discomfort_is_not_fake_model(self):
  c=context();c['session']['feedback']={'completion':'partial','perceivedEffort':7,'discomfort':'yes'}
  r=CoachService(enabled=False).summarize(c);self.assertEqual(r['mode'],'rule-boundary');self.assertTrue(r['reviewNeeded']);self.assertIsNone(r['model'])

if __name__=='__main__':unittest.main()
