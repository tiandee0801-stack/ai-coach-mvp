from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from unittest.mock import patch

from test_consultation_http import THREAD, TURNS, client, request, server, serving, turn


FEEDBACK = f"{THREAD}/feedback"
ANSWER = {"kind": "answer", "text": "Stored English answer.", "sources": []}


class ConsultationFeedbackHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.browser = client()

    def start_consultation(self, url):
        status, body, _ = request(self.browser, url, TURNS, turn(message="My exercise question."))
        self.assertEqual(status, 200)
        return body["consultation"]

    def test_feedback_dimensions_update_and_withdraw_independently(self):
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=ANSWER) as policy:
            original = self.start_consultation(url)
            turn_id = original["turns"][0]["id"]
            self.assertNotIn("feedback", original["turns"][0])
            listing = request(self.browser, url, "/api/consultations")[1]

            for change, expected in (
                ({"helpful": True}, {"helpful": True, "solved": None}),
                ({"solved": False}, {"helpful": True, "solved": False}),
                ({"helpful": None}, {"helpful": None, "solved": False}),
                ({"solved": None}, {"helpful": None, "solved": None}),
            ):
                with self.subTest(change=change):
                    result = request(self.browser, url, FEEDBACK, {"turnId": turn_id, **change})
                    self.assertEqual(result[:2], (200, {"feedback": expected}))
                    saved = request(self.browser, url, THREAD)[1]["consultation"]
                    if any(value is not None for value in expected.values()):
                        self.assertEqual(saved["turns"][0].pop("feedback"), expected)
                    self.assertEqual(saved, original)
                    self.assertEqual(request(self.browser, url, "/api/consultations")[1], listing)
            policy.assert_called_once()

    def test_feedback_rejects_unknown_fields_values_and_turns(self):
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=ANSWER):
            original = self.start_consultation(url)
            turn_id = original["turns"][0]["id"]
            for change in ({}, {"helpful": 1}, {"solved": "false"}, {"solved": []},
                           {"helpful": True, "text": "Private note"},
                           {"solved": False, "_text": "Private note"}):
                with self.subTest(change=change):
                    status, body, _ = request(self.browser, url, FEEDBACK, {"turnId": turn_id, **change})
                    self.assertEqual((status, body["code"]), (422, "invalid_feedback"))
            status, body, _ = request(self.browser, url, FEEDBACK, {"turnId": "invalid", "helpful": True})
            self.assertEqual((status, body["code"]), (422, "invalid_turn_id"))
            status, _, _ = request(self.browser, url, FEEDBACK, {"turnId": "f" * 32, "solved": True})
            self.assertEqual(status, 404)
            self.assertEqual(request(self.browser, url, THREAD)[1]["consultation"], original)

    def test_feedback_applies_only_to_answer_turns(self):
        replies = [
            {"kind": "clarify", "text": "Which exercise?"},
            {"kind": "directions", "text": "Choose a direction.", "directions": [
                {"id": "training-basics", "label": "Training basics", "description": "Learn a concept."}]},
            {"kind": "limited", "text": "No applicable source."},
            {"kind": "review", "text": "Professional guidance recommended."},
        ]
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", side_effect=replies):
            for index, reply in enumerate(replies):
                with self.subTest(kind=reply["kind"]):
                    question = turn(format(index + 1, "032x"), index, message="My exercise question.")
                    response = request(self.browser, url, TURNS, question)
                    self.assertEqual(response[0], 200)
                    turn_id = response[1]["consultation"]["turns"][-1]["id"]
                    status, error, _ = request(self.browser, url, FEEDBACK, {"turnId": turn_id, "helpful": True})
                    self.assertEqual((status, error["code"]), (422, "feedback_not_applicable"))

    def test_feedback_is_isolated_persistent_and_removed_with_consultation(self):
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=ANSWER):
            original = self.start_consultation(url)
            turn_id = original["turns"][0]["id"]
            change = {"turnId": turn_id, "helpful": False, "solved": True}
            feedback = {"helpful": False, "solved": True}
            self.assertEqual(request(self.browser, url, FEEDBACK, change)[:2], (200, {"feedback": feedback}))
            other = client()
            self.assertEqual(request(other, url, THREAD)[0], 404)
            self.assertEqual(request(other, url, FEEDBACK, change)[0], 404)

        with serving(self.tmp.name) as (url, _):
            self.assertEqual(request(self.browser, url, "/api/health")[1]["version"], "1.5.0")
            saved = request(self.browser, url, THREAD)[1]["consultation"]
            self.assertEqual(saved["turns"][0]["feedback"], feedback)
            self.assertEqual(request(self.browser, url, THREAD, method="DELETE")[:2], (200, {"deleted": True}))

        with serving(self.tmp.name) as (url, _):
            self.assertEqual(request(self.browser, url, THREAD)[0], 404)
            self.assertEqual(request(self.browser, url, FEEDBACK, change)[0], 404)

    def test_parallel_feedback_for_separate_dimensions_preserves_both(self):
        with serving(self.tmp.name) as (url, _), patch.object(server, "answer_standalone", return_value=ANSWER):
            turn_id = self.start_consultation(url)["turns"][0]["id"]
            with ThreadPoolExecutor(max_workers=2) as workers:
                results = [workers.submit(request, self.browser, url, FEEDBACK, {"turnId": turn_id, **change})
                           for change in ({"helpful": True}, {"solved": False})]
                self.assertEqual([result.result(timeout=8)[0] for result in results], [200, 200])
            saved = request(self.browser, url, THREAD)[1]["consultation"]
            self.assertEqual(saved["turns"][0]["feedback"], {"helpful": True, "solved": False})
