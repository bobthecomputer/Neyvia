"""neyvia.prove from a terminal: ``python -m grant_agent.prove bite --check "npm test"``.

For agents and people whose own terminal decides what may run: the check is started by this process, with exactly the
rights of whoever typed the line. Every field of the tool is a ``--flag``; lists repeat it, ``--fixes`` names a JSON file.
"""
import json
import os
import sys
from pathlib import Path

if not __package__:
    # Started by its path. This folder holds a module called "change", "race" and so on: it must not be on the path.
    sys.path[0] = str(Path(__file__).resolve().parents[2])
    __package__ = "grant_agent.prove"
    import grant_agent.prove  # noqa: F401

from ..tool_discovery import never_from_this_folder  # noqa: E402
from .tool import SCHEMA, call  # noqa: E402


def main(argv: list[str]) -> int:
    fields = SCHEMA["properties"]
    if not argv or argv[0] not in fields["do"]["enum"]:
        print(__doc__.strip() + "\n\n" + "\n".join(f"--{name}: {field.get('description', '')}" for name, field in fields.items() if name not in {"do", "chat"}))
        return 2
    arguments, state, rest = {"do": argv[0]}, os.environ.get("NEYVIA_UI_STATE_ROOT") or str(Path.home() / ".neyvia"), argv[1:]
    while rest:
        name, value, rest = rest[0].removeprefix("--"), rest[1] if len(rest) > 1 else "", rest[2:]
        if name == "state":
            state = value
        elif name not in fields:
            print(f"There is no --{name}.", file=sys.stderr)
            return 2
        elif name == "fixes":
            arguments[name] = json.loads(sys.stdin.read() if value == "-" else Path(value).read_text(encoding="utf-8"))
        elif fields[name]["type"] == "array":
            arguments.setdefault(name, []).append(value)
        else:
            arguments[name] = int(value) if fields[name]["type"] == "integer" else value
    answer = call(arguments, folder=Path.cwd(), state_root=state)
    print(json.dumps(answer, ensure_ascii=False, indent=1))
    return 0 if answer.get("ok") else 1


never_from_this_folder()
raise SystemExit(main(sys.argv[1:]))
