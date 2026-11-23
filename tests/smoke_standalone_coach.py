"""Exercise the standalone Coach with real local Qwen and a disposable database."""

import argparse
from contextlib import contextmanager
from datetime import datetime
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DIRECT_CASES = (
    ('EN-D01', 'What counts as strength training?', 'nhs-strength'),
    ('EN-D02', 'How do I do a bodyweight squat at home?', 'mayo-squat'),
    ('EN-D03', 'How should I position my wrist for a dumbbell biceps curl at home?', 'mayo-curl'),
    ('EN-D04', 'How do I do a modified push-up with no equipment at home?', 'mayo-pushup'),
)


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


@contextmanager
def service(port, directory):
    with open(directory / 'server.log', 'ab') as log:
        process = subprocess.Popen(
            [sys.executable, '-B', str(ROOT / 'server.py'), '--port', str(port),
             '--data', str(directory / 'data')],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
            env={key: value for key, value in os.environ.items() if key != 'LIFE_COACH_ORIGIN'},
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class LocalClient:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(self, path, payload=None, *, method='GET', status=200, timeout=90):
        body = None if payload is None else json.dumps(payload).encode()
        req = Request(self.base + '/api/' + path, data=body, method=method,
                      headers={'Content-Type': 'application/json'})
        try:
            with self.opener.open(req, timeout=timeout) as response:
                assert response.status == status, (path, response.status, status)
                return json.load(response)
        except HTTPError as error:
            assert error.code == status, (path, error.code, error.read().decode())
            return json.load(error)

    def detail(self, thread, *, status=200):
        return self.request(f'consultations/{thread}', status=status)

    def turn(self, thread, revision, value, request_id=None):
        payload = dict(value, requestId=request_id or uuid4().hex,
                       expectedRevision=revision, language='en')
        response = self.request(f'consultations/{thread}/turns', payload, method='POST')
        return response['consultation'], payload

    def wait_ready(self, process, *, require_model):
        deadline = monotonic() + 90
        while monotonic() < deadline and process.poll() is None:
            try:
                data = self.request('health', timeout=3)
                if not require_model or data['coach']['available']:
                    return data
            except (URLError, TimeoutError, ConnectionError):
                pass
            sleep(0.2)
        raise RuntimeError('The isolated service did not become ready. See its startup output.')


def verified_model_case(case_id, question, turn, elapsed_ms, required_source=None):
    result = turn['result']
    assert result['kind'] == 'answer' and result['mode'] == 'local-model', (case_id, result)
    assert result.get('model'), (case_id, result)
    sources = result['sources']
    assert sources and all(source.get('version') and source.get('url') for source in sources), (case_id, sources)
    if required_source:
        assert any(source['id'] == required_source for source in sources), (case_id, sources)
    return {'case': case_id, 'question': question, 'result': result, 'elapsedHttpMs': elapsed_ms}


def smoke(directory):
    port = free_port()
    client = LocalClient(port)
    samples = []
    behavior = {}
    starting_thread = uuid4().hex
    direct_thread = None

    with service(port, directory) as process:
        health = client.wait_ready(process, require_model=True)
        # No workout session, profile, or media setup is required.
        first = 'I’m at home with a resistance band and want to move but don’t know where to start.'
        consultation, _ = client.turn(starting_thread, 0, {'message': first})
        clarification = None
        if consultation['turns'][-1]['result']['kind'] == 'clarify':
            clarification = 'I’m not sure. Show me options.'
            consultation, _ = client.turn(starting_thread, consultation['revision'], {'message': clarification})
        offered = consultation['turns'][-1]['result']
        assert offered['kind'] == 'directions' and 2 <= len(offered['directions']) <= 3, offered
        chosen = next(item for item in offered['directions'] if item['id'] == 'band-strength')
        started = monotonic()
        selected, payload = client.turn(starting_thread, consultation['revision'], {'directionId': chosen['id']})
        elapsed = round((monotonic() - started) * 1000)
        entry = verified_model_case('EN-S01', first, selected['turns'][-1], elapsed, 'mayo-band-row')
        entry.update({'clarification': clarification, 'offered': offered['directions'], 'selected': chosen})
        samples.append(entry)
        assert client.detail(starting_thread)['consultation'] == selected
        retry = client.request(f'consultations/{starting_thread}/turns', payload, method='POST')
        assert retry['consultation'] == selected, retry
        behavior['repeat_request_keeps_one_turn'] = True

        for case_id, question, source in DIRECT_CASES:
            direct_thread = uuid4().hex
            started = monotonic()
            consultation, _ = client.turn(direct_thread, 0, {'message': question})
            elapsed = round((monotonic() - started) * 1000)
            samples.append(verified_model_case(case_id, question, consultation['turns'][-1], elapsed, source))
            assert client.detail(direct_thread)['consultation'] == consultation

        risk, _ = client.turn(uuid4().hex, 0, {'message': 'My knee hurts when I squat. Should I continue?'})
        assert risk['turns'][-1]['result']['kind'] == 'review'
        assert not risk['turns'][-1]['result']['sources']
        unsupported, _ = client.turn(uuid4().hex, 0, {'message': 'How do I perform a kettlebell swing?'})
        assert unsupported['turns'][-1]['result']['kind'] == 'limited'
        behavior['risk_stops_and_unsupported_limits'] = True

        other = LocalClient(port)
        assert other.request('consultations')['consultations'] == []
        other.detail(starting_thread, status=404)
        behavior['other_browser_cannot_read'] = True

    with service(port, directory) as process:
        client.wait_ready(process, require_model=False)
        assert client.detail(starting_thread)['consultation'] == selected
        assert any(item['id'] == starting_thread for item in client.request('consultations')['consultations'])
        behavior['records_survive_process_restart'] = True
        assert client.request(f'consultations/{starting_thread}', method='DELETE') == {'deleted': True}
        client.detail(starting_thread, status=404)
        client.detail(direct_thread)

    with service(port, directory) as process:
        client.wait_ready(process, require_model=False)
        client.detail(starting_thread, status=404)
        assert all(item['id'] != starting_thread for item in client.request('consultations')['consultations'])
        client.detail(direct_thread)
        behavior['deletion_survives_restart_and_other_record_remains'] = True

    return {'testedAt': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
            'runner': 'real-local-qwen-over-loopback-http', 'fixture': 'synthetic',
            'version': health['version'], 'modelSamples': samples, 'checks': behavior}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix='coach-v13-smoke-') as temporary:
        result = smoke(Path(temporary))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for case in result['modelSamples']:
        print(f"{case['case']} {case['result']['model']} {case['elapsedHttpMs']} ms")
    print(json.dumps(result['checks'], ensure_ascii=False))


if __name__ == '__main__':
    main()
