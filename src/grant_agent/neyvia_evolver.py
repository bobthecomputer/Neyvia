"""Workspace-scoped observation boundary for the frozen Evolver engine.

The application and model read the same persisted state. No endpoint accepts
judges, panel contents, scoring rules, or a public-release destination.
"""
from __future__ import annotations

from .subprocess_utils import hidden_windows_subprocess_kwargs

from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

from .state_recovery import in_order

COMMANDS = frozenset({"evolver_state_command", "evolver_lineage_command", "evolver_receipt_command", "evolver_genome_command", "evolver_run_command", "evolver_job_command", "evolver_cancel_command", "evolver_cycle_command", "evolver_cycle_status_command", "evolver_artifact_command", "evolver_apply_command"})
MUTATING_TOOLS = frozenset({"evolver.run", "evolver.cancel", "evolver.cycle", "evolver.apply", "evolver.cycle_status"})
MUTATING_COMMANDS = frozenset("evolver_" + name.split(".", 1)[1] + "_command" for name in MUTATING_TOOLS)
RUN_DOMAINS = ("manual_compression", "cl_skill", "manual_compression_v2", "cl_skill_v2", "cl_skill_v3", "paul_intent", "manual_json_local_v1")
DOMAINS = (*RUN_DOMAINS, "laya_cpu_r4")
DEFINITIONS = [
    ("evolver.state", "Read per-domain incumbents, trial counts, frozen judge locks, Pareto front and lineage. Does not train or publish.",
     {"domain": {"type": "string"}}, []),
    ("evolver.lineage", "Read candidate ancestry and measured trial outcomes from the selected Evolver domain.",
     {"domain": {"type": "string"}}, ["domain"]),
    ("evolver.receipt", "Read an actual paired evaluation receipt, including discovery and fresh reconfirmation.",
     {"domain": {"type": "string"}, "trial": {"type": "integer", "minimum": 1}}, ["domain", "trial"]),
    ("evolver.run", "Start a bounded frozen evolution job. manual_json_local_v1 performs real lossless manual compression locally; the other domains use GPT-6 Luna. Reuse requestId on retries; changes only workspace incumbent.",
     {"domain": {"type": "string", "enum": list(RUN_DOMAINS)}, "requestId": {"type": "string", "minLength": 1}, "maxTrials": {"type": "integer", "minimum": 1, "maximum": 2}}, ["domain", "requestId"]),
    ("evolver.job", "Read persisted evolution job status after a backend restart.",
     {"requestId": {"type": "string", "minLength": 1}}, ["requestId"]),
    ("evolver.cancel", "Stop an evolution job that is queued or running: its worker and the trial it runs end now, the trial is recorded as interrupted "
     "(its spent budget stays counted, except in manual_json_local_v1 and cl_skill_v3, whose one fixed text can be tried again; nothing it half-measured is kept) and the current version stays. A finished job is refused.",
     {"requestId": {"type": "string", "minLength": 1}}, ["requestId"]),
    ("evolver.genome", "Read the exact stored instruction document for a domain's lineage member; hash checked before returning.",
     {"domain": {"type": "string"}, "genome": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}, ["domain", "genome"]),
    ("evolver.cycle", "Run existing frozen instruction evolution, preserve retain/reject evidence and package private usable artifacts. No weight training, installed skill or public promotion.",
     {"domain": {"type": "string", "enum": list(RUN_DOMAINS)}, "requestId": {"type": "string", "minLength": 1}, "maxTrials": {"type": "integer", "minimum": 1, "maximum": 2}}, ["domain", "requestId"]),
    ("evolver.cycle_status", "Inspect a persisted RSI cycle and finalize its evidence-linked private artifact after the existing job ends.",
     {"requestId": {"type": "string", "minLength": 1}}, ["requestId"]),
    ("evolver.artifact", "Read hash-checked private selected instructions and evaluation/tool/application artifact references; never publish or install.",
     {"requestId": {"type": "string", "minLength": 1}}, ["requestId"]),
    ("evolver.apply", "Apply a retained lossless manual recipe to an actual manual, verify exact JSON and executable CL roundtrip, and write private outputs only.",
     {"requestId": {"type": "string", "minLength": 1}, "source": {"type": "string", "minLength": 1}, "outputId": {"type": "string", "minLength": 1, "maxLength": 120}}, ["requestId", "source", "outputId"]),
]


