"""Verified corrections: what LAYA was taught, and when a taught answer may be used again.

Two rules decide what a stored outcome is worth:

exact     The same question about the same view was verified before. The outcome is replayed. A question whose
          view is cut, or holds values worked out from the thing it asks about, lists in ``identified_by`` the
          fields that are compared instead of the view, and in ``replay_requires`` those that must be known.
          An empty view is never replayed. A question answered by a judge that may contradict itself says
          ``"replay": false``: one earlier verdict is an opinion, not a fact.
abstract  The view differs, but every explicit transfer feature is equal. The answer carries the one-sided 95%
          lower confidence bound of the matching cases, ``0.05 ** (1 / n)`` for n different cases that all agree
          (case, spaces and digits make no new case). Two cases prove nothing; the 0.95 gate needs 59. One
          contradiction closes the pattern.

Rows are bound to the question's own words, its options and its scope, never to a file path or a source hash,
so moving or updating LAYA does not forget anything.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from collections import Counter
from pathlib import Path

from .contracts import blank, canonical, digest, folded, labels, transfer_signature

SCHEMA = 2
OLDER = "system1.sqlite"  # the file of LAYA before this format
WAITING = 1             # application_id of a file that could not take over the older one yet
KEEP_DAYS = 14          # how long an unanswered decision can receive its outcome, and how far back undo reaches
KEEP_DECISIONS = 20000  # at most this many unanswered decisions are kept
KEEP_BYTES = 64_000_000  # and at most this much of them
SNAPSHOT_EVERY = 256    # generations between two full lists of active outcomes


def lower_bound(cases):
    """One-sided 95% lower confidence bound on "always right" after ``cases`` agreeing cases and no exception."""
    return 0.05 ** (1 / cases) if cases > 0 else 0.0


def damaged(error):
    """The file itself is broken. Busy, full and read-only are other errors: they pass."""
    return type(error) in (sqlite3.DatabaseError, json.JSONDecodeError) or "malformed" in str(error)


def binding(question, scope):
    """What an outcome belongs to: the question as asked, not its thresholds, features or the model that ran."""
    named = question.get("identified_by")
    return digest({"type": question.get("type"), "instructions": question.get("instructions"),
                   "criteria": question.get("criteria"), "options": sorted(labels(question)),
                   "view": question.get("view"), "scope": scope, **({"identified_by": named} if named else {})})


def nothing(value):
    """Nothing was observed anywhere inside."""
    parts = value.values() if isinstance(value, dict) else value if isinstance(value, list) else None
    return blank(value) if parts is None else all(map(nothing, parts))


def same_case(value):
    """Two texts that differ only in case, spaces or digits are one case, however often they are taught. So are two counts."""
    if isinstance(value, dict):
        return {key: same_case(child) for key, child in value.items()}
    if isinstance(value, list):
        return [same_case(child) for child in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return 0
    return " ".join(re.sub(r"\d+", "0", folded(value)).split()) if isinstance(value, str) else value


def make_record(question, state, scope, set_hash):
    view, viewed = question.get("view"), bool(question.get("view")) and isinstance(state, dict)
    present = {key: state[key] for key in view if key in state} if viewed else state
    observed = {key: present.get(key) for key in view} if viewed else state
    named = question.get("identified_by")
    compared = {key: state.get(key) for key in named} if named and isinstance(state, dict) else observed
    required = question.get("replay_requires") or []
    return {"binding": binding(question, scope),
            "question_hash": digest({"question": question, "option_order": labels(question), "set": set_hash}),
            "scope": scope, "view_digest": digest(compared), "case_digest": digest(same_case(observed)),
            "labels": labels(question), "learning": question.get("learning", "instant"),
            "replayable": question.get("replay", True) is not False and not nothing(observed) and (
                not required or isinstance(state, dict) and not any(blank(state.get(key)) for key in required)),
            "abstract_answers": question.get("abstract_answers"),
            "transfer_digest": transfer_signature(question, present)}


class Memory:
    def __init__(self, path, capacity=4096):
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            raise ValueError("memory capacity must be a positive integer")
        self.capacity, self.path, self.notice = capacity, str(path), ""
        self.older = Path(self.path).with_name(OLDER) if self.path != ":memory:" and Path(self.path).name != OLDER else None
        self._copy_older()
        try:
            self._open()
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            self._start_again(exc)

    def _start_again(self, error):
        if not damaged(error) or self.path == ":memory:":
            raise error
        self._set_aside(error)
        self._open()

    def _copy_older(self):
        """Start from a copy of the older LAYA's file and never write to that file. An older Neyvia that is still open, or that
        the person goes back to, keeps its lessons, and cannot undo what is taught here."""
        self.waiting = False
        if self.older is None:
            return
        for rest in self._parts():  # of a start that was interrupted
            rest.unlink(missing_ok=True)
        if not self.older.is_file() or Path(self.path).exists() and not self._still_waiting():
            return
        part = Path(f"{self.path}.{uuid.uuid4().hex[:8]}.part")
        try:
            source, copy = sqlite3.connect(str(self.older), timeout=10), sqlite3.connect(str(part))
            try:
                source.backup(copy)
            finally:
                copy.close()
                source.close()
            for suffix in ("-wal", "-shm"):
                Path(self.path + suffix).unlink(missing_ok=True)
            part.replace(self.path)
        except (OSError, sqlite3.Error) as exc:
            self.waiting = True
            self.notice = (f"The lessons of an older LAYA ({self.older.name}) could not be read: {exc}. LAYA started with empty memory "
                           "and tries again at the next start, until it has learned something new.")
        finally:
            for rest in self._parts():
                rest.unlink(missing_ok=True)

    def _parts(self):
        return list(Path(self.path).parent.glob(Path(self.path).name + ".*.part*"))

    def _still_waiting(self):
        """An earlier start could not read the older file, and nothing was taught since."""
        try:
            db = sqlite3.connect(self.path, timeout=10)
            try:
                return db.execute("PRAGMA application_id").fetchone()[0] == WAITING and not db.execute("SELECT 1 FROM outcomes").fetchone()
            finally:
                db.close()
        except sqlite3.Error:
            return False

    def _open(self):
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.text_factory = lambda raw: raw.decode("utf-8", "replace")  # one broken letter must not stop the rest
        fresh = not self.db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        if fresh:
            self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        elif (state := self.db.execute("PRAGMA quick_check(1)").fetchone()[0]) != "ok":
            raise sqlite3.DatabaseError(state)
        if fresh and self.waiting:
            self.db.execute(f"PRAGMA application_id={WAITING}")
        self.db.execute("PRAGMA secure_delete=ON")  # what is erased leaves no readable rest in the file
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS decisions (
                id TEXT PRIMARY KEY, ts REAL NOT NULL, request_json TEXT NOT NULL,
                identity_json TEXT NOT NULL, response_json TEXT NOT NULL, records_json TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS decisions_ts ON decisions(ts);
            CREATE TABLE IF NOT EXISTS outcomes (
                id TEXT PRIMARY KEY, decision_id TEXT NOT NULL, question TEXT NOT NULL,
                ts REAL NOT NULL, correct TEXT NOT NULL, evidence_json TEXT NOT NULL, kind TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS generations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, reason TEXT NOT NULL,
                active_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS question_sets (
                set_id TEXT PRIMARY KEY, spec_json TEXT NOT NULL, hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS identities (digest TEXT PRIMARY KEY, identity_json TEXT NOT NULL);
        """)
        if self.db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA:
            self._upgrade(fresh)
        self.identities = {row[0] for row in self.db.execute("SELECT digest FROM identities")}
        self.logged, self.logged_bytes = 0, 0
        self._load()
        self.prune()

    def _set_aside(self, reason):
        """A damaged file must not stop LAYA: keep it under another name and start with empty memory."""
        try:
            self.db.close()
        except (AttributeError, sqlite3.Error):
            pass
        stamp, original = time.strftime("%Y%m%d-%H%M%S"), Path(self.path)
        kept = original.with_name(f"{original.stem}.damaged-{stamp}{original.suffix}")
        for suffix in ("", "-wal", "-shm"):
            source = Path(self.path + suffix)
            if source.exists():
                source.replace(str(kept) + suffix)
        self.notice = f"The LAYA memory file was damaged ({reason}). It was kept as {kept.name} and a new one was started."

    def _load(self):
        self.seen = self.db.execute("PRAGMA data_version").fetchone()[0]
        self.active, self.generation = self._active_at(None)
        self.table, unreadable = {}, 0
        for row in self.db.execute("""SELECT outcomes.*, decisions.records_json, decisions.request_json FROM outcomes
                JOIN decisions ON outcomes.decision_id=decisions.id ORDER BY outcomes.ts, outcomes.id"""):
            if row["id"] in self.active:
                try:
                    self._add(self._row(row))
                except (ValueError, KeyError, TypeError, AttributeError):
                    unreadable += 1
        if unreadable:
            self.notice = f"{unreadable} of LAYA's lessons cannot be read any more and are not used."

    def refresh(self):
        """See what another service taught, corrected or erased in this file since the last look."""
        seen = self.db.execute("PRAGMA data_version").fetchone()[0]
        if seen != self.seen:
            self.seen = seen
            if (self.db.execute("SELECT max(id) FROM generations").fetchone()[0] or 0) != self.generation:
                self._load()

    @staticmethod
    def _row(row):
        record = json.loads(row["records_json"])[row["question"]]
        record.pop("features", None)
        record.setdefault("scope", json.loads(row["request_json"]).get("scope", {}))
        return {**record, "outcome_id": row["id"], "correct": row["correct"], "decision_id": row["decision_id"],
                "evidence": json.loads(row["evidence_json"]), "kind": row["kind"], "ts": row["ts"]}

    def _add(self, row):
        self.table.setdefault(row["binding"], {})[row["outcome_id"]] = row

    def _active_at(self, generation):
        """Rebuild the active set from the last full list plus the changes after it."""
        limit = "" if generation is None else " WHERE id<=?"
        rows, active = [], set()
        for row in self.db.execute(f"SELECT id,active_json FROM generations{limit} ORDER BY id DESC",
                                   () if generation is None else (generation,)):
            value = json.loads(row["active_json"])
            rows.append(value)
            if isinstance(value, list):
                break
        for value in reversed(rows):
            active = set(value) if isinstance(value, list) else (active | set(value["add"])) - set(value["remove"])
        latest = self.db.execute("SELECT max(id) FROM generations").fetchone()[0] or 0
        return active, latest if generation is None else generation

    def close(self):
        self.db.close()

    def publish(self, active, reason, *, added=()):
        """Make ``active`` the current memory. Runs inside the caller's transaction when there is one."""
        active = set(active)
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        latest = self.db.execute("SELECT max(id) FROM generations").fetchone()[0] or 0
        if latest != self.generation:
            # Another service wrote to this file: apply only our own change on top of its memory.
            added_ids, removed_ids = active - self.active, self.active - active
            self._load()
            active = (self.active | added_ids) - removed_ids
        full = latest % SNAPSHOT_EVERY == 0
        value = sorted(active) if full else {"add": sorted(active - self.active), "remove": sorted(self.active - active)}
        cursor = self.db.execute("INSERT INTO generations(ts,reason,active_json) VALUES(?,?,?)",
                                 (time.time(), reason, canonical(value)))
        self.db.commit()
        for outcome_id in self.active - active:
            for rows in self.table.values():
                rows.pop(outcome_id, None)
        known = {row["outcome_id"] for row in added}
        for row in added:
            self._add(row)
        missing = active - self.active - known
        self.active, self.generation = active, cursor.lastrowid
        if missing:
            self._load()
        return self.generation

    # ----- decisions
    def log(self, request, identity, response, records):
        """Keep what an outcome needs later. The text asked about and the question's words are kept as digests, unless
        capture was asked for. The names of the options, the scope and the chosen answer stay readable."""
        decision_id = "d_" + uuid.uuid4().hex
        saved = dict(request)
        if not request.get("capture_state", False):
            saved["state"] = {"digest_only": digest(request["state"])}
            if isinstance(saved.get("questions"), dict):
                saved["questions"] = {qid: {"type": question.get("type"), "digest_only": digest(question)}
                                      for qid, question in saved["questions"].items()}
        identity_digest = digest(identity)
        kept = {key: value for key, value in response.items() if key != "identity"}
        if isinstance(kept.get("answers"), dict):
            kept["answers"] = {qid: {key: answer[key] for key in ("answer", "policy", "source", "top_probability", "p_base")
                                     if key in answer} for qid, answer in kept["answers"].items()}
        # The scope is in the request already; once per decision is enough.
        slim = {qid: {key: value for key, value in record.items() if key != "scope"} for qid, record in records.items()}
        values = (canonical(saved), canonical({"digest": identity_digest}), canonical(kept), canonical(slim))

        def write():
            with self.db:
                if identity_digest not in self.identities:
                    self.db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (identity_digest, canonical(identity)))
                self.db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)", (decision_id, time.time(), *values))
        try:
            write()
        except sqlite3.DatabaseError as exc:
            self._start_again(exc)
            write()
        self.identities.add(identity_digest)
        self.logged += 1
        self.logged_bytes += sum(map(len, values))
        if self.logged >= 500 or self.logged_bytes > KEEP_BYTES // 4:
            self.prune()
        return decision_id

    def prune(self, now=None):
        """Forget decisions that never received an outcome, by age, number and size, and lessons that were undone or
        replaced so long ago that no undo reaches them. Returns how many decisions went."""
        cutoff = (time.time() if now is None else now) - KEEP_DAYS * 86400
        self.logged, self.logged_bytes = 0, 0
        with self.db:
            # The lists before the cutoff become one full list, so undo reaches back KEEP_DAYS and no further.
            oldest = self.db.execute("SELECT max(id) FROM generations WHERE ts < ?", (cutoff,)).fetchone()[0]
            if oldest and self.db.execute("SELECT 1 FROM generations WHERE id < ?", (oldest,)).fetchone():
                self.db.execute("UPDATE generations SET active_json=? WHERE id=?",
                                (canonical(sorted(self._active_at(oldest)[0])), oldest))
                self.db.execute("DELETE FROM generations WHERE id < ?", (oldest,))
            named = set(self.active)
            for row in self.db.execute("SELECT active_json FROM generations"):
                value = json.loads(row[0])
                named.update(value if isinstance(value, list) else value["add"] + value["remove"])
            self.db.executemany("DELETE FROM outcomes WHERE id=?", [
                row for row in self.db.execute("SELECT id FROM outcomes WHERE ts < ?", (cutoff,)).fetchall() if row[0] not in named])
            removed = self.db.execute("""DELETE FROM decisions WHERE ts < ? AND id NOT IN
                (SELECT decision_id FROM outcomes)""", (cutoff,)).rowcount
            removed += self.db.execute("""DELETE FROM decisions WHERE id IN (SELECT id FROM (SELECT id,
                row_number() OVER newest AS place, sum(length(request_json) + length(response_json)
                    + length(records_json)) OVER newest AS size
                FROM decisions WHERE id NOT IN (SELECT decision_id FROM outcomes)
                WINDOW newest AS (ORDER BY ts DESC, id)) WHERE place > ? OR size > ?)""",
                                       (KEEP_DECISIONS, KEEP_BYTES)).rowcount
        self.db.execute("PRAGMA incremental_vacuum(20000)").fetchall()
        return removed

    # ----- question sets
    def registered_sets(self):
        return [json.loads(row[0]) for row in self.db.execute("SELECT spec_json FROM question_sets")]

    def register_set(self, spec, info):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO question_sets VALUES(?,?,?)",
                            # As written: the order of the options is part of the question.
                            (info["set"], json.dumps(spec, ensure_ascii=False), info["hash"]))

    # ----- outcomes
    def outcome(self, payload):
        try:
            return self._outcome(payload)
        except sqlite3.DatabaseError as exc:
            self._start_again(exc)
            return self._outcome(payload)

    def _outcome(self, payload):
        self.refresh()
        decision = self.db.execute("SELECT records_json FROM decisions WHERE id=?",
                                   (payload["decision_id"],)).fetchone()
        if decision is None:
            raise ValueError("unknown decision_id")
        records = json.loads(decision["records_json"])
        qid = payload.get("question")
        if qid not in records:
            raise ValueError("unknown question for decision")
        record = records[qid]
        if record.get("learning", "instant") != "instant":
            raise ValueError("question does not permit instant correction")
        correct = payload.get("correct")
        if isinstance(correct, bool) or type(correct) is int:
            correct = str(correct).lower()
        if not isinstance(correct, str) or correct not in record["labels"]:
            raise ValueError("correct must identify an existing option")
        evidence = payload.get("evidence")
        if not isinstance(evidence, dict) or not evidence.get("receipt") or not evidence.get("verifier"):
            raise ValueError("correction requires evidence receipt and verifier")
        kind = payload.get("kind", "user_correction")
        if kind == "user_correction":
            if evidence["verifier"] != "user":
                raise ValueError("user_correction must be explicitly verified by user")
        elif kind == "verified_effect":
            if evidence.get("passed") is not True or evidence["verifier"] in ("user", "laya", "self"):
                raise ValueError("verified_effect requires independent passed evidence")
        else:
            raise ValueError("only user_correction and verified_effect admit instant learning")
        rows = list(self.table.get(record["binding"], {}).values())
        same = [row for row in rows if row["view_digest"] == record["view_digest"]]
        # The person's newest answer about a thing replaces their earlier one and what an automatic check said.
        replaced = {row["outcome_id"] for row in same if kind == "user_correction"}
        repeated = [row for row in same if row["correct"] == correct and row["outcome_id"] not in replaced]
        if repeated and kind != "user_correction":  # a repeat adds neither support nor size
            return {"outcome_id": repeated[0]["outcome_id"], "generation": self.generation, "durable": True,
                    "already_known": repeated[0]["outcome_id"]}
        outcome_id, ts = "o_" + uuid.uuid4().hex, time.time()
        retired = set()
        if not replaced and len(self.active) >= self.capacity:
            retired = self._least_valued(len(self.active) + 1 - self.capacity, {**record, "correct": correct})
            if not retired and kind != "user_correction":
                raise ValueError(f"LAYA's memory is full ({self.capacity} lessons) and none can be dropped safely")
            self.notice = f"LAYA's memory is full ({self.capacity} lessons). Each new lesson takes the place of an old one."
        with self.db:
            self.db.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?)",
                            (outcome_id, payload["decision_id"], qid, ts, correct, canonical(evidence), kind))
            record = {key: value for key, value in record.items() if key != "features"}
            request = self.db.execute("SELECT request_json FROM decisions WHERE id=?", (payload["decision_id"],)).fetchone()
            record.setdefault("scope", json.loads(request[0]).get("scope", {}))
            self.publish((self.active - replaced - retired) | {outcome_id}, "outcome:" + outcome_id, added=[
                {**record, "outcome_id": outcome_id, "correct": correct, "decision_id": payload["decision_id"],
                 "evidence": evidence, "kind": kind, "ts": ts}])
        return {"outcome_id": outcome_id, "generation": self.generation, "durable": True,
                **({"replaced": sorted(replaced)} if replaced else {}), **({"retired": sorted(retired)} if retired else {})}

    def _least_valued(self, count, new):
        """Lessons to drop from a full memory: first from patterns with cases to spare, then the oldest, a person's own
        last. Never one side of a contradiction: that would turn "lessons disagree" into a confident answer."""
        def groups(row):
            return [("view", row["binding"], row["view_digest"]),
                    *([("pattern", row["binding"], row["transfer_digest"])] if row.get("transfer_digest") else [])]
        rows, cases = [*self.rows(), {**new, "outcome_id": None, "kind": None, "ts": 0}], Counter()
        for row in rows:
            cases.update((group, row["correct"]) for group in groups(row))
        total = Counter()
        for (group, _), number in cases.items():
            total[group] += number

        def spare(row):
            pattern = groups(row)[1:]
            return cases[pattern[0], row["correct"]] if pattern else 0
        chosen = set()
        for row in sorted(rows[:-1], key=lambda row: (row["kind"] == "user_correction", spare(row) <= 200, row["ts"])):
            if len(chosen) == count:
                break
            alone = [group for group in groups(row) if total[group] > cases[group, row["correct"]]
                     and (group[0] == "view" or cases[group, row["correct"]] == 1)]
            if not alone:
                chosen.add(row["outcome_id"])
                for group in groups(row):
                    cases[group, row["correct"]] -= 1
                    total[group] -= 1
        return chosen

    def revoke(self, outcome_id):
        if outcome_id not in self.active:
            if self.db.execute("SELECT 1 FROM outcomes WHERE id=?", (outcome_id,)).fetchone():
                return {"generation": self.generation, "revoked": outcome_id, "durable": True, "already": True}
            raise ValueError("unknown outcome")
        return {"generation": self.publish(self.active - {outcome_id}, "revoke:" + outcome_id),
                "revoked": outcome_id, "durable": True}

    def rollback(self, generation):
        """Return to an earlier memory; 0 is the empty one."""
        if generation != 0 and not self.db.execute("SELECT 1 FROM generations WHERE id=?", (generation,)).fetchone():
            raise ValueError("unknown generation")
        active = self._active_at(generation)[0] if generation else set()
        return {"generation": self.publish(active, "rollback:" + str(generation))}

    def forget(self):
        """Erase everything that was taught: the stored rows, the log beside the file, damaged copies and an older LAYA's file.
        ``left`` names the files another program held open."""
        with self.db:
            for table in ("outcomes", "decisions", "generations", "identities"):
                self.db.execute(f"DELETE FROM {table}")
        self.identities = set()
        self._load()  # first: whatever happens to the files, nothing erased is answered any more
        self.db.execute("PRAGMA application_id=0")  # and an older file that cannot be deleted now is not read again
        self.db.execute("VACUUM")
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        original, copies, left = Path(self.path), [], []
        if self.path != ":memory:":
            copies = [*original.parent.glob(f"{original.stem}.damaged-*"), *self._parts()]
        if self.older is not None:
            copies += [self.older.with_name(self.older.name + suffix) for suffix in ("", "-wal", "-shm")]
        for copy in copies:
            try:
                copy.unlink(missing_ok=True)
            except OSError:
                left.append(copy.name)
        self.notice = f"Older lessons are still in {', '.join(left)}, because another program has the file open. LAYA does not use them." if left else ""
        return {"generation": self.generation, "forgotten": not left, **({"left": left} if left else {})}

    def generations(self):
        return [dict(row) for row in self.db.execute("SELECT id,ts,reason FROM generations ORDER BY id")]

    def rows(self, binding=None):
        if binding:
            return list(self.table.get(binding, {}).values())
        return [row for rows in self.table.values() for row in rows.values()]

    # ----- use
    def replays(self, record):
        """The same question about the same view was verified, without a contradiction: no model has to be asked."""
        return record.get("replayable", True) and len({row["correct"] for row in self.rows(record["binding"])
                                                       if row["view_digest"] == record["view_digest"]}) == 1

    def apply(self, record, base):
        """The answer memory supports for this record, or the untouched base distribution."""
        rows = self.rows(record["binding"])
        metadata = {"source": "laya", "evidence": [], "conflict": False, "confidence_kind": "base_model", "novelty": 1.0}
        if not rows:
            return base.copy(), metadata

        def cited(found, level):
            return [{"outcome_id": row["outcome_id"], "level": level} for row in found[:20]]
        exact = [row for row in rows if row["view_digest"] == record["view_digest"]]
        if exact and record.get("replayable", True):
            answers = {row["correct"] for row in exact}
            metadata.update(evidence=cited(exact, "M0"), support=len(exact))
            if len(answers) > 1:
                return base.copy(), {**metadata, "source": "escalated", "conflict": True}
            correct = next(iter(answers))
            return {key: float(key == correct) for key in base}, {
                **metadata, "source": "m0", "novelty": 0.0, "confidence_kind": "verified_exact_match_not_calibrated"}
        signature = record.get("transfer_digest")
        matches = [row for row in rows if signature and row.get("transfer_digest") == signature]
        if not matches:
            return base.copy(), metadata
        answers = {row["correct"] for row in matches}
        metadata.update(evidence=cited(matches, "M1"))
        if len(answers) > 1:
            return base.copy(), {**metadata, "source": "escalated", "conflict": True,
                                 "admission": "abstract_correction_conflict"}
        correct = next(iter(answers))
        support = len({row.get("case_digest") or row["view_digest"] for row in matches})
        allowed = record.get("abstract_answers")
        contrast = any(row.get("transfer_digest") and row["transfer_digest"] != signature and row["correct"] != correct
                       for row in rows)
        if (allowed is not None and correct not in allowed) or support < 2 or not contrast:
            return base.copy(), {**metadata, "support": support, "admission": "abstract_answer_not_admitted"}
        bound = lower_bound(support)
        if bound <= max(base.values()) or bound <= .5:
            # So few cases say less than the model itself, and the rest would go to the answer they speak against.
            return base.copy(), {**metadata, "support": support, "admission": "too_few_cases"}
        rest = sum(value for key, value in base.items() if key != correct)
        share = {key: (value / rest if rest > 0 else 1 / (len(base) - 1)) for key, value in base.items() if key != correct}
        return {key: bound if key == correct else (1 - bound) * share[key] for key in base}, {
            **metadata, "source": "m1", "novelty": 0.0, "support": support,
            "confidence_kind": "lower_95_bound_of_agreeing_cases", "admission": "explicit_features_support_and_contrast"}

    # ----- upgrade of files written before schema 2
    def _upgrade(self, fresh):
        """One transaction: an interrupted upgrade leaves the old file as it was, and the next start does it again."""
        if fresh:
            self.db.execute(f"PRAGMA user_version={SCHEMA}")
            self.db.commit()
        else:
            now = time.time()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("DELETE FROM decisions WHERE ts < ? AND id NOT IN (SELECT decision_id FROM outcomes)",
                                (now - KEEP_DAYS * 86400,))
                self.db.execute("""DELETE FROM decisions WHERE id IN (SELECT id FROM decisions WHERE id NOT IN
                    (SELECT decision_id FROM outcomes) ORDER BY ts DESC LIMIT -1 OFFSET ?)""", (KEEP_DECISIONS,))
                specs = {digest(spec): spec for spec in self.registered_sets()}
                bound = set()
                for row in self.db.execute("SELECT * FROM decisions").fetchall():
                    try:
                        bound |= {(row["id"], qid) for qid in self._upgrade_row(row, specs)}
                    except (ValueError, KeyError, TypeError, AttributeError):  # one damaged row; its lesson is counted below
                        self.db.execute("DELETE FROM decisions WHERE id=?", (row["id"],))
                active, latest = self._active_at(None)
                kept = {row["id"] for row in self.db.execute("SELECT id,decision_id,question FROM outcomes")
                        if row["id"] in active and (row["decision_id"], row["question"]) in bound}
                if len(kept) < len(active):
                    # The old file does not say which whole page or request they were about, so they can prove nothing now.
                    self.notice = f"{len(active) - len(kept)} lessons from an older LAYA could not be matched safely and are no longer used."
                active = kept
                if latest:
                    self.db.execute("DELETE FROM generations")
                    self.db.execute("INSERT INTO generations(id,ts,reason,active_json) VALUES(?,?,?,?)",
                                    (latest, now, "upgrade", canonical(sorted(active))))
                self.db.execute(f"PRAGMA user_version={SCHEMA}")
            try:
                self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
                self.db.execute("VACUUM")
            except sqlite3.OperationalError:
                pass  # no room for a second copy now; the lessons are safe and the space is used again

    def _upgrade_row(self, row, specs):
        """Drop stored vectors and private text, and re-bind a row when its question can be proved unchanged."""
        request, records = json.loads(row["request_json"]), json.loads(row["records_json"])
        identity, response = json.loads(row["identity_json"]), json.loads(row["response_json"])
        asked = request.get("questions") if isinstance(request.get("questions"), dict) else {}
        bound = []
        for qid, record in records.items():
            record.pop("features", None)
            candidates = [(asked[qid], "ad-hoc")] if qid in asked else [
                (spec["questions"][qid], sha) for sha, spec in specs.items() if qid in spec.get("questions", {})]
            for question, set_hash in candidates:
                try:
                    # The options were stored in alphabetical order, but asked in the order the record kept.
                    order = record.get("labels")
                    if not isinstance(order, list) or sorted(order) != sorted(labels(question)):
                        order = labels(question)
                    old = digest({"question": question, "option_order": order, "identity": identity, "set": set_hash})
                except (ValueError, KeyError, TypeError):
                    continue
                if old == record.get("question_hash"):
                    record["binding"] = binding(question, record.get("scope", {}))
                    record["replayable"] = not question.get("replay_requires")
                    record.pop("transfer_digest", None)  # made with the old, looser feature rules
                    bound.append(qid)
                    break
        if asked and not request.get("capture_state", False):
            request["questions"] = {qid: {"type": question.get("type"), "digest_only": digest(question)}
                                    for qid, question in asked.items()}
        identity_digest = digest(identity)
        self.db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (identity_digest, canonical(identity)))
        answers = {qid: {key: answer[key] for key in ("answer", "policy", "source", "top_probability", "p_base") if key in answer}
                   for qid, answer in (response.get("answers") or {}).items()}
        self.db.execute("UPDATE decisions SET request_json=?,identity_json=?,response_json=?,records_json=? WHERE id=?",
                        (canonical(request), canonical({"digest": identity_digest}), canonical({"answers": answers}),
                         canonical(records), row["id"]))
        return bound
