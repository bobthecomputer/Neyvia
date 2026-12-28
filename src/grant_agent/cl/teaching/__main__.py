"""Local CL teaching CLI. Inputs are offline state tables, never executable adapters."""

import argparse
import json
import sys
from pathlib import Path

from ..host import HostContext
from . import Surface, encounter
from .reader import read


def document(path, limit):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Oversized input: {path.name}")
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "surface", type=Path, help="Local JSON terminal, including docs and transition rows"
    )
    parser.add_argument(
        "receipt", type=Path, help="New evidence file with --learn, trusted local receipt otherwise"
    )
    parser.add_argument(
        "--learn", type=Path, metavar="EXERCISES", help="JSON array of practice outputs"
    )
    parser.add_argument(
        "--try",
        dest="attempt",
        action="store_true",
        help="Ask the same local reader to try --goal on a fresh copy. No external actions.",
    )
    parser.add_argument(
        "--socket", type=Path, help="Private Unix socket of an already running llama.cpp reader"
    )
    parser.add_argument("--goal", type=json.loads, help="Requested output as a JSON object")
    parser.add_argument(
        "--section", choices=("overview", "controls", "decisions", "recovery", "practice")
    )
    opts = parser.parse_args()
    if bool(opts.learn or opts.attempt) != bool(opts.socket):
        parser.error("--learn or --try needs --socket. Reading a saved result needs neither.")
    if opts.attempt and (opts.goal is None or opts.section):
        parser.error("--try requires --goal and uses the admitted view, not an arbitrary section")
    if opts.socket and not opts.socket.is_socket():
        parser.error("Choose an existing local inference socket")
    if opts.goal is not None and not isinstance(opts.goal, dict):
        parser.error("--goal must be an object")
    lab = Surface.from_data(document(opts.surface, 512 * 1024))
    if opts.learn:
        if opts.receipt.exists():
            parser.error("Choose a new receipt path and an existing local inference socket")
        exercises = document(opts.learn, 16384)
        if not isinstance(exercises, list) or not all(isinstance(item, dict) for item in exercises):
            parser.error("Expected an array of output objects")
        result = encounter(lab, exercises, opts.socket)
        with opts.receipt.open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
        print(json.dumps({"variant": result["variant"], "wins": result["wins"]}), file=sys.stderr)
    else:
        result = document(opts.receipt, 4 * 1024 * 1024)
    host = HostContext([], None)
    if host.use_offline_guide(lab, result, opts.goal):
        topic = ", " + json.dumps(opts.section) if opts.section else ""
        answer = host.execute(f'help("learn-{lab.name}"{topic})')
        if not answer["ok"]:
            raise ValueError("CL could not render the requested help")
        if opts.attempt:
            trial = read(
                opts.socket,
                lab.name,
                lab.screens[0],
                " ".join(lab.keys),
                opts.goal,
                answer["text"].rstrip(),
                20261226,
            )
            if any(trial[k] != result["trials"][0][k] for k in ("model", "fingerprint")):
                raise ValueError("Reader differs from qualification")
            keys = trial["answer"].split()
            if not 1 <= len(keys) <= 10 or not set(keys).issubset(lab.keys):
                raise ValueError("Reader returned an invalid plan")
            end = lab.try_keys(keys)
            print(
                json.dumps({**trial, "end": end, "success": end == {"phase": "done", **opts.goal}})
            )
        else:
            print(answer["text"], end="")
    else:
        print("No matching qualified help. No guide was added.", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
        sys.exit(f"Offline teaching stopped: {exc}")
