"""Standard-library command bridge for harnesses without an MCP client."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import sys


def read_text(path):
    """A file's text, or stdin for '-': long or quoted text never has to survive shell quoting."""
    if path != '-':
        return Path(path).read_text(encoding='utf-8-sig')
    raw = sys.stdin.buffer.read()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:  # typed in a Windows console that writes its own code page
        text = raw.decode(sys.stdin.encoding or 'utf-8', 'replace')
    return text.replace('\r\n', '\n')


def parse_arguments(text):
    """--arguments JSON. Windows paths typed with single backslashes (C:\\Users\\me) are not valid JSON escapes; they
    are read as literal backslashes, with a note, instead of failing with 'Invalid \\escape' (19 Nov)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        if 'escape' not in exc.msg:
            raise ValueError(f'--arguments is not valid JSON ({exc.msg} at character {exc.pos}); '
                             'put it in a file and pass --arguments-file') from None
    value = json.loads(re.sub(r'\\(?![\\"])', r'\\\\', text))
    print('Note: --arguments had single backslashes; they were read as literal backslashes (Windows paths). '
          'Use forward slashes or \\\\ to be exact.', file=sys.stderr)
    return value


def main():
    parser=argparse.ArgumentParser(description='Use the installed Neyvia pack without a native MCP client')
    parser.add_argument('operation',choices=['context','inbox','report','list','call'])
    parser.add_argument('--query',default='')
    parser.add_argument('--after',default='')
    parser.add_argument('--state',choices=['working','idle','error'],default='working')
    parser.add_argument('--answer',default='')
    parser.add_argument('--answer-file',default=None,help="Read the report answer from this UTF-8 file ('-' for stdin); apostrophes and newlines need no shell quoting")
    parser.add_argument('--agents',default='',help='JSON list of your sub-agents: [{"name","state","step","etaSeconds","waitingOn"}]')
    parser.add_argument('--waiting-on',default=None,help='What this chat waits on now (the GPU, an approval, capacity, another chat)')
    parser.add_argument('--tool',default='tools_search')
    parser.add_argument('--arguments',default='{}')
    parser.add_argument('--arguments-file',default=None,help="Read the call arguments JSON from this UTF-8 file ('-' for stdin)")
    args=parser.parse_args()
    # Results carry any language; a redirected Windows console defaults to cp1252 and would crash printing them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'): stream.reconfigure(encoding='utf-8', errors='replace')
    config=json.loads(Path(__file__).with_name('adapter.json').read_text())
    os.environ['NEYVIA_HARNESS']=config['harness']
    os.environ['NEYVIA_UI_BACKEND_URL']=config['backend']
    module=runpy.run_path(str(Path(__file__).with_name('mcp')/'pack_server.py'))
    if not os.environ.get('NEYVIA_PACK_SESSION'):
        # A harness that names its conversation (Claude Code) shares that chat with its MCP server.
        if not module['harness_session']():
            parser.error('Set a unique NEYVIA_PACK_SESSION once for this chat and keep it for every call')
        os.environ['NEYVIA_PACK_SESSION']=module['harness_session']()
    module['BaseServer'].tools.__globals__['MOD_OWNS_TOOLS']=False
    server=module['Server'](module['Backend']())
    try:
        if args.answer_file: args.answer=read_text(args.answer_file).strip()
        arguments=parse_arguments(read_text(args.arguments_file) if args.arguments_file else args.arguments) if args.operation == 'call' else {}
        server.tools()
        if args.operation == 'list': result={'tools':server.tools()}
        elif args.operation == 'call': result=server.call(args.tool,arguments)
        else:
            values={'context':{'query':args.query},'inbox':{'after':args.after},'report':{'state':args.state,'answer':args.answer,**({'agents':json.loads(args.agents)} if args.agents else {}),**({'waitingOn':args.waiting_on} if args.waiting_on is not None else {})}}
            result=server.call('pack_'+args.operation,values[args.operation])
    except (ValueError,OSError) as exc: result={'isError':True,'error':str(exc)}
    print(json.dumps(result,indent=2,ensure_ascii=False));return 1 if result.get('isError') else 0


if __name__ == '__main__': raise SystemExit(main())
