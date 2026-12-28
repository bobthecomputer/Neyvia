"""One-command scoreboard, chat replay and blind comparison entry points."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    show = commands.add_parser('show')
    show.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[3])
    show.add_argument('--state-root', type=Path)
    show.add_argument('--json', action='store_true')
    replay = commands.add_parser('replay')
    replay.add_argument('--state-root', type=Path)
    replay.add_argument('--ledger', type=Path, help='Append measured or explicitly unmeasured rows to the owned ledger')
    start = commands.add_parser('blind')
    start.add_argument('--tasks', type=Path, required=True, help='JSON array of prompt, fixture folder and output image path')
    start.add_argument('--model', required=True)
    start.add_argument('--run', type=Path, required=True, help='New, private run folder outside the source checkout')
    start.add_argument('--seed', type=int)
    for name in ('cards', 'pick', 'reveal'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--run', type=Path, required=True)
        if name == 'reveal':
            cmd.add_argument('--ledger', type=Path, help='Export the revealed human picks, with separate model judge data')
        if name == 'pick':
            cmd.add_argument('--reply', required=True, help='The normal comparison card reply JSON or fenced message')
            cmd.add_argument('--judge', default='owner')
            cmd.add_argument('--judge-kind', choices=['human', 'model'], default='human')
    args = parser.parse_args()
    if args.command == 'show':
        from . import show
        value = show(args.root, state_root=args.state_root)
        print(json.dumps(value, ensure_ascii=False, indent=2) if args.json else value['text'])
        return
    if args.command == 'replay':
        from .records import measure, ledger_rows
        value = measure(args.state_root)
        if args.ledger:
            args.ledger.parent.mkdir(parents=True, exist_ok=True)
            with args.ledger.open('a', encoding='utf-8') as stream:
                for row in ledger_rows(value):
                    stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
    else:
        from . import blind
        if args.command == 'blind':
            value = blind.start(json.loads(args.tasks.read_text(encoding='utf-8-sig')), args.model, args.run, seed=args.seed)
        elif args.command == 'cards':
            value = blind.cards(args.run)
        elif args.command == 'pick':
            value = blind.pick(args.run, args.reply, judge=args.judge, judge_kind=args.judge_kind)
        else:
            value = blind.reveal(args.run)
            if args.ledger:
                row = blind.ledger_row(args.run)
                args.ledger.parent.mkdir(parents=True, exist_ok=True)
                old = [json.loads(line) for line in args.ledger.read_text(encoding='utf-8').splitlines() if line.strip()] if args.ledger.exists() else []
                if not any(r.get('id') == row['id'] for r in old):
                    with args.ledger.open('a', encoding='utf-8') as stream:
                        stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
    print(value['text'] if 'text' in value else json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
