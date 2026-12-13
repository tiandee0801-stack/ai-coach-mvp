"""Standalone consultation history in the existing per-browser workspace."""

from contextlib import closing
import json
import re
import threading
import uuid

from domain import DomainError, ID, Store, dumps, integer, now, text


TURN_LIMIT = 200
DIRECTION_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESULT_KINDS = {"clarify", "directions", "answer", "limited", "review"}
FEEDBACK_FIELDS = ("helpful", "solved")


class ConsultationStore(Store):
    def __init__(self, db_path):
        super().__init__(db_path)
        self._pending = {}
        self._pending_lock = threading.Lock()
        with closing(self.db()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS lf_consultations (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, language TEXT NOT NULL,
                    updated_at TEXT NOT NULL, revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lf_consultation_turns (
                    consultation_id TEXT NOT NULL, request_id TEXT NOT NULL,
                    expected_revision INTEGER NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (consultation_id, request_id)
                );
                CREATE TABLE IF NOT EXISTS lf_deleted_consultations (
                    id TEXT PRIMARY KEY
                );
            """)

    def list_consultations(self):
        with closing(self.db()) as db:
            rows = db.execute("""
                SELECT id, title, language, updated_at FROM lf_consultations
                ORDER BY updated_at DESC, id DESC
            """).fetchall()
        return [{"id": ident, "title": title, "language": language, "updatedAt": updated}
                for ident, title, language, updated in rows]

    def _read_consultation(self, db, ident):
        row = db.execute("""
            SELECT title, language, updated_at, revision FROM lf_consultations WHERE id=?
        """, (ident,)).fetchone()
        if row is None:
            return None
        title, language, updated, revision = row
        turns = db.execute("""
            SELECT data FROM lf_consultation_turns WHERE consultation_id=?
            ORDER BY expected_revision
        """, (ident,)).fetchall()
        return {"id": ident, "title": title, "language": language, "updatedAt": updated,
                "revision": revision, "turns": [json.loads(turn[0]) for turn in turns]}

    def get_consultation(self, ident):
        with closing(self.db()) as db, db:
            db.execute("BEGIN")
            consultation = self._read_consultation(db, ident)
        if consultation is None:
            raise DomainError("Consultation not found.", "not_found", 404)
        return consultation

    def set_consultation_feedback(self, ident, payload):
        turn_id = payload.get("turnId")
        if not isinstance(turn_id, str) or not ID.fullmatch(turn_id):
            raise DomainError("A valid turn ID is required.", "invalid_turn_id", 422)
        fields = payload.keys() - {"turnId"}
        if (not fields or not fields.issubset(FEEDBACK_FIELDS)
                or any(payload[field] is not None and not isinstance(payload[field], bool) for field in fields)):
            raise DomainError("Provide helpful or solved as true, false, or null.", "invalid_feedback", 422)

        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            consultation = self._read_consultation(db, ident)
            turns = consultation["turns"] if consultation is not None else ()
            turn = next((item for item in turns if item["id"] == turn_id), None)
            if turn is None:
                raise DomainError("Consultation or answer not found.", "not_found", 404)
            if turn["result"]["kind"] != "answer":
                raise DomainError("Feedback is available for answers.", "feedback_not_applicable", 422)

            current = turn.get("feedback")
            feedback = {field: payload.get(field, (current or {}).get(field)) for field in FEEDBACK_FIELDS}
            stored = feedback if any(value is not None for value in feedback.values()) else None
            if stored != current:
                if stored is None:
                    del turn["feedback"]
                else:
                    turn["feedback"] = stored
                db.execute("UPDATE lf_consultation_turns SET data=? WHERE consultation_id=? AND request_id=?",
                           (dumps(turn), ident, turn["requestId"]))
            return feedback

    def _deleted(self, db, ident):
        return db.execute("SELECT 1 FROM lf_deleted_consultations WHERE id=?", (ident,)).fetchone() is not None

    def _check_turn(self, db, ident, request_id, revision, language, turn_input):
        if self._deleted(db, ident):
            raise DomainError("Consultation not found.", "not_found", 404)
        consultation = self._read_consultation(db, ident)
        if consultation is None:
            if revision != 0 or "message" not in turn_input:
                raise DomainError("Consultation not found.", "not_found", 404)
            return None, False

        previous = db.execute("""
            SELECT expected_revision, data FROM lf_consultation_turns
            WHERE consultation_id=? AND request_id=?
        """, (ident, request_id)).fetchone()
        if previous is not None:
            if (language, revision, turn_input) != (consultation["language"], previous[0], json.loads(previous[1])["input"]):
                raise DomainError("This request ID was already used for a different turn.", "idempotency_conflict", 409)
            return consultation, True
        if language != consultation["language"]:
            raise DomainError("The consultation language cannot change mid-thread.", "language_conflict", 409)
        if revision != consultation["revision"]:
            raise DomainError("The consultation was updated. Reload it and try again.", "stale_revision", 409)
        if revision >= TURN_LIMIT:
            raise DomainError("This consultation is full. Start a new one.", "chat_limit", 409)
        return consultation, False

    def append_consultation_turn(self, ident, payload, answer):
        request_id = payload.get("requestId")
        if not isinstance(request_id, str) or not ID.fullmatch(request_id):
            raise DomainError("A valid request ID is required.", "invalid_request_id", 422)
        revision = integer(payload.get("expectedRevision"), 0, TURN_LIMIT)
        language = payload.get("language")
        if language != "en":
            raise DomainError("English is the supported consultation language.", "unsupported_language", 422)
        input_keys = payload.keys() - {"requestId", "expectedRevision", "language"}
        if input_keys == {"message"}:
            turn_input = {"message": text(payload, "message", 800, required=True)}
        elif input_keys == {"directionId"} and isinstance(payload["directionId"], str) and DIRECTION_ID.fullmatch(payload["directionId"]):
            turn_input = {"directionId": payload["directionId"]}
        else:
            raise DomainError("Submit one question or select one direction.", "invalid_turn_input", 422)

        pending = (request_id, revision, language, turn_input)
        with self._pending_lock:
            with closing(self.db()) as db, db:
                db.execute("BEGIN")
                consultation, replay = self._check_turn(db, ident, *pending)
            if replay:
                return consultation
            previous = self._pending.get(ident)
            if previous is not None:
                if previous[0] == request_id and previous != pending:
                    raise DomainError("This request ID is in use for a different turn.", "idempotency_conflict", 409)
                raise DomainError("A reply is still being prepared. Check this consultation before retrying.", "request_pending", 409)
            self._pending[ident] = pending

        try:
            result = answer(consultation["turns"] if consultation else [], turn_input, language)
            turn = self._validated_turn(request_id, turn_input, result)
            with closing(self.db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                consultation, replay = self._check_turn(db, ident, *pending)
                if replay:
                    return consultation
                if consultation is None:
                    title = " ".join(turn_input["message"].split())[:72]
                    db.execute("INSERT INTO lf_consultations VALUES(?,?,?,?,?)",
                               (ident, title, language, turn["createdAt"], 1))
                else:
                    db.execute("UPDATE lf_consultations SET updated_at=?, revision=? WHERE id=?",
                               (turn["createdAt"], revision + 1, ident))
                db.execute("INSERT INTO lf_consultation_turns VALUES(?,?,?,?)",
                           (ident, request_id, revision, dumps(turn)))
                return self._read_consultation(db, ident)
        finally:
            with self._pending_lock:
                del self._pending[ident]

    def _validated_turn(self, request_id, turn_input, result):
        valid = (isinstance(result, dict) and isinstance(result.get("kind"), str)
                 and result["kind"] in RESULT_KINDS
                 and isinstance(result.get("text"), str) and 1 <= len(result["text"].strip()) <= 6000
                 and isinstance(result.get("sources", []), list))
        if not valid:
            raise DomainError("The Coach response could not be saved. Try again.", "invalid_model_result", 502)
        if result["kind"] == "directions":
            directions = result.get("directions")
            if not isinstance(directions, list) or not directions or not all(
                    isinstance(item, dict) and isinstance(item.get("id"), str)
                    and DIRECTION_ID.fullmatch(item["id"]) and isinstance(item.get("label"), str)
                    and isinstance(item.get("description"), str) for item in directions):
                raise DomainError("The guidance options could not be saved. Try again.", "invalid_model_result", 502)
        return {"id": uuid.uuid4().hex, "requestId": request_id, "input": turn_input,
                "result": result, "createdAt": now()}

    def delete_consultation(self, ident):
        with self._pending_lock, closing(self.db()) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            if self._deleted(db, ident):
                return
            deleted = db.execute("DELETE FROM lf_consultations WHERE id=?", (ident,)).rowcount
            if not deleted and ident not in self._pending:
                raise DomainError("Consultation not found.", "not_found", 404)
            db.execute("DELETE FROM lf_consultation_turns WHERE consultation_id=?", (ident,))
            db.execute("INSERT INTO lf_deleted_consultations VALUES(?)", (ident,))
