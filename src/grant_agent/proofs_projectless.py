"""CL checks for private chat files, ordinary grouping and same-conversation promotion. No model is mocked as real."""
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from .connected_sessions.projectless import home, owns, availability

CONTRACTS = ("sessions.projectless.private-home", "sessions.projectless.grouping", "sessions.projectless.make-project", "sessions.projectless.preflight")


def self_check(scratch=None):
    from .contract_gate import wants
    cases = []
    with tempfile.TemporaryDirectory(prefix="no-project-", dir=scratch) as directory:
        root = Path(directory).resolve()
        paths = [home(root, app, "same-request") for app in ("neyvia", "codex", "claude-code", "opencode")]
        if wants(CONTRACTS[0]):
            assert len(set(paths)) == 4 and all(owns(root, path) for path in paths)
            assert paths[0] == home(root, "neyvia", "same-request")
            assert home(root, "neyvia", "another-request") not in paths
            assert not owns(root, root) and not owns(root, root / "unrelated-project")
            from .connected_sessions.broker import ConnectedBroker
            from .ui_command_bus import bus_for
            learner = object.__new__(ConnectedBroker)
            learner.root, learner._lock = root, threading.RLock()
            learner._publish_run_state = learner._persist = lambda _: None
            adopted = SimpleNamespace(data={"app": "codex", "workspaceRoot": paths[1]})
            sid = "external:codex:proof:projectless-start"
            learner._learn_session(adopted, sid)
            assert bus_for(root).get("sessions")[sid]["project"] is None
            assert paths[1] not in bus_for(root).get("projects", {})
            cases.append(_case(CONTRACTS[0], {"isolatedApps": 4, "stableRetry": True, "unrelatedProjectRejected": True,
                                            "adoptedWithoutFakeProject": True}))
        if wants(CONTRACTS[1]):
            repo = Path(__file__).resolve().parents[2]
            module = (repo / "web/src/neyvia/next/nxSidebarModel.js").as_uri()
            folders = (repo / "web/src/neyvia/next/nxNewChatFolders.js").as_uri()
            source = """import {placeSession, buildTree} from MODULE;
import {recentFolders} from FOLDERS;
import {recognitionStep} from RECOGNITION;
if(recognitionStep({progressReported:false},null)!=='')throw Error('Missing activity crashed agent overview');
const path='C:/Users/user/Neyvia/.neyvia/chats/'+'a'.repeat(24);
const row={id:'quiet',app:'codex',title:'Pocket notes',cwd:path,git_branch:'main',background:false,status:'idle'};
if(placeSession(row).group!=='nofolder'||placeSession({...row,projectOverride:{name:'private',path}}).group!=='nofolder')throw Error('Private home became a project');
const sessions=[row,{...row,id:'pinned',pinned:true},{...row,id:'question',status:'waiting_input',attention:{relevant:true,kind:'question'}},{...row,id:'working',status:'working'}];
const tree=buildTree(sessions);
if(tree.total!==4||tree.pinned[0]?.session.id!=='pinned'||tree.needsYou[0]?.session.id!=='question'||tree.noFolderCount!==2)throw Error('Lost normal lanes');
if(recentFolders(Object.fromEntries(sessions.map(s=>[s.id,s]))).length)throw Error('Private home offered as a recent project');
if(placeSession({...row,projectOverride:{name:'Pocket',path:'C:/Projects/Pocket'}}).group!=='project')throw Error('Project link ignored');
console.log(JSON.stringify({quietGroup:'No project',pinned:1,needsYou:1,workingInNormalLane:true,projectLink:true,privateHomesNotRecentProjects:true}));
""".replace("MODULE", json.dumps(module)).replace("FOLDERS", json.dumps(folders)).replace("RECOGNITION", json.dumps((repo / "web/src/neyvia/next/nxRowRecognition.js").as_uri()))
            result = subprocess.run(["node", "--input-type=module", "-e", source], capture_output=True, text=True, check=True, cwd=repo)
            cases.append(_case(CONTRACTS[1], json.loads(result.stdout)))
        if wants(CONTRACTS[2]):
            from .chat_projects import make_project, promote
            from .connected_sessions.broker import ConnectedBroker
            from .connected_sessions.model import SessionSummary
            from .native_spawn_contracts import SPAWN_PARENT
            from .neyvia_workspace_tools import WorkspaceTools
            from .ui_command_bus import bus_for
            broker = object.__new__(ConnectedBroker)
            broker.root, broker._lock, broker._live, broker._live_overlay = root, threading.RLock(), {}, {}
            broker._outside = {}
            broker.stored_questions = lambda: {}
            broker.store = SimpleNamespace(first=lambda _: None, latest=lambda _: None)
            sid = "external:codex:proof:pocket"
            summary = SessionSummary(id=sid, app="codex", title="Pocket notes", cwd=paths[1], host_device_id="proof", background=True)
            bus = bus_for(root)
            from dataclasses import replace
            broker.require_summary = lambda identity: broker._decorate(replace(summary, id=identity))
            events = []
            broker._publish = events.append
            service = SimpleNamespace(lock=threading.RLock(), bus=bus, broker=lambda: broker, safe_path=WorkspaceTools.safe_path)
            source = Path(paths[1]); (source / "notes.txt").write_text("An idea to keep")
            args = {"name": "Pocket", "path": str(root / "projects"), "git": True}
            from unittest.mock import patch
            from .cl import chat_project_effects as effects
            protocol = SimpleNamespace(gateway=SimpleNamespace(root=root, work_scope=sid), scope=None)
            with patch("grant_agent.neyvia_workspace_tools.workspace_for", lambda _: service):
                before = effects.snapshot_for(protocol, "neyvia.chat.make_project", args)
                checks = effects.checks_for(protocol, "neyvia.chat.make_project", args)
            marker = SPAWN_PARENT.set(sid)
            try:
                from .neyvia_gateway import NeyviaToolGateway
                from .cl.protocol import Protocol
                from .neyvia_cl import mutation_recovery
                gateway = NeyviaToolGateway(root, allow_mutations=True, permission_mode="workspace", action_scope=sid)
                gateway.native._handlers["neyvia.chat.make_project"] = lambda values: make_project(service, values)
                protocol = Protocol(gateway)
                recovery = mutation_recovery("neyvia.chat.make_project", args, protocol)
                with patch("grant_agent.neyvia_workspace_tools.workspace_for", lambda _: service):
                    executed = protocol.run(recovery["recovery"]["arguments"]["lines"])
                assert executed["ok"], executed.get("text")
                result = {"ok": True, **bus.get("sessions")[sid]["madeProject"]}
            finally:
                SPAWN_PARENT.reset(marker)
            target = Path(result["path"])
            assert (target / "notes.txt").read_text() == "An idea to keep" and (target / ".git").is_dir()
            assert (source / "notes.txt").is_file() and result["id"] == sid
            after = broker.require_summary(sid)
            assert after.cwd == str(target) and after.project == str(target) and not after.background
            assert promote(service, sid, args)["replayed"]
            assert checks and checks[0]["check"](args, result, before)
            (target / "notes.txt").write_text("damaged")
            assert not checks[0]["check"](args, result, before)
            (target / "notes.txt").write_text("An idea to keep")
            assert bus.get("sessions")[sid]["executionFolder"] == str(target) and str(target) in bus.get("projects")
            try:
                promote(service, "external:codex:proof:other", args)
            except ValueError as exc:
                assert "already exists" in str(exc)
            else:
                raise AssertionError("Existing folder was overwritten")
            (root / "outside").mkdir(exist_ok=True)
            if os.name == "nt":  # a junction: what a Windows user can make without admin rights
                subprocess.run(["cmd", "/c", "mklink", "/J", str(source / "link"), str(root / "outside")], check=True, capture_output=True)
            else:
                (source / "link").symlink_to(root / "outside")
            try:
                promote(service, "external:codex:proof:other", {"name": "Links", "path": str(root / "projects")})
            except ValueError as exc:
                assert "file link" in str(exc)
            else:
                raise AssertionError("File link copied")
            assert not (root / "projects/Links").exists()
            cases.append(_case(CONTRACTS[2], {"sameConversation": sid, "filesCopiedAndOriginalKept": True, "repositoryCreated": True, "nextTurnFolder": after.cwd,
                "replayStable": True, "collisionRefused": True, "linksRefused": True, "sessionEventPublished": bool(events)}))
        if wants(CONTRACTS[3]):
            assert availability(root)["available"]
            blocked = root / "not-a-folder"; blocked.write_text("file")
            failure = availability(blocked)
            assert not failure["available"] and "before sending" in failure["reason"]
            cases.append(_case(CONTRACTS[3], {"unusableStorage": failure, "noModelCalled": True}))
    return {"ok": bool(cases), "contracts": [case["id"] for case in cases], "cases": cases}


def _case(identity, observed):
    return {"id": identity, "contracts": [identity], "ok": True, "observed": observed}
