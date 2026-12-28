"""Local System One HTTP service. Frozen model predictions plus reversible memory."""
from __future__ import annotations

import argparse
import copy
import hashlib
import hmac
import json
import math
import os
import socket
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .contracts import QuestionSets, canonical, digest, labels, native_answer, probabilities
from .memory import Memory, binding, make_record

GATE = 0.95          # a question that names no threshold of its own is held to this one
MAX_QUESTIONS = 32
MAX_OPTIONS = 256    # for one question; the time of an answer grows with them, not only with the text
MAX_CHARACTERS = 1_000_000
MAX_SCOPE = 20_000   # the scope is kept with every decision
MAX_CONNECTIONS = 64
REQUEST_FIELDS = {"state", "questions", "set", "scope", "client", "memory", "base_cache", "capture_state", "deadline_ms"}


class Engine:
    def __init__(self, runtime, database, question_sets=None, memory_capacity=4096):
        self.runtime = runtime
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.sets = QuestionSets(question_sets)
        self.notices = []
        self.memory = Memory(database, capacity=memory_capacity)
        for spec in self.memory.registered_sets():
            try:
                self.sets.register(spec)
            except ValueError as exc:
                # The set that ships with Neyvia wins; a stored copy must not stop LAYA from starting.
                self.notices.append(f"Ignored a stored copy of {spec.get('id')}@{spec.get('version')}: {exc}")
        self.retire_unasked()
        self.lock = threading.RLock()  # the memory and the question sets
        self.models = {}  # runtime -> its lock and cache: a slow model holds back neither what was taught nor another model
        self.closing = threading.Event()  # nobody waits for the open questions any more
        self.timings, self.timing_lock = deque(maxlen=10000), threading.Lock()
        self.started_at = time.time()

    def retire_unasked(self):
        """Lessons about a shipped question that was reworded can never be used again; say so instead of counting them."""
        asked = {}

        def alive(row):
            if row.get("set", "ad-hoc") == "ad-hoc":
                return True
            scope = canonical(row["scope"])
            if scope not in asked:
                asked[scope] = {binding(question, row["scope"]) for entry in self.sets.sets.values()
                                for question in entry["spec"]["questions"].values()}
            return row["binding"] in asked[scope]
        gone = {row["outcome_id"] for row in self.memory.rows() if not alive(row)}
        if gone:
            self.memory.publish(self.memory.active - gone, "retired: the question changed")
            self.notices.append(f"{len(gone)} lessons belong to questions LAYA no longer asks and were retired.")

    @staticmethod
    def check(questions, deadline_ms=None):
        """Refuse before any work what would only fail, or take very long, in the middle of it."""
        def number(value):
            return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e15
        if deadline_ms is not None and not number(deadline_ms):
            raise ValueError("deadline_ms must be a number of milliseconds")
        for question in questions.values():
            if len(labels(question)) > MAX_OPTIONS:
                raise ValueError(f"one question may have at most {MAX_OPTIONS} options")
            thresholds = question.get("thresholds", {})
            if not isinstance(thresholds, dict) or not number(thresholds.get("answer", GATE)):
                raise ValueError('thresholds must be an object with a number as "answer"')

    def predict(self, runtime, base_cache, state, questions, cache=True):
        viewed = {qid: {key: state.get(key) for key in question["view"]}
                  if question.get("view") and isinstance(state, dict) else state
                  for qid, question in questions.items()}
        key = digest([runtime.identity, questions, viewed,
                      {qid: labels(question) for qid, question in questions.items()}])
        if cache and key in base_cache:
            base_cache.move_to_end(key)
            response = copy.deepcopy(base_cache[key])
            response["runtime"] = {"execution": "exact_base_cache", "total_ms": 0.0, "cut": response["runtime"]["cut"]}
            response["usage"] = {"input_tokens": 0, "output_tokens": 0}
            return response
        response = runtime.predict(state, questions)
        if cache:
            base_cache[key] = copy.deepcopy(response)
            if len(base_cache) > 500:
                base_cache.popitem(last=False)
        return response

    @staticmethod
    def policy(question, best, probability, original, metadata):
        """Whether this answer may be used. The reason is a stable word the caller can show."""
        if metadata["conflict"]:
            return "escalate", "lessons_disagree"
        if metadata["source"] == "laya":
            # A model estimate counts only where its confidence was measured on held-out cases, on the whole evidence.
            # The cut comes first: a caller with its own calibration may still use an "uncalibrated_estimate".
            if original.get("cut"):
                return "escalate", "evidence_was_cut"
            if not original.get("calibrated"):
                return "escalate", "uncalibrated_estimate"
        if probability < question.get("thresholds", {}).get("answer", GATE):
            return "escalate", "below_gate"
        stakes = question.get("stakes", {})
        if isinstance(stakes, dict):
            stakes = stakes.get(best, stakes.get("default", "reversible_cheap"))
        if stakes == "irreversible":
            return "ask", "belongs_to_the_person"
        return ("answer+postcheck" if stakes == "reversible_costly" else "answer"), ""

    def decide(self, request, use_memory=True, runtime=None):
        """``runtime``: the model to ask, when it is not the engine's own."""
        started = time.perf_counter()
        runtime = runtime or self.runtime
        if "state" not in request:
            raise ValueError("state is required")
        request = {key: value for key, value in request.items() if key in REQUEST_FIELDS}
        scope = request.get("scope", {})
        if not isinstance(scope, dict):
            raise ValueError("scope must be an object")
        if len(canonical(scope)) > MAX_SCOPE:
            raise ValueError(f"scope may have at most {MAX_SCOPE:,} characters")
        asked = request.get("questions")
        if isinstance(asked, (dict, list)) and len(asked) > MAX_QUESTIONS:
            raise ValueError(f"one request may ask at most {MAX_QUESTIONS} questions")
        if len(canonical(request)) > MAX_CHARACTERS:
            raise ValueError("this request is too long for the small model")
        with self.lock:
            questions, set_hash = self.sets.resolve(request)
        self.check(questions, request.get("deadline_ms"))
        records = {qid: {**make_record(question, request["state"], scope, set_hash), "set": request.get("set", "ad-hoc")}
                   for qid, question in questions.items()}
        with self.lock:
            self.memory.refresh()
            open_questions = {qid: question for qid, question in questions.items()
                              if not (use_memory and self.memory.replays(records[qid]))}
        response = {"answers": {}, "runtime": {"execution": "memory", "total_ms": 0.0, "cut": False},
                    "usage": {"input_tokens": 0, "output_tokens": 0}}
        if open_questions:
            # An identical frozen question/view can reuse its base distribution;
            # benchmark routes always run actual inference with this cache off.
            model_lock, base_cache = self.models.setdefault(id(runtime), (threading.Lock(), OrderedDict()))
            with model_lock:
                self.still_open()
                response = self.predict(runtime, base_cache, request["state"], open_questions,
                                        cache=request.get("base_cache", False) and use_memory)
        with self.lock:
            self.still_open()
            self.memory.refresh()
            generation = self.memory.generation
            for qid, question in questions.items():
                record = records[qid]
                original = response["answers"].get(qid, {})
                # Without a model answer the options count alike; a lesson undone in this moment then hands the question up.
                base = probabilities(original, question) if original else dict.fromkeys(record["labels"], 1 / len(record["labels"]))
                probs, metadata = self.memory.apply(record, base) if use_memory else (
                    base.copy(), {"source": "laya", "evidence": [], "conflict": False,
                                  "confidence_kind": "base_model", "novelty": 1.0})
                best = max(probs, key=probs.get)
                policy, reason = self.policy(question, best, probs[best], original, metadata)
                entropy = -sum(p * math.log(p) for p in probs.values() if p > 0)
                native_confidence = max(probs.values()) if question["type"] == "noul" else (
                    1.0 - entropy / math.log(len(probs)))
                response["answers"][qid] = {**original, **native_answer(question, probs), "p": probs,
                    "p_base": base if original else None, "answer": best, "policy": policy, "policy_reason": reason, **metadata,
                    "question_hash": record["question_hash"],
                    "base_confidence": original.get("confidence"),
                    "confidence": native_confidence,
                    "native_confidence_definition": "top_probability" if question["type"] == "noul"
                        else "one_minus_normalized_entropy",
                    "top_probability": probs[best]}
            response.update(generation=generation, identity=runtime.identity,
                            set_hash=set_hash, memory_enabled=use_memory)
            try:
                response["decision_id"] = self.memory.log(request, runtime.identity, response, records)
                response["durable"] = True
            except sqlite3.OperationalError as exc:
                # A full or locked disk stops the notes, not the answer. Without a decision_id it cannot be taught.
                response.update(decision_id=None, durable=False)
                self.memory.notice = f"LAYA cannot write to its memory file ({exc}). It answers, but learns nothing until that is solved."
        elapsed = (time.perf_counter() - started) * 1000
        response["latency_ms"] = {"total": elapsed, "model": response.get("runtime", {}).get("total_ms")}
        if request.get("deadline_ms") is not None:
            response["deadline_missed"] = elapsed > float(request["deadline_ms"])
        with self.timing_lock:
            self.timings.append(elapsed)
        return response

    def health(self):
        """Never waits for a running decision: every value here is read as it stands."""
        with self.timing_lock:
            timings = sorted(self.timings)
        return {"status": "ready", "service": "neyvia-laya", "identity": self.runtime.identity,
                "generation": self.memory.generation, "uptime_s": time.time() - self.started_at,
                "requests_measured": len(timings), "latency_ms": {
                    "p50": timings[len(timings) // 2] if timings else None,
                    "p95": timings[int(len(timings) * .95)] if timings else None},
                "weights_frozen": True, "execution_authority": "advisory_only",
                "memory_capacity": self.memory.capacity, "active_outcomes": len(self.memory.active),
                "notices": [*self.notices, *([self.memory.notice] if self.memory.notice else [])]}

    def still_open(self):
        if self.closing.is_set():
            raise ConnectionAbortedError("LAYA is closing")

    def close(self):
        self.closing.set()
        with self.lock:
            self.memory.close()


def proof(token, nonce):
    """Shows that a service was started by this workspace, without sending the token itself."""
    return hmac.new(token.encode(), str(nonce).encode(), hashlib.sha256).hexdigest()


def create_server(engine, host="127.0.0.1", port=8796, token=None):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("System One service only binds loopback")
    if port == 47881:
        raise ValueError("port 47881 is reserved and forbidden")
    token = os.environ.get("NEYVIA_LAYA_TOKEN", "") if token is None else token

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 20  # a client that stops talking or reading gives its thread back

        def log_message(self, *_):
            # Do not emit request state or correction evidence into console logs.
            pass

        def send_json(self, status, value):
            payload = canonical(value).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                self.close_connection = True  # the caller left; nothing to report

        def from_a_page(self):
            """A web page can reach a loopback port. It always sends Origin, or a host name that is not loopback."""
            try:
                name = urlsplit("//" + self.headers.get("Host", "")).hostname
            except ValueError:
                return True
            return self.headers.get("Origin") is not None or name not in ("127.0.0.1", "localhost", "::1")

        def is_owner(self):
            """Reading and changing what was taught needs the key this service was started with. Asking does not."""
            return not token or hmac.compare_digest(self.headers.get("X-LAYA-Key", "").encode(), token.encode())

        def answer(self, work):
            """Compute first, write after: a slow reader never holds the model."""
            if self.from_a_page():
                self.close_connection = True
                self.send_json(403, {"error": "LAYA answers programs on this computer, not web pages"})
                return
            try:
                status, result = work()
            except (ConnectionError, TimeoutError):
                self.close_connection = True  # the caller left in the middle of its request
                return
            except RecursionError:
                status, result = 400, {"error": "this request is nested too deeply", "fallback": False}
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                status, result = 400, {"error": str(exc), "fallback": False}
            except Exception as exc:
                import traceback
                traceback.print_exc()
                status, result = 500, {"error": type(exc).__name__ + ": " + str(exc), "fallback": False}
            self.send_json(status, result)
            self.server.rests(self.connection)

        def setup(self):
            super().setup()
            self.server.rests(self.connection)

        def do_GET(self):
            self.server.works(self.connection)
            self.answer(self.read)

        def do_POST(self):
            self.answer(self.write)

        def read(self):
            route = urlsplit(self.path)
            query = parse_qs(route.query)
            if route.path == "/v1/health":
                result = engine.health()
                if token and "nonce" in query:
                    result["proof"] = proof(token, query["nonce"][0])
                return 200, result
            if not self.is_owner():
                return 403, {"error": "LAYA's memory is only open to the program that started it"}
            with engine.lock:
                engine.memory.refresh()
                if route.path == "/v1/question-sets":
                    return 200, dict(engine.sets.sets)
                if route.path == "/v1/generations":
                    return 200, {"current": engine.memory.generation, "generations": engine.memory.generations()}
                if route.path == "/v1/memory":
                    rows = engine.memory.rows()
                    if "set" in query:
                        rows = [row for row in rows if row.get("set") == query["set"][0]]
                    if "scope" in query:
                        scope = json.loads(query["scope"][0])
                        rows = [row for row in rows if row["scope"] == scope]
                    return 200, {"generation": engine.memory.generation, "rows": rows}
            return 404, {"error": "unknown route"}

        def write(self):
            said = self.headers.get("Content-Length", "0")
            if not (said.isascii() and said.isdigit() and len(said) < 20):
                self.close_connection = True  # where this body ends, and the next request begins, is unknown
                return 400, {"error": "Content-Length must be a number", "fallback": False}
            length = int(said)
            # A memory bound for an interactive local service; the caller can
            # split large state views instead of exhausting the resident model.
            if length <= 0 or length > 8 * 1024 * 1024:
                self.close_connection = True
                return 413, {"error": "JSON body must be between 1 byte and 8 MiB"}
            if self.headers.get_content_type() != "application/json":
                self.close_connection = True
                return 415, {"error": "send application/json"}
            body = self.rfile.read(length)
            self.server.works(self.connection)
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("request must be a JSON object")
            path = urlsplit(self.path).path
            if path in ("/ai/run", "/v1/systemone", "/v1/decide"):
                own = payload.get("questions") if not payload.get("set") else None
                if isinstance(own, dict) and any(isinstance(question, dict) and "transfer_features" in question for question in own.values()) \
                        and not self.is_owner():
                    return 403, {"error": "patterns for learning are only taken from the program that started LAYA"}
                # Public benchmark calls are memory-disabled by default.
                return 200, engine.decide(payload, use_memory=(path == "/v1/decide" and payload.get("memory", True)))
            if not self.is_owner():
                return 403, {"error": "LAYA only learns from the program that started it"}
            for name in ("decision_id", "outcome_id"):
                if not isinstance(payload.get(name, ""), str):
                    raise ValueError(name + " must be text")
            with engine.lock:
                engine.memory.refresh()
                if path == "/v1/outcome":
                    return 200, engine.memory.outcome(payload)
                if path == "/v1/revoke":
                    return 200, engine.memory.revoke(payload["outcome_id"])
                if path == "/v1/forget":
                    if payload.get("everything") is not True:
                        raise ValueError("forgetting everything needs {\"everything\": true}")
                    return 200, engine.memory.forget()
                if path == "/v1/generations/rollback":
                    return 200, engine.memory.rollback(int(payload["generation"]))
                if path == "/v1/question-sets":
                    result = engine.sets.register(payload)
                    engine.memory.register_set(payload, result)
                    return 200, result
            return 404, {"error": "unknown route"}

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = os.name != "nt"  # on Windows this would let two services share a port

        def __init__(self, *args):
            self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
            self.resting, self.resting_lock = OrderedDict(), threading.Lock()  # open connections nobody computes for
            super().__init__(*args)

        def shutdown(self):
            engine.closing.set()  # a question that still waits for the model is not started any more
            super().shutdown()

        def rests(self, connection):
            with self.resting_lock:
                self.resting[connection] = None
                self.resting.move_to_end(connection)

        def works(self, connection):
            with self.resting_lock:
                self.resting.pop(connection, None)

        def process_request(self, request, client_address):
            if not self.slots.acquire(blocking=False):
                # A program that only holds connections open must not keep the others, or the health check, out.
                with self.resting_lock:
                    oldest = self.resting.popitem(last=False)[0] if self.resting else None
                if oldest is not None:
                    try:
                        if os.name == "nt":  # here shutdown() leaves its thread waiting in the read; closing wakes it
                            socket.close(oldest.detach())
                        else:
                            oldest.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass  # it just ended by itself
                if not self.slots.acquire(timeout=1):
                    self.shutdown_request(request)  # all of them are at work; the next one may get in
                    return
            try:
                super().process_request(request, client_address)
            except Exception:
                self.slots.release()
                raise

        def handle_error(self, request, client_address):
            import sys
            if request.fileno() != -1 and not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):  # -1: closed above
                super().handle_error(request, client_address)

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self.works(request)
                self.slots.release()

    return Server((host, port), Handler)