@in_order(lambda root: (Path(root).resolve() / ".neyvia" / "evolver-jobs" / "jobs.sqlite3", root),
          "The list of Neyvia's own improvement runs was damaged. What could still be read is kept.")
@contextmanager
def _jobs(root):
    directory = Path(root).resolve() / ".neyvia" / "evolver-jobs"
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "jobs.sqlite3", timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, domain TEXT, payload TEXT, state TEXT, pid INTEGER, created REAL, finished REAL, error TEXT)")
        if "workerStarted" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
            try:
                db.execute("ALTER TABLE jobs ADD COLUMN workerStarted REAL")
            except sqlite3.OperationalError as exc:  # another process added it a moment ago
                if "duplicate column" not in str(exc):
                    raise
        with db:
            yield db, directory
    finally:
        db.close()


def _request_id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("requestId must be nonempty text of at most 200 characters")
    return value


CUT_OFF = ("This run was cut off: Neyvia, this computer or the run itself stopped before it was finished. "
           "A try that had begun is kept as interrupted. Start a new run to try again")
# These recipes try one text that never changes, and the engine tries a text only once: an interrupted try would be the last.
ONE_TEXT = frozenset({"manual_json_local_v1", "cl_skill_v3"})
ACTIVE = "SELECT * FROM jobs WHERE state IN ('queued','running')"


def _output(directory, request_id):
    return directory / (hashlib.sha256(request_id.encode()).hexdigest() + ".result.json")


def _worker_alive(row):
    """Whether the worker of this run is still there. After a restart another program can have its number, so the start
    time has to be the same one too; a run from before that was recorded goes by the worker's command line."""
    if not row["pid"]:  # just being started; a start that was cut off never gets a number
        return abs(time.time() - row["created"]) < 60
    from .chat_run_control import process_started_at
    began = process_started_at(row["pid"])
    if began is None:
        return False
    if began and row["workerStarted"]:
        return abs(began - row["workerStarted"]) < 2
    return _worker_process(row["pid"]) is not None


def _runners(path):
    """The evaluations that were given this path. One can outlive its worker for a while, and is known by the result file
    it writes; asked with the folder instead, this also finds one that was started from a terminal."""
    import psutil
    found = []
    for process in psutil.process_iter():
        try:
            command = process.cmdline()
        except (psutil.Error, OSError, SystemError):  # SystemError: psutil on a Mac, for a program that is just ending
            continue
        if str(path) in command and any("run_t13_evolution" in part for part in command):
            found.append(process)
    return found


_RECEIPT = re.compile(r"raw receipt (.+)\.stdout\.jsonl")
# The number stands alone: ids of chats and times of a log hold those three digits too.
_LOGIN = re.compile(r"(?<![\w.-])401(?![\w-])|unauthori[sz]ed|not logged in|not signed in|codex login", re.I)
UNKNOWN_END = "This run stopped before it had a result, and the current version stays. Start it again; if it stops again, the reason is in its log."


def _reported(said, complaints):
    """The lines in which Codex itself says what went wrong. Its answer, a command it ran or a tool server of its own may
    well speak of a login; those do not count."""
    for line in said.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        item = row.get("item") if isinstance(row, dict) else None
        if isinstance(row, dict) and (row.get("type") in ("error", "turn.failed") or isinstance(item, dict) and item.get("type") == "error"):
            yield line
    yield from complaints.splitlines()


