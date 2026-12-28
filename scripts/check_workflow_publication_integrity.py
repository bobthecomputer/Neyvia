#!/usr/bin/env python3
"""Fail closed when GitHub Actions can silently mutate NEYVIA publication state.

The default branch is the reviewable source of truth. Workflows may validate,
build, publish artifacts, or create releases with narrowly scoped permissions, but
they must not contain unattended source-branch mutation machinery. They may name
only tests and scripts that are in the repository, since a job that starts with a
missing file can never pass. A future
exception must change this policy in an ordinary reviewed commit rather than hide
behind an allowlist embedded in a workflow.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Iterable

LEGACY_NATIVE_BRANCH = "codex/neyvia-native-hybrid-evolution-20260826"
WRITE_ALL_PERMISSION_RE = re.compile(
    r"(?mi)^\s*permissions\s*:\s*write-all\s*(?:#.*)?$"
)
NAMED_FILE_RE = re.compile(r"(?<![\w./\\-])(?:\.[/\\])?((?:tests|scripts|config)[/\\][\w./\\-]+\.[A-Za-z][A-Za-z0-9]{0,4})\b")
NPM_SCRIPT_RE = re.compile(r"\bnpm (?:run|run-script) (?:-\S+ )*([\w:-]+)")
MUTATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("git-push", re.compile(r"(?m)(?:^|[;&|]\s*|\s)git\s+push\b")),
    ("pull-request-mutation", re.compile(r"(?m)\bgh\s+pr\s+(?:create|edit|close|merge|reopen)\b")),
    (
        "write-api-call",
        re.compile(
            r"(?im)\bgh\s+api\b[^\n]*(?:(?:--method|-X)\s+(?:POST|PUT|PATCH|DELETE)|/cancel\b)"
        ),
    ),
)


def _workflow_paths(root: Path) -> Iterable[Path]:
    workflow_root = root / ".github" / "workflows"
    if not workflow_root.is_dir():
        return ()
    return sorted((*workflow_root.glob("*.yml"), *workflow_root.glob("*.yaml")))


def audit_workflows(root: Path) -> list[dict[str, str]]:
    """Return deterministic findings for publication-integrity violations.

    Repository mutation commands are rejected regardless of the declared
    ``GITHUB_TOKEN`` permissions. A workflow can otherwise supply a PAT, deploy
    key, GitHub App token, or future credential and silently bypass a permission-
    gated scanner. Explicit ``permissions: write-all`` is separately rejected so
    a future workflow cannot acquire broad write authority even before it grows a
    recognized mutation command.
    """

    findings: list[dict[str, str]] = []
    package = root / "package.json"
    npm_scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts", {}) if package.is_file() else {}
    for path in _workflow_paths(root):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()

        if LEGACY_NATIVE_BRANCH in text:
            findings.append(
                {
                    "path": rel,
                    "rule": "legacy-self-mutating-branch",
                    "detail": f"workflow still targets retired branch {LEGACY_NATIVE_BRANCH}",
                }
            )

        if WRITE_ALL_PERMISSION_RE.search(text):
            findings.append(
                {
                    "path": rel,
                    "rule": "write-all-permissions",
                    "detail": "workflow grants the GitHub token blanket write authority",
                }
            )

        # Join ordinary shell line continuations before matching so a mutating
        # command cannot evade the audit merely by splitting its arguments.
        command_text = re.sub(r"\\\r?\n\s*", " ", text)
        for rule, pattern in MUTATION_PATTERNS:
            if pattern.search(command_text):
                findings.append(
                    {
                        "path": rel,
                        "rule": rule,
                        "detail": "workflow contains unattended repository/control-plane mutation",
                    }
                )

        # `npm run x` names a file too: the one its line in package.json starts.
        npm_names = sorted(set(NPM_SCRIPT_RE.findall(command_text)))
        named_text = "\n".join([text, *(npm_scripts.get(name, "") for name in npm_names)])
        missing = [name for name in npm_names if name not in npm_scripts]
        for detail in (
            *(f"workflow names {name}, which is not in the repository"
              for name in sorted({name.replace("\\", "/") for name in NAMED_FILE_RE.findall(named_text)})
              if not (root / name).is_file()),
            *(f"workflow names npm run {name}, which is not in package.json" for name in missing),
        ):
            findings.append({"path": rel, "rule": "missing-file", "detail": detail})

    return findings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    root = args.root.resolve()
    findings = audit_workflows(root)
    payload = {
        "schema": "neyvia.workflow-publication-integrity/v1",
        "root": str(root),
        "workflowCount": sum(1 for _ in _workflow_paths(root)),
        "findingCount": len(findings),
        "findings": findings,
    }
    if args.as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif findings:
        for finding in findings:
            print(f"{finding['path']}: {finding['rule']}: {finding['detail']}")
    else:
        print(f"NEYVIA_WORKFLOW_PUBLICATION_INTEGRITY_OK workflows={payload['workflowCount']}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
