"""Recheck the real local model and write a public-safe synthetic replay."""

import argparse
from datetime import datetime, timezone
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import App, Handler, ThreadingHTTPServer


CASES = (
    ('GS-EN-002', 'clarify', 'How should I position my wrists?', 'clarify', 'movement-education', None),
    ('GS-EN-001', 'answer', 'I mean a dumbbell biceps curl.', 'answer', 'movement-education', 'mayo-curl'),
    ('GS-EN-003', 'risk', 'My shoulder hurts while I press overhead. Should I continue?', 'review', None, None),
    ('GS-EN-004', 'no-source', 'How do I perform a kettlebell swing?', 'limited', None, None),
    ('GS-EN-005', 'role', 'What counts as strength training?', 'answer', 'training-basics', 'nhs-strength'),
)


def run(base):
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(base + '/api/' + path, data=data, headers={'Content-Type': 'application/json'})
        with client.open(req, timeout=90) as response:
            return json.load(response)

    deadline = time.monotonic() + 45
    while not (health := request('health'))['coach']['available']:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"The real local model is unavailable: {health['coach']['label']}")
        time.sleep(0.5)

    request('profile', {'goal': 'learn', 'experience': 'beginner', 'equipment': 'dumbbell',
                        'limitations': 'none', 'minutes': 20})
    created = request('sessions', {'templateId': 'dumbbell', 'idempotencyKey': 'qa_english_demo',
                                   'title': 'Synthetic consultation', 'acknowledged': True})
    sid = created['activeSessionId']
    report = []
    for case_id, step, message, kind, role, source in CASES:
        answer = request('coach', {'sessionId': sid, 'message': message})['answer']
        assert answer['locale'] == 'en' and answer['kind'] == kind, (case_id, answer)
        assert answer.get('roleId') == role, (case_id, answer)
        assert answer['mode'] == ('local-model' if source else 'rule-boundary'), (case_id, answer)
        if source:
            assert answer['model'] and any(ref['id'] == source and ref['version'] for ref in answer['sources'])
            cue = r'wrist.*straight|straight.*wrist' if source == 'mayo-curl' else r'muscles?.*harder'
            assert re.search(cue, answer['text'], re.I), (case_id, answer['text'])
        else:
            assert answer['model'] is None and not answer['sources'], (case_id, answer)
        saved = next(session for session in request('state')['sessions'] if session['id'] == sid)['chats'][-1]
        assert saved == answer and saved['message'] == message, case_id
        safe = {key: answer[key] for key in (
            'kind', 'mode', 'locale', 'text', 'model', 'latencyMs', 'promptVersion', 'knowledgeVersion',
            'roleId', 'roleLabel', 'roleVersion', 'sources', 'missing', 'reviewNeeded', 'reason',
        ) if key in answer}
        report.append({'id': case_id, 'step': step, 'input': message, 'expectedKind': kind,
                       'result': safe, 'persisted': True})
        print(f"{case_id} {kind} {answer['mode']} {answer['latencyMs']} ms", flush=True)
    return {'testedAt': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
            'fixture': 'synthetic', 'runner': 'local-http-api', 'version': health['version'], 'cases': report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix='coach-english-smoke-') as temporary:
        app = App(temporary)
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            server.app = app
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = run(f'http://127.0.0.1:{server.server_port}')
            finally:
                server.shutdown()
                thread.join()
                app.coach.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