def _why(root, error):
    """Why a run ended without a result, in one sentence the person can act on. The model's own answer lies next to the
    receipt the error names; without one, only a sentence of Neyvia's own is passed on."""
    from .failure_words import shown_as_written, without_private
    error = str(error or "").strip()
    kept = _RECEIPT.search(error)
    if kept:
        texts, stem = ["", ""], Path(kept[1])
        if stem.parent == Path(root).resolve() / ".neyvia" / "evolver-model-runs":
            for at, path in enumerate((Path(f"{stem}.stdout.jsonl"), Path(f"{stem}.stderr.txt"))):
                try:
                    with path.open(encoding="utf-8", errors="replace") as stream:
                        texts[at] = stream.read(200_000)
                except OSError:
                    pass
        if '"turn.completed"' not in texts[0] and any(_LOGIN.search(line) and "mcp" not in line.lower() for line in _reported(*texts)):
            return "Codex is not signed in on this computer. Sign in to it in Settings, Connections, then start this run again."
        return "Codex gave no answer this run could use, so the current version stays. Check Codex in Settings, Connections, then start this run again."
    if "Luna timeout" in error:
        return "Codex took longer than four minutes to answer, so this run stopped and the current version stays. Start it again later."
    return error if shown_as_written(error) and without_private(error) == error else UNKNOWN_END


def _last_error(logfile):
    """What the runner itself said went wrong: the last line of its log, when it is one."""
    try:
        with logfile.open("rb") as stream:
            stream.seek(max(0, logfile.stat().st_size - 20_000))
            lines = stream.read().decode("utf-8", "replace").splitlines()
        for line in reversed(lines):
            if line.startswith('{"state": "blocked"'):
                return json.loads(line).get("error")
    except (OSError, ValueError):
        pass
    return None


def _outcome(root, output):
    """What a run that wrote its result in full came to: (state, error)."""
    summary = json.loads(output.read_text(encoding="utf-8"))
    blocked = [trial for domain in summary["domains"].values() for trial in domain["trials"] if trial["state"] == "blocked"]
    return ("failed", _why(root, blocked[0].get("error"))) if blocked else ("completed", None)


def _free_domain(root, domain):
    """Close the trial an interrupted run left open, or no later run could try anything in this domain. True when done.
    Where the recipe has one text, the version with that trial is set aside as it is and a new one opens (as after an update)."""
    store = _store(root)
    if not store.is_file():
        return None
    from .evolver_core import EvolverEngine
    try:
        engine = EvolverEngine(store)
        now = engine.recover_interrupted(domain)["domains"]
        if domain in ONE_TEXT and any(str(trial.get("error")).startswith("Interrupted evaluator") for trial in now[0]["receipts"]):
            old, spec = engine._domain(domain)
            with engine._db() as db:
                db.execute("BEGIN IMMEDIATE")
                engine._renew(db, old, spec, True)
                db.execute("DELETE FROM panel_use WHERE domain=?", (domain,))  # nothing is learned from a panel: the text is fixed
        return bool(now)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:  # judges that changed with an update: the next run opens a new version
        return "Not recorded: " + str(exc)[:200]


def _settle(root, db, directory):
    """Close every run whose programs are gone, and return the rows that really are still going. While one program of a run
    lives, the run counts as going, so there are never two at once. The write lock keeps a new run out until this is done."""
    rows = db.execute(ACTIVE).fetchall()
    if all(_worker_alive(row) for row in rows):
        return rows
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    going = []
    for row in db.execute(ACTIVE).fetchall():
        output = _output(directory, row["id"])
        if _worker_alive(row) or _runners(output):
            going.append(row)
            continue
        try:  # only the worker was lost, after the evaluation had finished
            state_, error = _outcome(root, output) if json.loads(output.read_text(encoding="utf-8")).get("finished") else ("failed", CUT_OFF)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            state_, error = "failed", CUT_OFF
        _free_domain(root, row["domain"])
        db.execute("UPDATE jobs SET state=?,finished=?,error=? WHERE id=?", (state_, time.time(), error, row["id"]))
    return going


def active_jobs(root):
    """The runs that are really going, for every screen that lists or stops them. Creates nothing where none ever ran."""
    if not (Path(root).resolve() / ".neyvia" / "evolver-jobs" / "jobs.sqlite3").is_file():
        return []
    with _jobs(root) as (db, directory):
        return [{key: row[key] for key in ("id", "domain", "state", "created")} for row in _settle(root, db, directory)]


