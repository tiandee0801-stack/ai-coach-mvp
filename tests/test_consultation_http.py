import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.cookiejar import CookieJar
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from coach_service import CoachServiceError


CONSULTATIONS = "/api/consultations"
THREAD_ID = "a" * 32
THREAD = f"{CONSULTATIONS}/{THREAD_ID}"
TURNS = f"{THREAD}/turns"


def client():
    return build_opener(HTTPCookieProcessor(CookieJar()))


def request(opener, base, path, body=None, *, method=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", **(headers or {})}
    call = Request(base + path, data, headers, method=method)
    try:
        with opener.open(call, timeout=8) as response:
            return response.status, json.load(response), response.headers
    except HTTPError as error:
        with error:
            return error.code, json.load(error), error.headers


def turn(request_id="1" * 32, revision=0, **input_fields):
    return {"requestId": request_id, "expectedRevision": revision, "language": "en", **input_fields}


@contextmanager
def serving(path, *, origin="", lan_address=None):
    app = server.App(path, origin=origin, rules_only=True, lan_address=lan_address)
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:
        http.app = app
        thread = threading.Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}", http.server_port
        finally:
            http.shutdown()
            thread.join()
            for _, vision in app.spaces.values():
                vision.pool.shutdown(wait=True)


class ConsultationHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_new_standalone_history_and_restart(self):
        browser = client()
        reply = {"kind": "answer", "text": "Stored English answer.", "sources": [
            {"id": "nhs-strength", "title": "External source", "version": "known-v1"}]}
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=reply) as policy:
            status, listing, _ = request(browser, url, CONSULTATIONS)
            self.assertEqual((status, listing), (200, {"consultations": []}))
            status, response, headers = request(browser, url, TURNS, turn(message="How do I start?"))
            self.assertEqual(status, 200)
            self.assertIn("Max-Age=34560000", headers["Set-Cookie"])
            self.assertIn("HttpOnly", headers["Set-Cookie"])
            self.assertNotIn("Secure", headers["Set-Cookie"])
            saved = response["consultation"]
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["turns"][0]["result"], reply)
            policy.assert_called_once_with(None, [], {"message": "How do I start?"}, "en")
            _, state, _ = request(browser, url, "/api/state")
            self.assertIsNone(state["profile"])
            self.assertEqual(state["sessions"], [])
        with serving(self.tmp.name) as (url, _):
            self.assertEqual(request(browser, url, THREAD)[:2], (200, {"consultation": saved}))
            self.assertEqual(request(browser, url, CONSULTATIONS)[1]["consultations"][0]["id"], THREAD_ID)

    def test_choice_and_replayed_turns_stop_duplicate_inference(self):
        browser = client()
        question = turn(message="I'm just getting started.")
        directions = {"kind": "directions", "text": "Choose a direction.", "directions": [
            {"id": "training-basics", "label": "Training basics", "description": "Learn a general concept."}]}
        response = {"kind": "answer", "text": "One grounded starting point.", "sources": []}
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", side_effect=[directions, response]) as policy:
            status, first, _ = request(browser, url, TURNS, question)
            self.assertEqual(status, 200)
            second_input = turn("2" * 32, 1, directionId="training-basics")
            status, second, _ = request(browser, url, TURNS, second_input)
            self.assertEqual(status, 200)
            self.assertEqual(second["consultation"]["revision"], 2)
            policy.assert_called_with(None, first["consultation"]["turns"], {"directionId": "training-basics"}, "en")
            self.assertEqual(request(browser, url, TURNS, question)[:2], (200, second))
            self.assertEqual(request(browser, url, TURNS, second_input)[:2], (200, second))
            self.assertEqual(policy.call_count, 2)
            conflict = request(browser, url, TURNS, turn(message="Different question"))
            self.assertEqual((conflict[0], conflict[1]["code"]), (409, "idempotency_conflict"))
            stale = request(browser, url, TURNS, turn("3" * 32, 1, message="Following up"))
            self.assertEqual((stale[0], stale[1]["code"]), (409, "stale_revision"))

    def test_isolation_and_deleted_thread_survive_restart(self):
        owner = client()
        other = client()
        question = turn(message="My private example.")
        reply = {"kind": "limited", "text": "No applicable source.", "sources": []}
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=reply):
            self.assertEqual(request(owner, url, TURNS, question)[0], 200)
            self.assertEqual(request(other, url, CONSULTATIONS)[1], {"consultations": []})
            self.assertEqual(request(other, url, THREAD)[0], 404)
            self.assertEqual(request(other, url, THREAD, method="DELETE")[0], 404)
            self.assertEqual(request(owner, url, THREAD, method="DELETE")[:2], (200, {"deleted": True}))
            for database in Path(self.tmp.name).glob("*/coach.sqlite3"):
                self.assertNotIn(b"My private example.", database.read_bytes())
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone") as policy:
            self.assertEqual(request(owner, url, THREAD)[0], 404)
            self.assertEqual(request(owner, url, CONSULTATIONS)[1], {"consultations": []})
            self.assertEqual(request(owner, url, TURNS, question)[0], 404)
            self.assertEqual(request(owner, url, THREAD, method="DELETE")[:2], (200, {"deleted": True}))
            policy.assert_not_called()

    def test_cancelled_first_turn_cannot_recreate_thread(self):
        browser = client()
        began = threading.Event()
        release = threading.Event()

        def slow_reply(*_):
            began.set()
            if not release.wait(5):
                raise AssertionError("test did not release the pending turn")
            return {"kind": "limited", "text": "Late response."}

        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", side_effect=slow_reply) as policy:
            request(browser, url, CONSULTATIONS)
            question = turn(message="Pending private turn.")
            with ThreadPoolExecutor(max_workers=1) as thread:
                inflight = thread.submit(request, browser, url, TURNS, question)
                try:
                    self.assertTrue(began.wait(2))
                    pending = request(browser, url, TURNS, question)
                    self.assertEqual((pending[0], pending[1]["code"]), (409, "request_pending"))
                    self.assertEqual(request(browser, url, THREAD, method="DELETE")[:2], (200, {"deleted": True}))
                finally:
                    release.set()
                self.assertEqual(inflight.result(timeout=5)[0], 404)
            self.assertEqual(request(browser, url, CONSULTATIONS)[1], {"consultations": []})
            self.assertEqual(policy.call_count, 1)

    def test_failed_model_allows_same_request_retry_without_false_save(self):
        browser = client()
        question = turn(message="Explain strength training.")
        reply = {"kind": "answer", "text": "Now the model replied.", "sources": []}
        offline = CoachServiceError("Local Coach is unavailable.", "coach_unavailable", 503)
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", side_effect=[offline, reply]) as policy:
            invalid = request(browser, url, TURNS, turn(message="One", directionId="another"))
            self.assertEqual((invalid[0], invalid[1]["code"]), (422, "invalid_turn_input"))
            failed = request(browser, url, TURNS, question)
            self.assertEqual((failed[0], failed[1]["code"]), (503, "coach_unavailable"))
            self.assertEqual(request(browser, url, THREAD)[0], 404)
            self.assertEqual(request(browser, url, TURNS, question)[0], 200)
            self.assertEqual(policy.call_count, 2)

    def test_invalid_model_result_is_rejected_before_writing(self):
        browser = client()
        invalid_result = {"kind": ["answer"], "text": "Invalid result."}
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=invalid_result):
            status, error, _ = request(browser, url, TURNS, turn(message="Ask anything."))
            self.assertEqual((status, error["code"]), (502, "invalid_model_result"))
            self.assertEqual(request(browser, url, CONSULTATIONS)[1], {"consultations": []})

    def test_lan_address_limits_origin_and_legacy_https_cookie_is_secure(self):
        self.assertEqual(server.private_lan_address("192.168.1.10"), "192.168.1.10")
        for address in ("0.0.0.0", "127.0.0.1", "100.64.0.1", "8.8.8.8", "::1"):
            with self.subTest(address=address), self.assertRaises(argparse.ArgumentTypeError):
                server.private_lan_address(address)
        with serving(self.tmp.name, lan_address="192.168.1.10") as (url, port):
            host = f"192.168.1.10:{port}"
            self.assertEqual(request(client(), url, CONSULTATIONS)[0], 403)
            self.assertEqual(request(client(), url, CONSULTATIONS, headers={"Host": host})[0], 200)
            denied = request(client(), url, TURNS, turn(message="A question"),
                             headers={"Host": host, "Origin": url})
            self.assertEqual((denied[0], denied[1]["code"]), (403, "origin_denied"))
        with serving(self.tmp.name, origin="https://legacy.test") as (url, _):
            status, _, headers = request(client(), url, CONSULTATIONS, headers={"Host": "legacy.test"})
            self.assertEqual(status, 200)
            self.assertIn("Secure", headers["Set-Cookie"])


if __name__ == "__main__":
    unittest.main()
