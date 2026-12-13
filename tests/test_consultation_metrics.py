import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from consultation_store import ConsultationStore


SYNTHETIC_TEXT = "Synthetic consultation text that must not enter the report."


class ConsultationMetricsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "authorized-trial"
        self.data.mkdir()

    def workspace(self, prefix, root=None):
        location = (root or self.data) / (prefix * 64)
        location.mkdir(parents=True)
        return ConsultationStore(location / "coach.sqlite3")

    def add_turn(self, store, consultation_id, revision, outcome):
        answer = {"kind": outcome, "text": SYNTHETIC_TEXT}
        if outcome == "directions":
            answer["directions"] = [{"id": "strength", "label": "Strength", "description": "One starting point."}]
        payload = {"requestId": format(revision + 1, "032x"), "expectedRevision": revision,
                   "language": "en", "message": SYNTHETIC_TEXT}
        consultation = store.append_consultation_turn(consultation_id, payload, lambda *_: answer)
        return consultation["turns"][-1]["id"]

    def run_metrics(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "consultation_metrics.py"), *map(str, args)],
            cwd=self.root, text=True, capture_output=True, timeout=8,
        )

    def test_counts_current_feedback_and_excludes_deleted_and_unapproved_data(self):
        first = self.workspace("a")
        second = self.workspace("b")
        external = self.workspace("c", self.root / "outside")

        self.add_turn(first, "1" * 32, 0, "clarify")
        rated_first = self.add_turn(first, "1" * 32, 1, "answer")
        first.set_consultation_feedback("1" * 32, {"turnId": rated_first, "helpful": True, "solved": False})
        first.set_consultation_feedback("1" * 32, {"turnId": rated_first, "helpful": False})
        first.set_consultation_feedback("1" * 32, {"turnId": rated_first, "helpful": None, "solved": True})
        self.add_turn(first, "1" * 32, 2, "limited")

        self.add_turn(first, "2" * 32, 0, "directions")
        deleted = self.add_turn(first, "3" * 32, 0, "answer")
        first.set_consultation_feedback("3" * 32, {"turnId": deleted, "helpful": True})
        first.delete_consultation("3" * 32)

        self.add_turn(second, "1" * 32, 0, "answer")
        rated_second = self.add_turn(second, "1" * 32, 1, "answer")
        second.set_consultation_feedback("1" * 32, {"turnId": rated_second, "helpful": False, "solved": False})

        self.add_turn(external, "4" * 32, 0, "answer")
        (self.data / ("c" * 64)).symlink_to(external.path.parent, target_is_directory=True)
        linked_workspace = self.data / ("d" * 64)
        linked_workspace.mkdir()
        (linked_workspace / "coach.sqlite3").symlink_to(external.path)

        databases = [first.path, second.path, external.path]
        contents_before = {db: db.read_bytes() for db in databases}
        files_before = set(self.root.rglob("*"))
        result = self.run_metrics("--data", self.data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(SYNTHETIC_TEXT, result.stdout)
        self.assertNotIn(str(self.data), result.stdout)
        self.assertNotIn("1" * 32, result.stdout)
        self.assertNotIn(rated_first, result.stdout)
        self.assertEqual(json.loads(result.stdout), {
            "saved_consultations": 3,
            "consultations_with_answer": {"count": 2, "denominator": 3},
            "latest_saved_turn_status": {
                "denominator": 3,
                "counts": {"answer": 1, "clarify": 0, "directions": 1, "limited": 1, "review": 0, "unknown": 0},
            },
            "answer_turns": 3,
            "answer_feedback": {
                "denominator": 3,
                "helpful": {"yes": 0, "no": 1, "unknown": 2},
                "solved": {"yes": 1, "no": 1, "unknown": 1},
            },
        })
        self.assertEqual({db: db.read_bytes() for db in databases}, contents_before)
        self.assertEqual(set(self.root.rglob("*")), files_before)

    def test_requires_an_explicit_directory_and_hides_paths_on_errors(self):
        self.workspace("a", self.root / "runtime")
        absent = self.root / "unsupported-private-trial"
        for args in ((), (absent,), ("--data", absent), ("--data", self.data, "--data", absent)):
            with self.subTest(args=args):
                result = self.run_metrics(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertNotIn(str(absent), result.stderr)
                self.assertNotIn(str(self.data), result.stderr)

    def test_refuses_trial_databases_with_sqlite_recovery_files(self):
        database = self.workspace("a").path
        database.with_name("coach.sqlite3-wal").touch()
        result = self.run_metrics("--data", self.data)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("SQLite recovery files", result.stderr)
        self.assertNotIn(str(self.data), result.stderr)