def unavailable(domain):
    """Why this recipe cannot run in this copy of Neyvia on this computer, or None. Asked before anything starts, so no
    model call is spent on a run whose result could never be judged."""
    from . import evolver_domains
    checker = "evolver-text-core.exe" if os.name == "nt" else "evolver-text-core"
    if not any((evolver_domains.REPO / folder / checker).is_file() for folder in ("bin", "rust/evolver-core/target/debug")):
        return ("The small program that checks every text is not built in this copy of Neyvia. Run "
                f"cargo build --manifest-path rust/evolver-core/Cargo.toml in {evolver_domains.REPO}, then start it again")
    if domain == "paul_intent" and not (evolver_domains.CONFIG / "paul_intent.panels.json").is_file():
        return "This recipe needs private test cases that are not part of this copy of Neyvia. Choose another one"
    if domain != "manual_json_local_v1" and not evolver_domains.codex_cli():
        return "This recipe asks a model through Codex, and Codex is not on this computer. Set it up in Settings, Connections, or run manual_json_local_v1, which needs no model"
    if domain.startswith("cl_skill"):
        try:
            evolver_domains.skill_tools()
        except evolver_domains.ModelFailure as exc:
            return str(exc)
    return None


def job(root, request_id):
    """One run as it is now: a run whose programs are gone is closed first."""
    _request_id(request_id)
    with _jobs(root) as (db, directory):
        _settle(root, db, directory)
    return _saved(root, request_id)


