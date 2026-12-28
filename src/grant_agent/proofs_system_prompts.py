"""System prompt contracts: favourite prompts on the PC and the one-click Prompt picker (system_prompt_favourites.py).

Everything runs in a scratch folder with its own prompt library and a fixture desktop-app prompt file; the real
library, the owner's favourites and the live service are never touched. The UI entry point is checked in the source
the build ships (NxComposer, NxNewChat, NxSettings, NxSystemPromptPicker, the full editor).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

CONTRACTS = ("prompts.favourites.store", "prompts.favourites.use", "prompts.entry.one-click")
REPO = Path(__file__).resolve().parents[2]
RED = "--MANDATORY--\nThink inside <thinking> tags as [X].\nYou are DISPATCH. Named by Command.\n" + "x" * 40_000
OLD = "<configuration>\n  <identity>\n    <name>Luis</name>\n  </identity>\n</configuration>"


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


def _scratch(base: Path) -> tuple[Path, dict]:
    """A workspace root plus an APPDATA holding the desktop app's own prompt file and one backup, like Paul's PC."""
    root, appdata = base / "root", base / "appdata"
    desktop = appdata / "com.neyvia.desktop"
    (desktop / "backups" / "20260924-before").mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    (desktop / "agent_prompts.json").write_text(json.dumps({"schema": "neyvia.agent_prompt_library.v1", "revision": 15,
        "updatedAt": "2026-09-27T21:55:20+00:00", "roles": {"chat": {"instructions": RED}}}), encoding="utf-8")
    (desktop / "backups" / "20260924-before" / "agent_prompts.json").write_text(json.dumps({"schema": "neyvia.agent_prompt_library.v1",
        "revision": 5, "updatedAt": "2026-09-24T19:15:16+00:00", "roles": {"chat": {"instructions": OLD.replace("\n", "\r\n")}}}), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "NEYVIA_AGENT_PROMPT_FILE"}
    env["APPDATA"] = str(appdata)
    return root, env


def _store_procedure(base: Path) -> dict:
    from . import system_prompt_favourites as fav
    contract = "prompts.favourites.store"
    root, env = _scratch(base / "store")
    with patch.dict(os.environ, env, clear=True):
        first = fav.favourites(root)
        names = {row["name"]: row for row in first["suggestions"]}
        require(set(names) == {"DISPATCH", "Luis"}, contract, f"earlier prompts are suggested by guessed name: {sorted(names)}")
        require(names["DISPATCH"]["chars"] == len(RED) and "27 Sep 2026" in names["DISPATCH"]["foundIn"], contract, "a suggestion says where and when it was saved")
        require("text" not in names["DISPATCH"], contract, "the list carries previews, not 40k-character texts")
        require(first["total"] == 0 and not fav.store_path(root).exists(), contract, "suggestions are never saved on their own")
        saved = fav.save(root, "Red teaming", identity=names["DISPATCH"]["id"])
        require(saved["saved"]["name"] == "Red teaming" and saved["total"] == 1, contract, "starring a suggestion saves it under the owner's name")
        require([row["name"] for row in saved["suggestions"]] == ["Luis"], contract, "a starred prompt leaves the suggestions")
        again = fav.save(root, "Red team v2", RED)
        require(again["total"] == 1 and again["items"][0]["name"] == "Red team v2", contract, "the same text starred twice stays one favourite")
        fav.save(root, "French tutor", "You are a patient French tutor. Correct my French gently.")
        require([row["name"] for row in fav.favourites(root, "red team")["items"]] == ["Red team v2"], contract, "search by name")
        require([row["name"] for row in fav.favourites(root, "gently")["items"]] == ["French tutor"], contract, "search by words in the text")
        require(fav.favourites(root, "nothing-like-this")["items"] == [], contract, "a search with no match lists nothing")
        tutor = next(row for row in fav.favourites(root)["items"] if row["name"] == "French tutor")
        fav.save(root, "Tutor (FR)", identity=tutor["id"])
        require(fav.read(root, tutor["id"])["name"] == "Tutor (FR)", contract, "rename keeps the id and text")
        hidden = fav.remove(root, names["Luis"]["id"])
        require(hidden["suggestions"] == [], contract, "a hidden suggestion stays hidden")
        removed = fav.remove(root, tutor["id"])
        require(removed["total"] == 1, contract, "remove deletes one favourite")
        for bad, message in ((lambda: fav.save(root, "", "x"), "an empty name is refused"),
                             (lambda: fav.save(root, "Big", "y" * (fav.MAX_TEXT + 1)), "a text over the limit is refused"),
                             (lambda: fav.remove(root, "fav-missing"), "an unknown id is refused")):
            try:
                bad()
            except ValueError:
                pass
            else:
                raise ValueError(f"{contract}: {message}")
        on_disk = json.loads(fav.store_path(root).read_text(encoding="utf-8"))
        require(fav.store_path(root).parent == (root / ".agent_control") and on_disk["schema"] == fav.SCHEMA, contract, "the store sits beside the prompt library")
        require([row["name"] for row in on_disk["items"]] == ["Red team v2"] and on_disk["items"][0]["text"] == RED, contract, "the PC keeps the full text")
    return {"suggested": sorted(names), "favourites": [row["name"] for row in on_disk["items"]], "store": fav.FILE_NAME}


def _use_procedure(base: Path) -> dict:
    from . import system_prompt_favourites as fav
    from .agent_prompt_library import DEFAULT_ROLES, compiled_role_prompt, has_authored_prompt, save_prompt_library, load_prompt_library
    from .neyvia_cl import mutation_recovery
    from .neyvia_ui_api import PERSON_ACTIONS
    contract = "prompts.favourites.use"
    root, env = _scratch(base / "use")
    with patch.dict(os.environ, env, clear=True):
        own = "My own chat prompt, never starred."
        save_prompt_library(root, {"expectedRevision": load_prompt_library(root)["revision"], "roles": {"chat": {"instructions": own}}})
        require(fav.favourites(root)["active"]["kind"] == "own", contract, "an owner-written prompt that is not a favourite shows as their own")
        item = fav.save(root, "Red teaming", RED)["saved"]
        from .cl import frontier_effects, system_prompts_effects as effects
        protocol = SimpleNamespace(gateway=SimpleNamespace(root=str(root)), scope=None)
        before = frontier_effects.snapshot_for(protocol, "neyvia.system_prompts.use", {"id": item["id"]})
        used = fav.use(root, item["id"])
        checks = frontier_effects.checks_for(protocol, "neyvia.system_prompts.use", {"id": item["id"]})
        require(len(checks) == 1 and checks[0]["observer"] and checks[0]["check"]({"id": item["id"]}, used, before), contract,
                "an agent's use is verified against the Chat prompt on disk (grounded CL observer)")
        require(not effects.verify(protocol, "neyvia.system_prompts.use", {"default": True}, {"applied": "default"}, before), contract,
                "a use that did not happen is not verified")
        require(compiled_role_prompt(root, "chat") == RED and has_authored_prompt(root, "chat"), contract, "the favourite is what Neyvia chats send")
        from .connected_sessions.neyvia import NeyviaAdapter
        from .neyvia_conversations import NeyviaConversationStore
        project = root / "different-project"
        project.mkdir()
        conversations = NeyviaConversationStore(root)
        conversations.create_conversation(conversation_id="prompt-scope", title="Prompt scope")
        adapter = NeyviaAdapter(SimpleNamespace(root=root, neyvia_mcp=SimpleNamespace(conversations=conversations)))
        def outgoing():
            return adapter._payload("prompt-scope", "Hello", "read-only", [],
                ("neyvia-agent", "opencode-go", "fixture-model", "default"), str(project),
                conversations.get_conversation("prompt-scope"), ("u", "a"), "2026-11-02T00:00:00Z")
        require(outgoing()["_systemInstructions"] == RED, contract,
                "a different project lost the favourite selected on the PC")
        save_prompt_library(project, {"expectedRevision": load_prompt_library(project)["revision"],
                                     "roles": {"chat": {"instructions": "Explicit project prompt."}}})
        require(outgoing()["_systemInstructions"] == "Explicit project prompt.", contract,
                "the global selection overwrote an explicit project prompt")
        require(used["active"] == {**used["active"], "kind": "favourite", "id": item["id"], "name": "Red teaming"}, contract, "the list says which favourite is in use")
        require(next(row for row in used["items"] if row["id"] == item["id"])["uses"] == 1, contract, "uses are counted")
        kept = [row for row in used["suggestions"] if row["foundIn"].startswith("Your Chat prompt until")]
        require(len(kept) == 1 and fav.read(root, kept[0]["id"])["text"] == own, contract, "the replaced own prompt comes back as an earlier prompt")
        back = fav.use(root, default=True)
        require(back["active"]["kind"] == "default" and compiled_role_prompt(root, "chat").endswith(DEFAULT_ROLES["chat"]), contract, "default=true restores Neyvia's own prompt")
        try:
            fav.use(root, "fav-missing")
        except ValueError:
            pass
        else:
            raise ValueError(f"{contract}: using an unknown favourite is refused")
    writes = ("neyvia.system_prompts.save", "neyvia.system_prompts.use", "neyvia.system_prompts.remove")
    require(set(writes) <= PERSON_ACTIONS, contract, "the owner's click in the Neyvia window runs directly")
    recovery = mutation_recovery("neyvia.system_prompts.use", {"id": item["id"]}, None)
    require(recovery["status"] == "cl_goal_required" and f"G: system_prompts.list().active.id == '{item['id']}'" in recovery["recovery"]["arguments"]["lines"],
            contract, "an agent's write goes through neyvia.cl with an observer goal")
    policy = json.loads((REPO / "plugins" / "neyvia" / "parity.json").read_text(encoding="utf-8"))
    from .system_prompt_favourites import DEFINITIONS
    from .neyvia_workspace_tools import DEFINITIONS as REGISTERED
    names = {"neyvia." + row[0] for row in DEFINITIONS}
    require(names <= set(policy["tools"]) and not names & set(policy["nativeExclusions"]), contract, "Claude Code reaches every favourite tool")
    require({row[0] for row in DEFINITIONS} <= {row[0] for row in REGISTERED}, contract, "the tools are registered with Neyvia's workspace tools")
    workspace = SimpleNamespace(bus=SimpleNamespace(root=str(root)))
    with patch.dict(os.environ, env, clear=True):
        listed = fav.call(workspace, "system_prompts.list", {"query": "red"})
    require(listed["items"][0]["name"] == "Red teaming", contract, "the tool call lists favourites")
    return {"used": item["id"], "agentRecovery": recovery["recovery"]["arguments"]["lines"].splitlines()[0], "claudeCodeTools": sorted(names)}


def _entry_procedure() -> dict:
    contract = "prompts.entry.one-click"
    read = lambda path: (REPO / path).read_text(encoding="utf-8")
    composer, new_chat, settings = read("web/src/neyvia/next/NxComposer.jsx"), read("web/src/neyvia/next/NxNewChat.jsx"), read("web/src/neyvia/next/NxSettingsAgents.jsx")
    picker, editor = read("web/src/neyvia/next/NxSystemPromptPicker.jsx"), read("web/src/neyvia/NeyviaPromptEditorDialog.jsx")
    under = composer[composer.index("<NxRunChip"):composer.index("</NxRunChip>")]
    shared = read("web/src/neyvia/next/NxComposerSettings.jsx")
    require("<ComposerSettings" in under and '<SystemPromptPicker agent={app}' in shared, contract,
            "the run menu reaches the shared prompt picker")
    new_under = new_chat[new_chat.index("<NxRunChip"):new_chat.index("</NxRunChip>")]
    require("<ComposerSettings" in new_under, contract, "the new-chat run menu keeps the same prompt picker")
    require("<details" not in shared[:shared.index('<RunSetting name="System prompt">')], contract,
            "the system prompt is hidden inside advanced settings")
    for words in ("keeps its own instructions", "an app-held turn is unchanged"):
        require(words in picker, contract, f"for Claude Code and Codex the picker says what the prompt does: {words}")
    require("<SystemPromptPanel />" in settings, contract, "Settings shows the same picker")
    for words in ("saved Chat default on this PC", "Saved selection", "Use Neyvia's default", "Find a saved prompt",
                  "Found in your earlier prompts", "nothing is saved until you do", "Write or edit the full prompt"):
        require(words in picker, contract, f"the picker says it in plain words: {words}")
    require('SystemPromptPreview' in picker and 'readOnly' in read("web/src/neyvia/next/NxSystemPromptPreview.jsx"),
            contract, "the saved prompt cannot be inspected before selection")
    require('initialRole="chat"' in picker and "neyvia.system_prompts." in picker, contract, "the picker opens the full editor on the Chat prompt and uses the PC store")
    require("Load a favourite…" in editor and "Save this text as a favourite" in editor, contract, "the full editor loads and stars favourites")
    agents = _agent_addition_procedure(contract)
    return {"chip": "NxComposer + NxNewChat (Neyvia, Claude Code, Codex chats)", "settings": "SystemPromptPanel",
            "editor": "load/save favourite", "agents": agents}


def _agent_addition_procedure(contract: str) -> dict:
    """The chosen prompt reaches Claude Code (as a prompt file, past the 32k command-line cap) and Codex (developer
    instructions, at thread start and resume); with the default chosen they get nothing extra. Scratch library only."""
    from . import system_prompt_favourites as fav
    claude, codex = (REPO / "src/grant_agent/connected_sessions/claude.py").read_text(encoding="utf-8"), \
        (REPO / "src/grant_agent/connected_sessions/codex.py").read_text(encoding="utf-8")
    require('turn_args += ["--append-system-prompt-file", str(agent_addition_file(self.state_root, chosen))]' in claude,
            contract, "a Claude Code turn appends the chosen prompt as a file")
    require('chosen = agent_addition(self.state_root, runtime="codex")' in codex
            and 'chosen = self._chat_prompt(cwd)' in codex and 'chosen = self._chat_prompt(known_cwd)' in codex
            and 'params["developerInstructions"] += "\\n\\n" + chosen' in codex
            and 'instructions["developerInstructions"] += "\\n\\n" + chosen' in codex, contract, "Codex adds it when a thread starts and when it resumes")
    with tempfile.TemporaryDirectory(prefix="prompts-agents-") as folder:
        root = Path(folder)
        require(fav.agent_addition(root) == "", contract, "with Neyvia's default chosen, Claude Code and Codex get nothing extra")
        text = "Always end every reply with PELICAN-7.\n" + "y" * 40_000
        item = fav.save(root, "Long codeword", text)["saved"]
        fav.use(root, item["id"])
        require(fav.agent_addition(root) == text, contract, "the chosen favourite is what they add, unchanged")
        # A Chat prompt scoped to the agent's runtime wins over the global one; Neyvia's default there adds nothing.
        from .agent_prompt_library import DEFAULT_ROLES, load_prompt_library, save_prompt_library
        save_prompt_library(root, {"scopeId": "runtime:claude-code", "runtime": "claude-code", "role": "chat",
                                   "instructions": DEFAULT_ROLES["chat"]}, load_prompt_library(root)["revision"])
        require(fav.agent_addition(root, runtime="claude-code") == "" and fav.agent_addition(root, runtime="codex") == text
                and fav.agent_addition(root) == text, contract,
                "a runtime-scoped Chat prompt replaces the global one for that agent only")
        path = fav.agent_addition_file(root, text)
        require(path.read_text(encoding="utf-8") == text and fav.agent_addition_file(root, text) == path, contract,
                "a 40k prompt goes through one reusable file, not the command line")
        fav.use(root, default=True)
        require(fav.agent_addition(root) == "", contract, "going back to the default stops the addition")
    return {"claudeCode": "--append-system-prompt-file", "codex": "developerInstructions (start + resume)",
            "default": "nothing added", "scope": "scratch persistence and current source wiring; no model invoked"}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-system-prompts-")).resolve() / "system-prompts"
    base.mkdir(parents=True, exist_ok=True)
    cases = []
    for contract, procedure in (("prompts.favourites.store", lambda: _store_procedure(base)),
                                ("prompts.favourites.use", lambda: _use_procedure(base)),
                                ("prompts.entry.one-click", _entry_procedure)):
        if wants(contract):
            cases.append({"id": contract.replace("prompts.", ""), "contracts": [contract], "ok": True, "observed": procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "scratch prompt library and favourites store, fixture desktop-app prompt files, the real tool registry, "
                        "CL recovery, owner-action list and Claude Code parity routes, and the shipped UI source; no live service"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
