"""The LAYA service Neyvia starts: the small CPU model, and the larger transformer when one is configured.

Browser questions always use the small model. Neyvia's own learned questions accept only what was taught and
verified; a model estimate is handed up whatever its confidence.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from .laya_models import TOOLS, system1

LEARNED = "neyvia.learned"
IN_USE = 75  # exit code: another LAYA service has this memory file


@lru_cache(maxsize=1)
def build() -> str:
    """Names the service code and the question sets of this Neyvia, the same on Windows and on a Mac. Ask early: an
    update can replace the files while the program still runs with the old ones."""
    said = hashlib.sha256()
    for file in [Path(__file__), *sorted((TOOLS / "laya_system1").glob("*.py")), *sorted((TOOLS / "question_sets").glob("*.json"))]:
        said.update(file.name.encode() + b"\0" + file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return said.hexdigest()[:16]


def hold(database, wait=3.0):
    """Keep the memory file for this process alone: of two services on one file, each goes on giving answers the other
    knows are wrong. Returns the open lock, which ends with the process, or None while another service has it.
    ``wait``: a service that is just being replaced needs a moment to end."""
    Path(database).parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(str(database) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + wait
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except (BlockingIOError, PermissionError):  # held; Windows reports it as "permission denied"
            if time.monotonic() > end:
                os.close(lock)
                return None
            time.sleep(.1)
        except OSError:
            return lock  # some network folders know no locks; LAYA still works there


def build_engine(runtime, small, database, question_sets, capacity, notices=()):
    Engine = system1("service").Engine

    class AppEngine(Engine):
        def decide(self, request, use_memory=True):
            asked_set = str(request.get("set") or "")
            learned = asked_set.split("@")[0] == LEARNED
            browser = request.get("client") == "t20-laya-hook" and (asked_set in ("", "neyvia.cl-state@1") or learned) \
                or learned and request.get("questions") == ["page_done"]
            # Browser estimates are calibrated for the unchanged model, never for a taught answer.
            return super().decide(request, use_memory=use_memory and (request.get("client") != "t20-laya-hook" or learned),
                                  runtime=small if browser else runtime)

        @staticmethod
        def policy(question, best, probability, original, metadata):
            if question.get("adoption") == "shadow" and metadata["source"] == "laya":
                return "escalate", "not_taught_yet"
            return Engine.policy(question, best, probability, original, metadata)

        def health(self):
            return {**super().health(), "identity": runtime.identity, "browser_identity": small.identity, "build": build()}

    engine = AppEngine(runtime, database, question_sets, capacity)
    engine.notices.extend(notices)
    return engine


def main(argv=None):
    parent = os.getppid()  # before anything slow: when Neyvia ends while the model loads, this service must end too
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", type=Path, required=True, help="folder of the small model")
    parser.add_argument("--candidate", default="", help="name of the model inside that folder")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--question-sets", default=str(TOOLS / "question_sets"))
    parser.add_argument("--memory-capacity", type=int, default=4096)
    parser.add_argument("--model", type=Path, help="folder of the larger transformer (needs torch)")
    parser.add_argument("--device", choices=("cpu", "cuda", "mps"), default="cpu")
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--parent", type=int, default=0, help="process id of the program that starts this service")
    args = parser.parse_args(argv)
    if os.name != "nt":  # Windows uses a job object to end the service with Neyvia
        if parent == 1 and args.parent > 1:
            return  # it was gone before this service could look
        os.umask(0o077)  # what was taught here is for this person only
    if hold(args.database) is None:
        print("Another LAYA service already uses " + args.database, flush=True)
        sys.exit(IN_USE)
    build()
    service = system1("service")
    small = system1("small").SmallModel(args.project, args.candidate or None)
    runtime, notices = small, []
    if args.model:
        try:
            runtime = system1("runtime").Runtime(args.model, device=args.device, calibration=args.calibration)
        except Exception as exc:
            # The small model still answers; say why the larger one does not.
            notices.append(f"The larger LAYA model did not load ({type(exc).__name__}: {exc}); the small one answers.")
    engine = build_engine(runtime, small, args.database, args.question_sets, args.memory_capacity, notices)
    server = service.create_server(engine, port=args.port)
    service.stop_with_parent(server, parent)
    print(json.dumps({"listening": args.port, "identity": runtime.identity, "browser_identity": small.identity,
                      "notices": engine.notices}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.close()


if __name__ == "__main__":
    main()