def stop_with_parent(server, parent=None, every=2.0):
    """End the service when the program that started it is gone, so no old copy keeps the port.

    Read ``os.getppid()`` before the models load and pass it: a program that ends during the load is noticed too."""
    parent = os.getppid() if parent is None else parent

    def watch():
        while os.getppid() == parent:
            time.sleep(every)
        server.shutdown()
    if os.name != "nt" and parent > 1:  # Windows uses a job object for this
        threading.Thread(target=watch, name="laya-parent-watch", daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", choices=("cpu", "cuda", "mps"), default="cpu")
    parser.add_argument("--port", type=int, default=8796)
    parser.add_argument("--database", default="evidence/system2.sqlite")
    parser.add_argument("--question-sets", default="question_sets")
    parser.add_argument("--calibration")
    parser.add_argument("--encoding", choices=("reference", "prepared"), default="prepared")
    parser.add_argument("--max-len", type=int)
    parser.add_argument("--memory-capacity", type=int, default=4096)
    parser.add_argument("--architecture", choices=("transformer", "small"), default="transformer")
    args = parser.parse_args()
    Path(args.database).parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    if args.architecture == "small":
        if args.device != "cpu" or args.calibration:
            raise ValueError("the small model runs on the CPU and carries its own record")
        from .small import SmallModel
        runtime = SmallModel(args.model)
    else:
        from .runtime import Runtime
        runtime = Runtime(args.model, device=args.device, calibration=args.calibration,
                          encoding=args.encoding, max_len=args.max_len)
    engine = Engine(runtime, args.database, args.question_sets, args.memory_capacity)
    server = create_server(engine, port=args.port)
    print(canonical({"listening": f"http://127.0.0.1:{args.port}",
                     "cold_start_ms": (time.perf_counter() - started) * 1000,
                     "identity": runtime.identity}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.close()


if __name__ == "__main__":
    main()