def _saved(root, request_id):
    request_id = _request_id(request_id)
    with _jobs(root) as (db, directory):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (request_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown evolution job")
    result = dict(row)
    result["payload"] = json.loads(result["payload"])
    output = _output(directory, request_id)
    if result["state"] in {"completed", "failed"} and output.is_file():
        try:
            result["result"] = json.loads(output.read_text(encoding="utf-8"))
        except ValueError:
            pass  # cut off while it was being written: the state and its reason still say what happened
    return {"ok": True, "job": result}


def _over_budget(root, domain, maximum):
    store = _store(root)
    if not store.is_file():
        return None
    from .evolver_core import EvolverEngine
    established = EvolverEngine(store).status(domain)["domains"]
    if established:
        current = established[0]
        # Judges that changed with the app: the runner sets this version aside and opens a new one (establish_domain).
        used = current["trials"] if current["frozen_lock"]["ok"] else 0
        if maximum > current["budget"]["max_trials"] - used:
            return "Requested trials exceed the frozen domain's remaining budget"
    return None


def start(root, args):
    if set(args) - {"domain", "requestId", "maxTrials"}:
        raise ValueError("Run accepts only domain, requestId and maxTrials; judges are frozen")
    domain = args.get("domain")
    if domain not in RUN_DOMAINS:
        raise ValueError("Choose a built-in frozen evolution domain")
    request_id = _request_id(args.get("requestId"))
    maximum = args.get("maxTrials", 1)
    if type(maximum) is not int or not 1 <= maximum <= 2:
        raise ValueError("maxTrials must be 1 or 2")
    payload = json.dumps({"domain": domain, "maxTrials": maximum}, sort_keys=True)
    with _jobs(root) as (db, _):
        prior = db.execute("SELECT payload FROM jobs WHERE id=?", (request_id,)).fetchone()
    if prior:
        if prior["payload"] != payload:
            raise ValueError("requestId was already used with different arguments")
        return {**job(root, request_id), "replayed": True}
    # The runner installs the canonical workspace network policy before CLI use.
    from .neyvia_settings import _state
    from .ui_command_bus import bus_for
    from .local_network_policy import install
    install(Path(root))
    with bus_for(Path(root)).connect() as settings_db:
        _, settings = _state(settings_db)
    if settings["localOnly"]:
        raise ValueError("This starts programs that could reach the internet, and Local-only is on. Turn off Keep everything on this PC in Settings, Privacy first.")
    reason = unavailable(domain)
    if reason:
        raise ValueError(reason + ". Nothing was started.")
    refusal = None
    with _jobs(root) as (db, directory):
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT payload FROM jobs WHERE id=?", (request_id,)).fetchone()
        if prior:
            if prior["payload"] != payload:
                raise ValueError("requestId was already used with different arguments")
            return {**_saved(root, request_id), "replayed": True}
        going = _settle(root, db, directory)
        if going:
            refusal = (f"Improve is already trying something ({going[0]['domain']}), and only one run goes at a time. Wait until it "
                       f"ends, or stop it (requestId {going[0]['id']}), then start again")
        elif _runners(Path(root).resolve()):  # its trial is open because it is going, not because it was cut off
            refusal = ("An evaluation is still going here that no run in Improve belongs to, for example one started from a terminal. "
                       "Wait until it ends, then start again")
        else:
            _free_domain(root, domain)
            refusal = _over_budget(root, domain, maximum)
        if not refusal:
            db.execute("INSERT INTO jobs(id,domain,payload,state,created) VALUES(?,?,?,'queued',?)", (request_id, domain, payload, time.time()))
    if refusal:  # only now, so that what was closed above stays closed
        raise ValueError(refusal)
    logfile = directory / (hashlib.sha256(request_id.encode()).hexdigest() + ".log")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    env.update(NEYVIA_TOOL_AUTO_UPDATE="0", NEYVIA_COORDINATOR_AUTOSTART="0", FLUXIO_WATCHDOG_AUTOSTART="0")
    try:
        with logfile.open("ab") as stream:
            child = subprocess.Popen([sys.executable, "-P", "-m", "grant_agent.neyvia_evolver", "--worker", str(Path(root).resolve()), request_id],
                                     stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        from .chat_run_control import process_started_at
        with _jobs(root) as (db, _):  # the worker writes its own number too, whichever of the two is first
            db.execute("UPDATE jobs SET pid=?,workerStarted=? WHERE id=? AND pid IS NULL", (child.pid, process_started_at(child.pid), request_id))
    except OSError as exc:
        with _jobs(root) as (db, _):
            db.execute("UPDATE jobs SET state='failed',finished=?,error=? WHERE id=?", (time.time(), str(exc), request_id))
        raise
    return _saved(root, request_id)


def _worker_process(pid):
    """The job's own worker process (this module's --worker child), never a process that later reused its PID."""
    if not pid:
        return None
    import psutil
    try:
        process = psutil.Process(int(pid))
        command = " ".join(process.cmdline())
    except (psutil.Error, OSError, ValueError):
        return None
    return process if "grant_agent.neyvia_evolver" in command and "--worker" in command else None


def cancel(root, request_id):
    """The owner's Stop: mark the job cancelled first (so the worker cannot overwrite it), end the worker and the
    runner it started, then record the interrupted trial so the domain is free for the next run. All of it under one
    write lock: a new run starts only once this one is gone, and a Stop that is itself cut off leaves the run as it was."""
    request_id = _request_id(request_id)
    stopped = []
    with _jobs(root) as (db, directory):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM jobs WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown evolution job")
        if row["state"] not in {"queued", "running"}:
            raise ValueError("This run already ended (" + row["state"] + "); there is nothing to stop")
        db.execute("UPDATE jobs SET state='cancelled',finished=?,error=? WHERE id=?", (time.time(), "Stopped by you; the current version stays", request_id))
        import psutil
        process = _worker_process(row["pid"]) if _worker_alive(row) else None
        family = []
        for own in [process] if process is not None else _runners(_output(directory, request_id)):
            try:
                family += [*own.children(recursive=True), own]
            except psutil.Error:
                family.append(own)
        for member in family:
            try:
                member.kill()
                stopped.append(member.pid)
            except psutil.Error:
                pass
        psutil.wait_procs(family, timeout=10)
        recovered = _free_domain(root, row["domain"])
    return {**_saved(root, request_id), "stopped": stopped, "trialRecorded": recovered}


def _worker(root, request_id):
    from .local_network_policy import install
    install(Path(root))
    from .chat_run_control import process_started_at
    row = _saved(root, request_id)["job"]
    with _jobs(root) as (db, directory):
        changed = db.execute("UPDATE jobs SET state='running',pid=?,workerStarted=? WHERE id=? AND state='queued'",
                             (os.getpid(), process_started_at(os.getpid()), request_id)).rowcount
    if changed != 1:
        raise ValueError("Job is no longer queued; refusing duplicate execution")
    output = _output(directory, request_id)
    runner = Path(__file__).resolve().parents[2] / "scripts/run_t13_evolution.py"
    try:
        logfile = directory / (hashlib.sha256(request_id.encode()).hexdigest() + ".log")
        # Hidden Windows children do not reliably inherit their parent's file
        # handles. Bind both streams explicitly so failed admission has evidence.
        with logfile.open("ab") as stream:
            # The authenticated adapter has already bound this workspace. The
            # installed runner's code/manuals live elsewhere; that is not its
            # writable scope. Never inherit a caller-supplied admission value.
            from .evolver_workspace import WORKSPACE_ENV
            env = {**os.environ, WORKSPACE_ENV: str(Path(root).resolve())}
            env.pop("NEYVIA_UI_STATE_ROOT", None)
            env.pop("NEYVIA_UI_BACKEND_URL", None)
            result = subprocess.run([sys.executable, str(runner), "--root", str(Path(root).resolve()), "--domain", row["domain"],
                                     "--max-trials", str(row["payload"]["maxTrials"]), "--output", str(output)], timeout=7200,
                                    stdout=stream, stderr=stream, check=False, env=env, **hidden_windows_subprocess_kwargs())
        state_, error = ("completed", None) if result.returncode == 0 and output.is_file() else ("failed", _why(root, _last_error(logfile)))
        if state_ == "completed":
            state_, error = _outcome(root, output)
    except Exception as exc:
        state_, error = "failed", _why(root, exc)
    if state_ == "failed":  # an evaluation that was ended from outside leaves its trial open
        _free_domain(root, row["domain"])
    with _jobs(root) as (db, _):  # a job the owner stopped stays cancelled
        db.execute("UPDATE jobs SET state=?,finished=?,error=? WHERE id=? AND state='running'", (state_, time.time(), error, request_id))


def _store(root, domain=None):
    if domain == "laya_cpu_r4":
        from .evolver_laya import store_path
        return store_path(root)
    return Path(root).resolve() / ".neyvia" / "evolver.sqlite3"


def state(root, domain=None):
    going = active_jobs(root)
    # Said for every recipe before one is started; a domain that never ran has no row of its own below.
    recipes = {name: unavailable(name) for name in RUN_DOMAINS if domain in (None, name)}
    more = {} if domain else {"activeJobs": going, "recipes": [{"id": name, "unavailable": reason} for name, reason in recipes.items()]}
    store = _store(root, domain)
    stores = [store] if domain else [store, _store(root, "laya_cpu_r4")]
    existing = [path for path in stores if path.is_file()]
    if not existing:
        if domain:
            raise ValueError("Unknown Evolver domain")
        return {"schema": "neyvia.evolver.state.v1", "ok": True, "domains": [], **more,
                "scope": "workspace incumbent only", "publicPromotion": False}
    from .evolver_core import EvolverEngine
    values = [EvolverEngine(path).status(domain) for path in existing]
    value = {**values[0], "domains": [row for result in values for row in result["domains"]]}
    if not domain:  # a version that was set aside stands under the one in use; its own id still reads it in full
        value["domains"] = [row for row in value["domains"] if row["id"].partition("@")[0] not in RUN_DOMAINS or "@" not in row["id"]]
    for row in value["domains"]:
        if row["id"] in RUN_DOMAINS:
            row["earlierVersions"] = EvolverEngine(_store(root, row["id"])).earlier(row["id"])
            if not row["frozen_lock"]["ok"]:
                row["opensNewVersion"] = True  # the next run may start: it opens one with today's judges
            row["unavailable"] = recipes[row["id"]]
    if len(values) > 1:
        value["stores"] = [str(path) for path in existing]
    if domain and not value["domains"]:
        raise ValueError("Unknown Evolver domain")
    from .learning_results import read
    value['learningResults'] = read(root, limit=20)
    return {"schema": "neyvia.evolver.state.v1", "ok": True, **value, **more,
            "scope": "workspace incumbent only", "publicPromotion": False}


def call(root, name, args):
    if name in {"evolver.cycle", "evolver.cycle_status", "evolver.artifact", "evolver.apply"}:
        from . import evolver_cycle
        if name == "evolver.cycle":
            return evolver_cycle.begin(root, args)
        expected = {"requestId", "source", "outputId"} if name == "evolver.apply" else {"requestId"}
        if set(args) != expected:
            raise ValueError("Unexpected RSI arguments")
        if name == "evolver.apply":
            return evolver_cycle.apply(root, args["requestId"], args["source"], args["outputId"])
        return (evolver_cycle.inspect if name == "evolver.cycle_status" else evolver_cycle.artifact)(root, args["requestId"])
    if name == "evolver.run":
        return start(root, args)
    if name == "evolver.cancel":
        if set(args) != {"requestId"}:
            raise ValueError("Stopping a run takes only its requestId")
        return cancel(root, args["requestId"])
    if name == "evolver.job":
        if set(args) != {"requestId"}:
            raise ValueError("Job observation requires only requestId")
        return job(root, args["requestId"])
    if name == "evolver.genome":
        if set(args) != {"domain", "genome"} or not all(isinstance(value, str) and value for value in args.values()):
            raise ValueError("Genome observation requires domain and genome ID")
        from .evolver_core import EvolverEngine
        engine = EvolverEngine(_store(root, args["domain"]))
        engine._domain(args["domain"])  # reading a text needs its own hash, not today's judges
        return {"ok": True, "domain": args["domain"], "id": args["genome"], "genome": engine._genome(args["domain"], args["genome"])}
    if set(args) - {"domain", "trial"}:
        raise ValueError("Evolver observation does not accept judge or panel edits")
    domain = args.get("domain")
    if domain is not None and (not isinstance(domain, str) or not domain.strip()):
        raise ValueError("domain must be a nonempty string")
    value = state(root, domain)
    if name == "evolver.state":
        return value
    if not domain:
        raise ValueError("domain is required")
    # Core status carries summaries plus immutable receipts; no alternate state.
    rows = value.get("domains", [])
    selected = next((row for row in rows if row.get("id") == domain), None)
    if selected is None:
        raise ValueError("Unknown Evolver domain")
    if name == "evolver.lineage":
        return {"ok": True, "domain": domain, "lineage": selected.get("lineage", []),
                "incumbent": selected.get("incumbent"), "trials": selected.get("trials", 0),
                "pareto_front": selected.get("pareto_front", [])}
    if name == "evolver.receipt":
        trial = args.get("trial")
        if isinstance(trial, bool) or not isinstance(trial, int) or trial < 1:
            raise ValueError("trial must be a positive integer")
        receipt = next((row for row in selected.get("receipts", []) if row.get("trial_number") == trial), None)
        if receipt is None:
            raise ValueError("Unknown Evolver trial")
        return {"ok": True, "domain": domain, "receipt": receipt}
    raise ValueError("Unknown Evolver operation")


def handle_command(root, command, payload):
    if command not in COMMANDS:
        raise ValueError("Unknown Evolver command")
    expected = payload.get("_expectedStateRoot")
    if expected and Path(expected).resolve() != Path(root).resolve():
        raise ValueError("Evolver belongs to a different workspace")
    args = {key: value for key, value in payload.items() if key != "_expectedStateRoot"}
    return call(root, "evolver." + command.removeprefix("evolver_").removesuffix("_command"), args)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--worker":
        raise SystemExit("Use --worker ROOT REQUEST_ID")
    _worker(Path(sys.argv[2]), sys.argv[3])
