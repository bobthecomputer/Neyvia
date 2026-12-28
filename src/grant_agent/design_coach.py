"""Outside eyes on interface work, using measured defects and live pairwise taste.

The existing rendered journeys and preview captures remain the source of facts.
The critic compares two versions and stays unsure until its medium is proven.
Taste never blocks a delivery, deletes an option or rolls back an owner pick.
NEYVIA_DESIGN_COACH=0 disables coaching; the existing round bound is retained.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from .project_privacy import private_folder
log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
ROUNDS = int(os.environ.get("NEYVIA_DESIGN_COACH_ROUNDS", "2") or 2)
CRITIC_MODEL = os.environ.get("NEYVIA_DESIGN_CRITIC_MODEL", "gpt-6.1-sol")
CRITIC_SECONDS = 600
BRIEF_MARK = "L design-coach"
# Words that on their own mean the work is about how an interface looks. A word glued to a path or file name
# ("robot24-dashboard", "ui/app.js") never counts.
_EDGE_L, _EDGE_R = r"(?<![\w/\\.-])", r"(?![\w/\\.-])"
UI_TASK = re.compile(_EDGE_L + r"(redesign|re-design|restyle|landing page|mock-?up|wireframe|visual design|"
                     r"design (?:of|for) the|declutter|look and feel)" + _EDGE_R, re.I)
# Interface nouns count only next to a design verb in the same sentence: "the dashboard on port 8000" is not interface
# work, "make the dashboard calmer" is.
UI_NOUN = re.compile(_EDGE_L + r"(ui|ux|interface|layout|screens?|dashboard|sidebar|web ?page|page|card|panel|"
                     r"prototype|theme|colou?rs?|fonts?|typography|spacing|clutter)" + _EDGE_R, re.I)
UI_VERB = re.compile(r"\b(design|redesign|restyle|style|polish|beautif\w*|declutter|tidy|simplif\w*|rearrange|"
                     r"make (?:it|this|the \w+) (?:look|feel)|look(?:s)? (?:better|worse|cluttered|cheap|premium)|"
                     r"calmer|cleaner|prettier|premium|ugly|spacing|align\w*|visual\w*)\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n")
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", ".venv", "__pycache__", ".neyvia-coach"}
SNAPSHOT_SUFFIXES = {".html", ".htm", ".css", ".js", ".mjs", ".svg", ".json", ".md"}


def enabled() -> bool:
    return os.environ.get("NEYVIA_DESIGN_COACH", "1").strip() not in ("0", "false", "off")


def is_ui_task(message: str) -> bool:
    """A turn about designing or restyling an interface (the shared ui_ux profile, or plain interface words)."""
    text = str(message or "")
    try:
        from .neyvia_ecosystem import infer_task_prompt_profile
        profile = infer_task_prompt_profile(text)
        if (profile or {}).get("id") == "ui_ux" or (profile or {}).get("name") == "ui_ux":
            return True
    except Exception:  # noqa: BLE001 - the classifier is a hint; the words below still decide
        pass
    if UI_TASK.search(text):
        return True
    return any(UI_NOUN.search(part) and UI_VERB.search(part) for part in SENTENCE.split(text))


# -- what the work is anchored to ------------------------------------------------------------------------------------

def settings(root: str | Path = ROOT) -> dict:
    try:
        return json.loads((Path(root) / "config" / "design_coach.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def for_neyvia(root: str | Path, message: str, cwd: str | Path | None) -> bool:
    """Neyvia's direction and references apply to work on Neyvia itself, not to someone else's site."""
    # The name alone is not enough ("a task to run in Neyvia" is not work on Neyvia's look): the message must also be
    # interface work, like "Redesign the Neyvia home".
    if "neyvia" in str(message or "").lower() and is_ui_task(message):
        return True
    try:
        Path(cwd).resolve().relative_to(Path(root).resolve())
        return True
    except (TypeError, ValueError, OSError):
        return False


def direction(root: str | Path = ROOT) -> dict:
    """The owner's direction as the design manual states it: {"guidance": [...], "pitfalls": [{failure, recovery}]}."""
    conf = settings(root).get("direction") or {}
    try:
        manual = json.loads((Path(root) / conf.get("manual", "manuals/design.manual.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"guidance": [], "pitfalls": []}
    out: dict = {"guidance": [], "pitfalls": []}
    for name in conf.get("chapters") or ["direction"]:
        chapter = (manual.get("chapters") or {}).get(name) or {}
        out["guidance"] += [str(g) for g in chapter.get("guidance") or []]
        out["pitfalls"] += [p for p in chapter.get("pitfalls") or [] if isinstance(p, dict)]
    return out


def _cl(text: str) -> str:
    return json.dumps(str(text), ensure_ascii=False)


def reference_screens(root: str | Path = ROOT) -> list[dict]:
    """Screenshots of the owner's reference designs, rendered once per version of their files:
    [{"label", "size", "screenshot"}]. Empty when no reference renders."""
    from .ui_census import SIZES  # noqa: F401 - imported here so the module loads without Playwright
    shots: list[dict] = []
    for ref in settings(root).get("references") or []:
        page = Path(root) / ref.get("page", "")
        if not page.is_file():
            continue
        h = hashlib.sha256()
        for asset in [page] + sorted(page.parent.glob("*.css")) + sorted(page.parent.glob("*.js")):
            try:
                h.update(asset.read_bytes())
            except OSError:
                continue
        folder = Path(root) / ".neyvia" / "design-coach" / "reference" / h.hexdigest()[:16]
        index = folder / "screens.json"
        if index.exists():
            try:
                from .project_privacy import read_plain
                shots += json.loads(read_plain(index, follow=True))
                continue
            except (OSError, ValueError):
                pass
        try:
            from .ui_census import measure
            screens = ref.get("screens") or [{"route": "", "label": "reference", "sizes": ["desktop", "phone"]}]
            urls = [page.resolve().as_uri() + ref.get("query", "") + s.get("route", "") for s in screens]
            measured = measure(urls, folder)
            these = [{"label": s.get("label", "reference"), "size": size, "screenshot": measured[url][size]["screenshot"]}
                     for s, url in zip(screens, urls) for size in s.get("sizes") or ["desktop"] if size in measured.get(url, {})]
            index.write_text(json.dumps(these, indent=1), encoding="utf-8")
            shots += these
        except Exception:  # noqa: BLE001 - no reference is a weaker review, never a failed turn
            log.warning("design coach: reference %s did not render", page, exc_info=True)
    return shots


def brief(root: str | Path, message: str = "", cwd: str | Path | None = None, *, references=None) -> str:
    """Render the existing direction plus authored CL coach guidance."""
    from .creative_guard import guidance
    lines = [f"{BRIEF_MARK} v3 -- rendered facts and proven pairwise comparison"]
    if for_neyvia(root, message, cwd):
        found = direction(root)
        lines += [f"M design {_cl(g)} src:\"manuals/cl/design.cl\" state:verified" for g in found['guidance']]
        lines += [f"X {p.get('failure', '')} -> {p.get('recovery', '')}" for p in found['pitfalls']]
        lines += [f'E "{r.get("label", "reference")}" {r.get("size", "desktop")} "{r.get("screenshot", "")}"'
                  for r in references or [] if r.get("screenshot")]
    lines += guidance('design-coach', 'design')
    return "\n".join(lines) + "\n"


def with_brief(root: str | Path, message: str, cwd: str | Path | None = None) -> str:
    return brief(root, message, cwd) + "\n" + message


# -- what the turn produced -------------------------------------------------------------------------------------------

def presented_pages(cwd: str | Path, since: float, edited: set[str] | None = None, limit: int = 3) -> list[Path]:
    """HTML pages this turn wrote: edited files first, then .html under cwd changed since the turn began."""
    found: dict[str, Path] = {}
    for raw in sorted(edited or ()):
        path = Path(raw)
        if path.suffix.lower() in (".html", ".htm") and path.is_file():
            found[str(path.resolve()).lower()] = path.resolve()
    base = Path(cwd)
    if base.is_dir():
        for current, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                if name.lower().endswith((".html", ".htm")):
                    path = Path(current) / name
                    try:
                        if path.stat().st_mtime >= since - 1:
                            found.setdefault(str(path.resolve()).lower(), path.resolve())
                    except OSError:
                        continue
            if len(found) > 40:
                break
    pages = sorted(found.values(), key=lambda p: p.stat().st_mtime, reverse=True)
    # The entry page first: an index.html outranks a fragment written later; a review page never leads.
    pages.sort(key=lambda p: 0 if p.name.lower() in ("index.html", "prototype.html") else 2 if p.name.lower().startswith("review") else 1)
    return pages[:limit]


def _digest(pages: list[Path]) -> str:
    h = hashlib.sha256()
    for page in pages:
        try:
            h.update(page.read_bytes())
        except OSError:
            continue
        for asset in sorted(page.parent.glob("*.css")) + sorted(page.parent.glob("*.js")):
            try:
                h.update(asset.read_bytes())
            except OSError:
                continue
    return h.hexdigest()


def snapshot(pages: list[Path], folder: Path, *, max_files: int = 300, max_bytes: int = 20_000_000) -> dict:
    """Copy the text files the pages are built from (their folder; recursively unless it is a repository root):
    {original path: copy}. Nothing puts a copy back: whatever stands in the person's folder stays."""
    manifest: dict[str, str] = {}
    total = 0
    for base in {p.parent for p in pages}:
        walk = [(str(base), [], [f.name for f in base.iterdir() if f.is_file()])] if (base / ".git").exists() else os.walk(base)
        for current, dirs, files in walk:
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                src = Path(current) / name
                if src.suffix.lower() not in SNAPSHOT_SUFFIXES or str(src) in manifest:
                    continue
                try:
                    size = src.stat().st_size
                except OSError:
                    continue
                if len(manifest) >= max_files or total + size > max_bytes:
                    return manifest
                dest = folder / hashlib.sha1(str(src).encode()).hexdigest()[:12] / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                manifest[str(src)] = str(dest)
                total += size
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


# -- the critic ------------------------------------------------------------------------------------------------------

def _direction_text(lines):
    if not lines:
        return ""
    return "\n".join(f"M design {_cl(g)} src:\"manuals/cl/design.cl\" state:verified" for g in lines.get('guidance', []))


def _image_list(groups: list[tuple[str, list[dict]]]) -> tuple[list[str], str]:
    paths, rows = [], []
    for title, screens in groups:
        for screen in screens:
            paths.append(screen["screenshot"])
            rows.append(f"{len(paths)}. {title}: {screen.get('label', '')} ({screen.get('size', '')})")
    return paths, "\n".join(rows)


def _codex_json(prompt: str, images: list[str], run: Callable[..., Any]) -> dict:
    work = Path(tempfile.mkdtemp(prefix="design-critic-"))
    out = work / "answer.txt"
    args = [shutil.which("codex") or "codex", "exec", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "-s", "read-only",
            "-m", CRITIC_MODEL, "-c", "model_reasoning_effort=medium", "-o", str(out)]
    for image in images:
        args += ["-i", image]
    args.append("-")  # the prompt goes on stdin: a multi-line prompt does not survive the Windows .cmd wrapper
    from .chat_sharing import clean
    try:
        done = run(args, cwd=str(work), input=clean(prompt).encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                   timeout=CRITIC_SECONDS)
        raw = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": f"critic did not answer: {exc}"}
    if not raw:
        tail = (getattr(done, "stderr", b"") or b"").decode("utf-8", "replace").strip()[-400:]
        return {"error": f"critic did not answer (exit {getattr(done, 'returncode', '?')}): {tail}"}
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        return json.loads(match.group(0)) if match else {"error": "critic answer was not JSON", "raw": raw[-400:]}
    except ValueError:
        return {"error": "critic answer was not JSON", "raw": raw[-400:]}


def critic(brief_text, screens, *, reference=None, lines=None, run=subprocess.run):
    """Compatibility entry point: a comparison with the chosen reference, no mark."""
    from .taste_judge_pair import judge
    if not screens:
        return {"better": "unsure", "why": "No rendered version is available.", "issues": [], "unseen": []}
    verdict = judge({"screens": reference or []}, {"screens": screens},
                    {"kind": "interface", "outcome": brief_text})
    return {**verdict, "verdict": verdict['why'], "issues": [], "unseen": []}


def _pair_screens(screens: list[dict]) -> list[dict]:
    desktop = [s for s in screens if s.get("size") == "desktop"][:4]
    phone = [s for s in screens if s.get("size") == "phone"][:1]
    return desktop + phone


def compare(brief_text, before, after, *, reference=None, lines=None, run=subprocess.run, order=None):
    """Compatibility side names for existing callers of the pairwise judge."""
    from .taste_judge_pair import judge
    verdict = judge({"screens": before}, {"screens": after}, {"kind": "interface", "outcome": brief_text})
    return {**verdict, "better": {"a": "before", "b": "after", "unsure": "same"}[verdict['better']], "order": order}


# -- whether the critic has earned a say ------------------------------------------------------------------------------

def _state_dir(root: str | Path) -> Path:
    from .taste_memory import state_dir
    return state_dir(root) / 'coach'


def trust(root=ROOT):
    from .taste_memory import harvest
    from .taste_judge_pair import validation
    harvest(root)
    status = validation('interface', root=root)
    return {"trusted": status['proven'], "agreement": status['right'] / status['total'] if status['total'] else None,
            "pairs": status['picks'], "why": f"{status['right']} of {status['total']} held-back pairs; needs 30 picks and 8 of 10"}


def record_pair(root: str | Path, winner: dict, loser: dict, *, source: str, why: str = "", brief: str = "") -> None:
    """Keep one verdict the critic can later be calibrated against. winner/loser: {"name", "screens": [...]}."""
    folder = _state_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    row = {"at": time.time(), "source": source, "why": why, "brief": brief, "winner": winner, "loser": loser}
    with (folder / "pairs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    if source in {'paul', 'user', 'normal-use', 'correction', 'accepted-version'}:
        from .taste_memory import add_pick, digest
        add_pick('interface', winner, [loser], why, 'design-coach', root=root, event_id=digest(row))
        if source == 'accepted-version':
            from .taste_memory import record_delivery
            record_delivery('interface', winner, root=root, delivery_id='coach-pick:' + digest(row))


def calibrate(root=ROOT, *, compare_fn=None, brief_text=""):
    """Live measured holdout check, with no model calls or relabeling."""
    from .taste_memory import harvest
    from .taste_judge_pair import validation
    harvest(root)
    return validation('interface', root=root)


# -- one review --------------------------------------------------------------------------------------------------------

def assess(pages: list[Path], brief_text: str, folder: Path, *, critic_fn: Callable[..., dict] = critic,
           reference: list[dict] | None = None, lines: dict | None = None, journey_fn: Callable[..., list] | None = None) -> dict:
    """Open, check, count and critique the pages; the report the continuation quotes."""
    from .opencode_page_check import check as page_check
    from .ui_census import journey, measure, over_budget
    journey_fn = journey_fn or journey
    report: dict[str, Any] = {"pages": [str(p) for p in pages], "checks": {}, "census": {}, "budget": [], "screens": [], "critic": None}
    for index, page in enumerate(pages):
        try:
            report["checks"][str(page)] = page_check(page, folder / f"check-{index + 1}")
        except Exception as exc:  # noqa: BLE001 - an unrenderable page is itself the finding
            report["checks"][str(page)] = {"error": str(exc)}
    screens: list[dict] = []
    try:
        screens = journey_fn(str(pages[0]), folder / "screens")
    except Exception as exc:  # noqa: BLE001
        report["journeyError"] = str(exc)
    try:
        census = measure([str(p) for p in pages[1:]], folder / "census") if len(pages) > 1 else {}
        report["census"] = census
        for page, sizes in census.items():
            for size, numbers in sizes.items():
                screens.append({"label": f"{Path(page).name} opening screen", "size": size, "screenshot": numbers["screenshot"], "census": numbers})
    except Exception as exc:  # noqa: BLE001
        report["census"] = {"error": str(exc)}
    notes: list[str] = []
    for screen in screens:
        for note in over_budget(screen.get("census") or {"controls": 0, "iconOnly": 0, "textStyles": 0, "fontFamilies": [], "smallTargets": 0}, screen["size"]):
            row = f"{screen['label']} [{screen['size']}]: {note}"
            if row not in notes:
                notes.append(row)
    report["budget"] = notes[:8]
    report["screens"] = [{k: s[k] for k in ("label", "size", "screenshot")} for s in screens]
    report["images"] = [s["screenshot"] for s in screens]
    report["critic"] = critic_fn(brief_text, report["screens"], reference=reference, lines=lines)
    return report


def _check_problems(result):
    from .creative_guard import page_findings, blocks
    return [f"[{row['where']}] {row['check']}: {str(row['value'])[:400]}" for row in
            page_findings(result, result.get('onPurpose', [])) if blocks(row)][:12]


def issues(report, trusted=True):
    """Only observed defects enter the repair list; taste is advisory."""
    found = []
    if report.get('journeyError') or not report.get('screens'):
        found.append('X no verified rendered journey -> capture the required screens')
    for page, result in report.get('checks', {}).items():
        found += [f"X {Path(page).name} {problem} -> repair and verify the measured defect" for problem in _check_problems(result)]
    return found


def review_gate(screens: list[dict], verdict: dict, *, references: list[dict], failures=(), required=1) -> dict:
    """Fail closed on the rendered bytes, reference bytes and critique, not just
    a completion badge or the absence of findings. Used by automatic and callable loops.
    """
    findings = list(failures)
    if len(screens) < required:
        findings.append("Required rendered screens are missing")
    for screen in screens:
        path = Path(screen.get("screenshot") or "")
        if not path.is_file():
            findings.append(f"Missing image: {screen.get('label', '')}")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if screen.get("sha256") and screen["sha256"] != digest:
            findings.append(f"Image changed after rendering: {screen.get('label', '')}")
        if screen in screens and screen.get("rendered") is False:
            findings.append(f"Screen did not render: {screen.get('label', '')}")
        if screen in screens:
            try:
                from .project_preview import _blank
                if _blank(path):
                    findings.append(f"Blank rendered screen: {screen.get('label', '')}")
            except Exception:
                findings.append(f"Unreadable rendered image: {screen.get('label', '')}")
        if screen.get("brokenImages"):
            findings.append(f"Broken image: {screen.get('label', '')}")
    from .creative_guard import findings as classify_findings, blocks
    observations = classify_findings([dict(item) for item in verdict.get('issues', []) if isinstance(item, dict)])
    findings.extend(str(item.get('problem', item)) for item in observations if blocks(item))
    return {"passed": not findings, "findings": findings, "observations": observations, "taste": verdict.get('better', 'unsure')}


def assess_preview(preview, brief_text, references, lines, critic_fn=critic):
    from .project_preview import visual_call, source_identity
    report = {"checks": {}, "screens": [], "budget": [], "critic": None, "observationKind": "rendered-preview"}
    source = source_identity(preview.project)
    failures = [] if source["complete"] else ["Source identity is incomplete; oversized, unreadable or excess files were omitted"]
    identity = source["id"]
    for scheme in ("light", "dark"):
        for device in ("desktop", "phone"):
            try:
                frame = visual_call(preview, "capture", {"device": device, "colorScheme": scheme})
                report["screens"].append({"label": f"{scheme} {device}", "size": device, "screenshot": frame["screenshot"],
                    "sha256": frame["sha256"], "rendered": frame["rendered"], "source": frame["source"]["id"],
                    "brokenImages": frame["readiness"]["brokenImages"]})
            except Exception as exc:
                failures.append(f"{scheme} {device}: {exc}")
    if source_identity(preview.project)["id"] != identity or any(s["source"] != identity for s in report["screens"]):
        failures.append("Source changed during the review")
    report["critic"] = critic_fn(brief_text, report["screens"], reference=references, lines=lines) if not failures else {"error": "Render failed"}
    report["gate"] = review_gate(report["screens"], report["critic"], references=references, failures=failures, required=4)
    report["source"] = identity
    return report


def continuation(report, found, round_number, *, compared=None, trusted=None):
    lines = [f"{BRIEF_MARK} review {round_number} of {ROUNDS}",
             'R design-coach.review ' + ('fail' if found else 'ok'),
             'E ' + json.dumps({"comparison": compared, "taste": report.get('critic'), "facts": found}, ensure_ascii=False)]
    from .creative_guard import guidance
    lines += guidance('design-coach', 'design')
    return "\n".join(lines)


class Coach:
    """One turn's coach: the broker asks it for a follow-up after each turn until it has none."""

    def __init__(self, root: str | Path, cwd: str | Path, message: str, *, started: float | None = None,
                 critic_fn: Callable[..., dict] = critic, compare_fn: Callable[..., dict] = compare,
                 journey_fn: Callable[..., list] | None = None, references: list[dict] | None = None):
        self.root, self.cwd, self.message = Path(root), Path(cwd), message
        self.started = started if started is not None else time.time()
        self.round = 0
        self.last_digest = ""
        self.reports: list[dict] = []
        self.snapshots: dict[int, dict] = {}
        self.finished = False
        self.critic_fn, self.compare_fn, self.journey_fn = critic_fn, compare_fn, journey_fn
        self.neyvia = for_neyvia(self.root, message, cwd)
        self._references = references
        self.folder = self.cwd / ".neyvia-coach" / time.strftime("%Y%m%d-%H%M%S")

    @classmethod
    def for_turn(cls, root: str | Path, data: dict, message: str, cwd: str | None, provider: str = "") -> "Coach | None":
        if not enabled() or not cwd or not is_ui_task(message):
            return None
        if BRIEF_MARK in message or "[Neyvia design brief" in message or message.lstrip().startswith("Neyvia design coach"):
            return None  # already coached (a review continuing this session, or a driver that coaches itself)
        if data.get("app") not in (None, "", "neyvia", "codex", "claude-code", "opencode"):
            return None
        coach = cls(root, cwd, message)
        from .chat_sharing import held_back
        held = held_back(root, "openai", str(data.get("sessionId") or ""), app=str(data.get("app") or ""), models=[data.get("model")], provider=provider)
        if held:  # the measured checks still run; only the taste comparison is a model at OpenAI
            coach.critic_fn = coach.compare_fn = lambda *_, **__: {"better": "unsure", "why": held, "verdict": held, "issues": [], "unseen": []}
        return coach

    @property
    def references(self) -> list[dict]:
        if self._references is None:
            self._references = reference_screens(self.root) if self.neyvia else []
        return self._references

    def lines(self) -> dict | None:
        return direction(self.root) if self.neyvia else None

    def with_brief(self, message: str) -> str:
        """The turn's first message: the CL brief ahead of what the person asked."""
        return brief(self.root, self.message, self.cwd, references=self.references) + "\n" + message

    def after_turn(self, edited: set[str] | None = None, emit: Callable[[str], None] | None = None) -> str | None:
        """The next message for the same session, or None when the work passes or the rounds are used up."""
        if self.finished or self.round > ROUNDS:
            return None  # the last review only records where the work ended
        from .project_preview import _LOCK, _PREVIEWS, source_identity
        with _LOCK:
            preview = next((row for row in _PREVIEWS.values() if row.project.resolve() == self.cwd.resolve()
                            and row.root.resolve() == self.root.resolve()), None)
        if preview and not self.references:
            from .neyvia_design_taste import _store
            try:
                saved = json.loads((_store(self.root) / (preview.id + "-review.json")).read_text(encoding="utf-8"))
                self._references = saved.get("references") or []
            except (OSError, ValueError):
                pass
        pages = presented_pages(self.cwd, self.started, edited)
        if not pages and preview is None:
            from .project_preview import _source_files
            changed = any(path.suffix.lower() in {".js", ".jsx", ".ts", ".tsx", ".css", ".vue", ".svelte"}
                          and path.stat().st_mtime >= self.started - 1 for path in _source_files(self.cwd))
            if not changed:
                return None
            self.round += 1
            self.finished = self.round >= ROUNDS
            report = {"passed": False, "status": "blocked" if self.finished else "revise", "screens": [],
                      "critic": {"error": "No running project Preview was opened"}}
            self.reports.append(report)
            private_folder(self.folder.parent)
            folder = self.folder / f"round-{self.round}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
            if emit:
                emit("Design review has not passed: open the running project in Preview so its rendered result can be checked.")
            return None if self.finished else (f"{BRIEF_MARK} review {self.round}: blocked, no rendered page. "
                "Start the project's dev server in its project folder, open it with design.preview.open(sessionId, url), "
                "gather reference images, and call design.review. Do not claim a visual pass without current rendered screenshots.")
        digest = source_identity(self.cwd)["id"] if preview else _digest(pages)
        if digest == self.last_digest:
            return None  # the last round changed nothing: more rounds only spend tokens
        self.last_digest = digest
        self.round += 1
        if emit:
            emit(f"Design coach: opening and reviewing your screens (review {self.round})")
        private_folder(self.folder.parent)
        folder = self.folder / f"round-{self.round}"
        folder.mkdir(parents=True, exist_ok=True)
        trusted = trust(self.root)
        report = assess_preview(preview, self.message, self.references, self.lines(), self.critic_fn) if preview else \
            assess(pages, self.message, folder, critic_fn=self.critic_fn, reference=self.references, lines=self.lines(), journey_fn=self.journey_fn)
        report["trust"] = trusted
        previous = self.reports[-1] if self.reports else None
        self.reports.append(report)
        compared = None
        if previous and trusted['trusted'] and previous.get('screens') and report.get('screens'):
            compared = self.compare_fn(self.message, previous['screens'], report['screens'], reference=self.references, lines=self.lines())
            report['compare'] = compared
        self.snapshots[self.round] = snapshot(pages, folder / "snapshot") if not preview else {}
        found = issues(report, trusted["trusted"])
        gate = report.get("gate") or review_gate(report.get("screens") or [], report.get("critic") or {}, references=self.references)
        found += [f"X {finding}" for finding in gate["findings"] if finding not in found]
        report["passed"] = gate["passed"] and not found
        report["status"] = "passed" if report["passed"] else "blocked" if self.round >= ROUNDS else "revise"
        report["issues"] = found
        (folder / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        if emit:
            emit(f"Design coach: {len(report.get('screens') or [])} rendered screens, {len(found)} measured defect(s); taste {report['critic'].get('better', 'unsure')}")
        if not found or self.round >= ROUNDS:
            self.finished = True
            if report['passed']:
                from .taste_memory import record_delivery
                record_delivery('interface', {'id': digest, 'screens': report.get('screens', []),
                    'measured': report.get('census') or {}}, root=self.root,
                    delivery_id='coach-turn:' + str(self.started) + ':' + digest)
            if found and emit:
                emit("Design review has not passed; the review limit was reached. See the rendered findings.")
            return None
        return continuation(report, found, self.round, compared=compared, trusted=trusted)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Design coach tools")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief", help="print the CL brief a Neyvia interface turn starts with")
    sub.add_parser("calibrate", help="re-judge recorded blind verdicts and store the critic's agreement")
    sub.add_parser("trust", help="say whether the critic may steer")
    args = parser.parse_args(argv)
    if args.cmd == "brief":
        sys.stdout.write(brief(ROOT, "Redesign the Neyvia home screen", ROOT))
    elif args.cmd == "calibrate":
        print(json.dumps(calibrate(ROOT), indent=1))
    else:
        print(json.dumps(trust(ROOT), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
