"""Summarize saved consultation outcomes from an explicit local trial dataset."""

import argparse
from contextlib import closing
from itertools import groupby
import json
from operator import itemgetter
from pathlib import Path
import re
import sqlite3
import sys


WORKSPACE_NAME = re.compile(r"[0-9a-f]{64}")
FINAL_STATES = ("answer", "clarify", "directions", "limited", "review", "unknown")
FEEDBACK_DIMENSIONS = ("helpful", "solved")
FEEDBACK_VALUES = {"true": "yes", "false": "no"}
CONSULTATION_TABLES = {"lf_consultations", "lf_consultation_turns"}


class TrialDataError(Exception):
    """A path-free message suitable for the command line."""


def workspace_databases(root):
    if root.is_symlink() or not root.is_dir():
        raise TrialDataError("Provide an existing local trial data directory.")
    for workspace in root.resolve().iterdir():
        if not WORKSPACE_NAME.fullmatch(workspace.name) or workspace.is_symlink() or not workspace.is_dir():
            continue
        database = workspace / "coach.sqlite3"
        if not database.is_symlink() and database.is_file():
            yield database


def saved_consultations(database):
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = database.with_name(database.name + suffix)
        if sidecar.is_symlink() or sidecar.exists():
            raise TrialDataError("SQLite recovery files are present. Stop writes and use a clean trial snapshot.")

    # Immutable mode avoids creating SQLite lock/recovery files. The dataset must be quiescent.
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        tables = {name for (name,) in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('lf_consultations','lf_consultation_turns')"
        )}
        if not tables:
            return
        if tables != CONSULTATION_TABLES:
            raise TrialDataError("A trial database has an incomplete consultation schema.")
        rows = db.execute("""
            SELECT consultation.id,
                   json_extract(turn.data, '$.result.kind'),
                   json_type(turn.data, '$.feedback.helpful'),
                   json_type(turn.data, '$.feedback.solved')
            FROM lf_consultations AS consultation
            LEFT JOIN lf_consultation_turns AS turn ON turn.consultation_id = consultation.id
            ORDER BY consultation.id, turn.expected_revision
        """)
        for _, turns in groupby(rows, key=itemgetter(0)):
            yield turns


def collect_metrics(root):
    saved = 0
    with_answer = 0
    answer_turns = 0
    final_status = dict.fromkeys(FINAL_STATES, 0)
    feedback = {
        dimension: dict.fromkeys(("yes", "no", "unknown"), 0)
        for dimension in FEEDBACK_DIMENSIONS
    }

    for database in workspace_databases(root):
        for turns in saved_consultations(database):
            saved += 1
            has_answer = False
            latest = None
            for _, latest, helpful, solved in turns:
                if latest != "answer":
                    continue
                has_answer = True
                answer_turns += 1
                for dimension, value in zip(FEEDBACK_DIMENSIONS, (helpful, solved)):
                    feedback[dimension][FEEDBACK_VALUES.get(value, "unknown")] += 1
            with_answer += int(has_answer)
            final_status[latest if latest in final_status else "unknown"] += 1

    return {
        "saved_consultations": saved,
        "consultations_with_answer": {"count": with_answer, "denominator": saved},
        "latest_saved_turn_status": {"counts": final_status, "denominator": saved},
        "answer_turns": answer_turns,
        "answer_feedback": {"denominator": answer_turns, **feedback},
    }


class TrialArgumentParser(argparse.ArgumentParser):
    def error(self, _message):
        super().error("Supply one authorized local trial data directory with --data.")


def main(argv=None):
    parser = TrialArgumentParser(
        prog="consultation_metrics.py",
        description="Print anonymous saved-consultation counts from a stopped local trial.",
        allow_abbrev=False,
    )
    parser.add_argument("--data", action="append", type=Path, required=True,
                        metavar="TRIAL_DIR", help="authorized local data directory with SQLite writes stopped")
    args = parser.parse_args(argv)
    if len(args.data) != 1:
        parser.error("Expected one data directory.")

    try:
        report = collect_metrics(args.data[0])
    except TrialDataError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError):
        print("Trial data could not be read. Use a clean, supported local SQLite snapshot.", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
