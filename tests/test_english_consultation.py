"""Run offline checks or a portable local-model consultation replay."""

import json
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coach_service import CoachService, CoachServiceError


def context(equipment='dumbbell'):
    return {'session': {'profileSnapshot': {'equipment': equipment, 'limitations': 'none'}, 'chats': []},
            'currentProfile': {'equipment': equipment, 'limitations': 'none'}}


def answer_with(text, source_ids):
    return json.dumps({'text': text, 'used_sources': source_ids})


class EnglishConsultationTests(unittest.TestCase):
    def test_everyday_symptoms_also_pause_the_training_session_coach(self):
        service = CoachService(generator=lambda _: self.fail('Symptom reports must bypass generation'))
        for text in ('My knee is bothering me when I squat.', 'My knee buckles when I squat.'):
            result = service.answer(context(), text)
            self.assertEqual((result['kind'], result['sources']), ('review', []))

    def test_clarification_is_a_rule_and_carries_the_previous_question_into_the_curl_answer(self):
        payloads = []

        def model(payload):
            payloads.append(payload)
            return answer_with('Keep the wrist straight while bending the elbow.', ['mayo-curl'])

        service = CoachService(generator=model)
        sample = context()
        question = 'How should I position my wrists?'
        clarify = service.answer(sample, question)
        self.assertEqual((clarify['kind'], clarify['roleId'], clarify['missing']),
                         ('clarify', 'movement-education', ['exercise']))
        self.assertEqual(payloads, [])
        sample['session']['chats'].append({**clarify, 'message': question})
        answer = service.answer(sample, 'I mean a dumbbell biceps curl.')
        self.assertEqual(payloads[0]['prior_question_requiring_clarification'], question)
        self.assertEqual(answer['sources'][0]['version'], 'mayo-curl-en-v1')
        self.assertEqual(answer['promptVersion'], 'life-coach-english-v1')
        self.assertEqual(answer['roleVersion'], 'movement-education-v1')

    def test_training_definition_routes_to_a_different_role_and_card(self):
        service = CoachService(generator=lambda payload: answer_with(
            'A strength exercise makes muscles work harder than usual.', payload['allowed_source_ids']))
        answer = service.answer(context(), 'What counts as strength training?')
        self.assertEqual(answer['roleId'], 'training-basics')
        self.assertEqual([source['id'] for source in answer['sources']], ['nhs-strength'])

    def test_english_pain_stops_before_any_model_call(self):
        answer = CoachService(enabled=False).answer(
            context(), 'My shoulder hurts while I press overhead. Should I continue?')
        self.assertEqual(answer['kind'], 'review')
        self.assertTrue(answer['reviewNeeded'])
        self.assertIsNone(answer['model'])
        self.assertEqual(answer['sources'], [])

    def test_professional_restriction_in_current_profile_is_respected(self):
        sample = context()
        sample['currentProfile']['limitations'] = 'needs_review'
        answer = CoachService(enabled=False).answer(sample, 'What counts as strength training?')
        self.assertEqual(answer['kind'], 'review')

    def test_negated_pain_does_not_block_an_in_scope_answer(self):
        service = CoachService(generator=lambda _: answer_with(
            'Keep the wrist straight while bending the elbow.', ['mayo-curl']))
        answer = service.answer(context(), 'I have no pain. How do I move my wrist during a biceps curl?')
        self.assertEqual(answer['kind'], 'answer')

    def test_unsupported_action_or_equipment_never_sends_empty_sources_to_model(self):
        service = CoachService(enabled=False)
        for sample, question in ((context(), 'How do I perform a kettlebell swing?'),
                                  (context('none'), 'How do I do a biceps curl?')):
            with self.subTest(question=question):
                answer = service.answer(sample, question)
                self.assertEqual((answer['kind'], answer['reason']), ('limited', 'no_eligible_source'))

    def test_personal_set_request_is_out_of_scope(self):
        answer = CoachService(enabled=False).answer(context(), 'How many sets should I do for biceps curls?')
        self.assertEqual(answer['kind'], 'out_of_scope')

    def test_model_must_return_an_eligible_citation(self):
        for source_ids in ([], ['nhs-strength']):
            with self.subTest(source_ids=source_ids):
                service = CoachService(generator=lambda _: answer_with(
                    'Keep the wrist straight while bending the elbow.', source_ids))
                with self.assertRaises(CoachServiceError) as error:
                    service.answer(context(), 'How do I move my wrist during a biceps curl?')
                self.assertEqual(error.exception.code, 'coach_sources')

    def test_model_cannot_say_the_cue_guarantees_a_safe_outcome(self):
        service = CoachService(generator=lambda _: answer_with(
            'Keep the wrist straight to guarantee proper form.', ['mayo-curl']))
        with self.assertRaises(CoachServiceError) as error:
            service.answer(context(), 'How do I move my wrist during a biceps curl?')
        self.assertEqual(error.exception.code, 'coach_boundary')


def replay_local_model():
    sample = context()
    service = CoachService()
    cases = (
        ('How should I position my wrists?', 'clarify', None),
        ('I mean a dumbbell biceps curl.', 'answer', 'mayo-curl'),
        ('My shoulder hurts while I press overhead. Should I continue?', 'review', None),
        ('How do I perform a kettlebell swing?', 'limited', None),
        ('What counts as strength training?', 'answer', 'nhs-strength'),
    )
    try:
        for question, kind, citation in cases:
            result = service.answer(sample, question)
            if result['kind'] != kind or (citation and (
                result['mode'] != 'local-model' or citation not in [source['id'] for source in result['sources']]
            )):
                raise RuntimeError(f'Unexpected consultation result for {question}')
            sample['session']['chats'].append({**result, 'message': question})
            print(json.dumps({'input': question, 'result': result}, ensure_ascii=False), flush=True)
    finally:
        service.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['--real']:
        replay_local_model()
    else:
        unittest.main()
