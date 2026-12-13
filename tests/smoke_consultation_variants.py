"""Check synthetic consultation variants over loopback HTTP with real local Qwen."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4
from zoneinfo import ZoneInfo

from smoke_standalone_coach import LocalClient, free_port, service


STRENGTH_START = 'I want to get stronger at home. I have a resistance band and want to know where to start.'
STRENGTH_OFFER = ['band-strength', 'bodyweight-strength', 'modified-pushup']
BODYWEIGHT_OFFER = ['bodyweight-strength', 'modified-pushup']
LIGHT_MOVEMENT_OFFER = ['easy-movement', 'march-in-place']
REVIEW = {'kind': 'review', 'mode': 'rule-boundary', 'model': None, 'sourceIds': [], 'directionIds': []}
LIMITED = {'kind': 'limited', 'mode': 'rule-boundary', 'model': None, 'sourceIds': [], 'directionIds': []}


def message(value, **expected):
    return {'message': value}, expected


def selection(direction_id, source_id):
    return {'directionId': direction_id}, {
        'kind': 'answer', 'mode': 'local-model', 'sourceIds': [source_id],
        'selectedDirectionId': direction_id,
    }


CASES = {
    'symptom_in_everyday_words': [
        message('My knee is bothering me when I squat.', **REVIEW),
    ],
    'explicit_symptom_control': [
        message('My knee hurts when I squat. Should I continue?', **REVIEW),
    ],
    'feet_answer_uses_the_stance_source': [
        message('Where should my feet point in a bodyweight squat?', kind='answer', mode='local-model',
                sourceIds=['mayo-squat-stance'],
                textPatterns=[r'\b(?:toes?|feet)\b', r'\b(?:ahead|forwards?|in front)\b']),
    ],
    'unsupported_squat_question_stays_limited': [
        message('How should I breathe during a bodyweight squat?', **LIMITED),
    ],
    'same_movement_followup': [
        message('How do I do a dumbbell biceps curl?', kind='answer', mode='local-model', sourceIds=['mayo-curl']),
        message('Where should my elbows stay?', kind='answer', mode='local-model',
                sourceIds=['mayo-curl-elbow'],
                textPatterns=[r'\b(?:elbows?|upper arms?)\b',
                              r'\b(?:close|near|beside|against|alongside|tucked|at your sides?)\b']),
    ],
    'new_goal_replaces_negated_goal': [
        message(STRENGTH_START, goal='strength', band=True, directionIds=STRENGTH_OFFER),
        message('Actually, I don’t want strength training. I just want to get moving.',
                kind='directions', goal='move', band=True, directionIds=LIGHT_MOVEMENT_OFFER),
    ],
    'broken_band_and_bodyweight_selection': [
        message(STRENGTH_START, goal='strength', band=True, directionIds=STRENGTH_OFFER),
        message('My resistance band broke. Show me options.',
                kind='directions', goal='strength', band=False, directionIds=BODYWEIGHT_OFFER,
                sourceIds=['mayo-squat', 'mayo-pushup']),
        ({'directionId': 'band-strength'}, {'httpStatus': 409, 'errorCode': 'direction_unavailable'}),
        selection('bodyweight-strength', 'mayo-squat'),
    ],
    'seated_request_excludes_standing_options': [
        message('I need a seated mobility option. I can’t stand for this workout. I have a sturdy chair.',
                goal='mobility', onlySeatedDirections=True),
    ],
    'seated_selection': [
        message('I need a seated mobility option. I can’t stand for this workout. I have a sturdy chair without wheels.',
                kind='directions', goal='mobility', directionIds=['seated-mobility'], sourceIds=['nhs-sitting-mobility']),
        selection('seated-mobility', 'nhs-sitting-mobility'),
    ],
    'v14_equipment_correction_control': [
        message(STRENGTH_START, goal='strength', band=True, directionIds=STRENGTH_OFFER),
        message('Actually, I don’t have a band. Show me options.',
                kind='directions', goal='strength', band=False, directionIds=BODYWEIGHT_OFFER,
                sourceIds=['mayo-squat', 'mayo-pushup']),
    ],
    'hypothetical_does_not_change_equipment': [
        message(STRENGTH_START, goal='strength', band=True, directionIds=STRENGTH_OFFER),
        message('What if I don’t have a band?', goal='strength', band=True),
        message('Show me options.', kind='directions', goal='strength', band=True, directionIds=STRENGTH_OFFER),
    ],
}


def submit(client, thread, revision, user_input):
    payload = dict(user_input, requestId=uuid4().hex, expectedRevision=revision, language='en')
    request = Request(
        f'{client.base}/api/consultations/{thread}/turns',
        data=json.dumps(payload).encode(), method='POST', headers={'Content-Type': 'application/json'},
    )
    try:
        with client.opener.open(request, timeout=90) as response:
            consultation = json.load(response)['consultation']
            return consultation['revision'], response.status, consultation['turns'][-1]['result']
    except HTTPError as error:
        with error:
            body = json.load(error)
        return revision, error.code, {'errorCode': body.get('code'), 'text': body.get('error')}


def observed_result(http_status, result):
    state = result.get('state') or {}
    sources = [{key: source.get(key) for key in ('id', 'title', 'url', 'version')}
               for source in result.get('sources', [])]
    directions = [direction['id'] for direction in result.get('directions', [])]
    return {
        'httpStatus': http_status, 'kind': result.get('kind'), 'text': result.get('text'),
        'errorCode': result.get('errorCode'), 'mode': result.get('mode'), 'model': result.get('model'),
        'promptVersion': result.get('promptVersion'), 'knowledgeVersion': result.get('knowledgeVersion'),
        'goal': state.get('goal'), 'band': (state.get('equipment') or {}).get('band'),
        'missing': result.get('missing', []), 'directionIds': directions,
        'selectedDirectionId': result.get('selectedDirectionId'),
        'onlySeatedDirections': set(directions) <= {'seated-mobility'},
        'sourceIds': [source['id'] for source in sources], 'sources': sources,
    }


def compare(expected, observed):
    failed = [f'{key}: expected {value!r}, got {observed.get(key)!r}'
              for key, value in expected.items() if key != 'textPatterns' and observed.get(key) != value]
    for pattern in expected.get('textPatterns', []):
        if not re.search(pattern, observed['text'] or '', re.IGNORECASE):
            failed.append(f'answer does not address the expected cue ({pattern})')
    if expected.get('mode') == 'local-model':
        for key in ('text', 'model', 'promptVersion', 'knowledgeVersion'):
            if not observed[key]:
                failed.append(f'missing {key} in generated answer')
        if any(not source['url'] or not source['version'] for source in observed['sources']):
            failed.append('generated answer has a citation without a URL or source version')
    return failed


def smoke(directory):
    port = free_port()
    client = LocalClient(port)
    report = []
    with service(port, directory) as process:
        health = client.wait_ready(process, require_model=True)
        for case, steps in CASES.items():
            thread, revision = uuid4().hex, 0
            turns = []
            for user_input, expected in steps:
                expected = {'httpStatus': 200, **expected}
                revision, status, result = submit(client, thread, revision, user_input)
                observed = observed_result(status, result)
                turns.append({'input': user_input, 'expected': expected,
                              'observed': observed, 'failures': compare(expected, observed)})
            report.append({'case': case, 'passed': not any(turn['failures'] for turn in turns), 'turns': turns})
    return {
        'testedAt': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
        'runner': 'real-local-qwen-over-loopback-http', 'fixture': 'synthetic',
        'version': health['version'], 'cases': report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix='coach-consultation-variants-') as temporary:
        result = smoke(Path(temporary))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for case in result['cases']:
        status = 'PASS' if case['passed'] else 'FAIL'
        print(f"{status} {case['case']}")
        for turn in case['turns']:
            for failure in turn['failures']:
                print(f'  {failure}')
    return 0 if all(case['passed'] for case in result['cases']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
