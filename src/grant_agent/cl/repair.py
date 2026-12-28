"""Read the CL forms agents naturally write, before the host runs a batch.

9 Nov: 146 refused neyvia.cl calls from live chats were sorted by cause. Most were not real mistakes but habits from
Python and shells: print(x), x = call() then G: x[...], G without its colon, goal("..."), describe(...) for help, a
call missing its last ")" and a positional argument after a named one. Each rewrite here is unambiguous, keeps the
agent's intent, and is reported back as an I line, so the agent learns the plain form without losing a turn.

Name repairs that need the loaded catalog (run on an action, a procedure written without run, neyvia. prefixes,
underscores) live in HostContext.resolve_call, which knows the tools and procedures.
"""
from __future__ import annotations

from contextvars import ContextVar
import re

from .parser import CLParseError, NAME, logical_lines, tokenize

# I lines for the current batch: every rewrite or argument repair says what it changed.
NOTES: ContextVar[list | None] = ContextVar('cl_repair_notes', default=None)

# Help under the names agents reach for first.
INTROSPECTION = frozenset({'describe', 'cl.describe', 'neyvia.cl.describe', 'cl_describe', 'neyvia.cl_describe', 'tools.describe', 'neyvia.tools.describe',
                           'procedures', 'search_help', 'help_search', 'manual.describe', 'cl.help', 'neyvia.cl.help',
                           'tools.help', 'docs', 'man'})

_CALL = re.compile(r'(?:do |run )?' + NAME + r'\(')
_ASSIGN = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*(.+)$', re.S)
_BLOCK = re.compile(r'^(for|while|if|elif|else|with|try|except|def|class|import|from|return)\b')
_SHELL = re.compile(r'^(\$[A-Za-z_{(]|Get-|Set-|Select-|Write-|ForEach-|Test-Path|cd |ls |dir |cat |rg |grep |git |npm |python |node |curl )')


def note(text):
    """Record one I line for this batch (no-op outside a batch)."""
    rows = NOTES.get()
    if rows is not None and text not in rows:
        rows.append(text)


def _tokens(text):
    try:
        return tokenize(text, raw=True)
    except CLParseError:
        return None


def _closers(body):
    """The closing brackets a call line is missing at its end, or '' when it is complete or not repairable."""
    tokens = _tokens(body)
    if not tokens:
        return ''
    stack = []
    for token in tokens:
        if token.text in '([{':
            stack.append(token.text)
        elif token.text in ')]}':
            if not stack or stack.pop() != {')': '(', ']': '[', '}': '{'}[token.text]:
                return ''
    if not stack or stack[0] != '(':
        return ''
    # Only a finished last value is closed: a dangling comma, colon or = means the text was cut off mid-argument.
    if tokens[-1].text in {',', ':', '=', '(', '[', '{'}:
        return ''
    return ''.join({'(': ')', '[': ']', '{': '}'}[open_] for open_ in reversed(stack))


def _single_call(text):
    """True when text is exactly one call (optionally run/do) and nothing after it."""
    if not _CALL.match(text):
        return False
    tokens = _tokens(text)
    if not tokens:
        return False
    depth, started = 0, False
    for index, token in enumerate(tokens):
        if token.text == '(':
            depth, started = depth + 1, True
        elif token.text == ')':
            depth -= 1
            if started and depth == 0:
                return index == len(tokens) - 1
    return False


def _literal(text):
    tokens = _tokens(text)
    if not tokens:
        return False
    if len(tokens) == 1:
        return tokens[0].kind in {'string', 'pystring', 'number', 'quantity'} or tokens[0].text in {
            'true', 'false', 'null', 'True', 'False', 'None'}
    return tokens[0].text in '[{' and tokens[-1].text in ']}' and not any(
        token.kind == 'word' and index + 1 < len(tokens) and tokens[index + 1].text == '('
        for index, token in enumerate(tokens))


def _substitute(line, bindings, *, goal):
    """Replace bound names with their values outside strings: literals anywhere, observer calls only inside a G."""
    tokens = _tokens(line)
    if not tokens:
        return line
    edits = []
    for index, token in enumerate(tokens):
        if token.kind != 'word':
            continue
        following = tokens[index + 1].text if index + 1 < len(tokens) else ''
        if following in {'=', ':', '('}:
            continue  # an argument name, record key or call, never a use of the binding
        head, _, attribute = token.text.partition('.')
        kind, value = bindings.get(head, (None, None))
        if kind == 'literal' and not attribute:
            edits.append((token.start, token.end, value))
        elif kind == 'call' and goal:
            text = '(' + value + ')' + ''.join('[' + repr(part) + ']' for part in attribute.split('.') if attribute)
            edits.append((token.start, token.end, text))
    for start, end, text in reversed(edits):
        line = line[:start] + text + line[end:]
    return line


def _first_call(text):
    """(where the first call closes, that call on one line), strings read as strings, or (None, ''). A line break in
    "..." is the \\n it was before the JSON around it was read, and so is a tab; one in a triple-quoted string stays."""
    depth, quote, index, out = 0, '', 0, []
    while index < len(text):
        char, step = text[index], 1
        if quote:
            if char == '\\': step = 2
            elif text.startswith(quote, index): step, quote = len(quote), ''
            elif char in '\n\t' and len(quote) == 1: char, step = {'\n': '\\n', '\t': '\\t'}[char], 0
        elif text.startswith(('"""', "'''"), index): quote = text[index:index + 3]; step = 3
        elif char in '"\'': quote = char
        elif char in '([{': depth += 1
        elif char in ')]}': depth -= 1
        elif char == '\n': char, step = ' ', 0
        out.append(text[index:index + step] if step else char)
        index += step or 1
        if char in ')]}' and not quote and step == 1 and depth == 0: return index, ''.join(out)
    return None, ''


_OPENS = re.compile(r'^\s*(?:[-*\u2022]\s+|\d+[.)]\s+|await\s+|[A-Za-z_]\w*\s*=\s*)*(?:do |run )?' + NAME + r'\(', re.I)


def _whole_calls(text):
    """Calls written over several lines, each on one line; text as it was when there are none."""
    lines, out, joined, tabbed = text.splitlines(), [], False, False
    while lines:
        line = lines.pop(0)
        if _OPENS.match(line) and '\t' in line and _first_call(line)[0]:
            end, one = _first_call(line)
            line, tabbed = one + line[end:], True
        if _OPENS.match(line) and lines and _first_call(line)[0] is None:
            rest = '\n'.join([line, *lines])
            end, one = _first_call(rest)
            if end is not None and '"""' not in one and "'''" not in one:
                tail, _, after = rest[end:].partition('\n')
                line, lines, joined = one + tail, after.splitlines(), True
        out.append(line)
    said = (['a call is one line: joined it (a line break inside "..." is written \\n)'] if joined else []) + (
        ['a tab inside "..." is written \\t'] if tabbed else [])
    return ('\n'.join(out), said) if said else (text, [])


def _dressed(line):
    """(the call without what people write around one, what follows it on the same line): a list bullet, await, Do,
    a trailing ; or comment, a bare done. The same line comes back when there is nothing around it."""
    plain = re.sub(r'^(?:[-*\u2022]\s+|\d+[.)]\s+|>>>\s*|await\s+)+(?=(?:do |run )?' + NAME + r'\(|G\b)', '', line)
    plain = re.sub(r'^(?:Do|DO|Run|RUN)\s+(?=' + NAME + r'\()', lambda found: found.group().lower(), plain)
    if plain.rstrip(';. ') in {'done', 'help', 'plan'}:
        return plain.rstrip(';. ') + '()', ''
    end = _first_call(plain)[0] if _OPENS.match(plain) else None
    rest = plain[end:].strip() if end else ''
    if rest.startswith((';', ',', '#', '//')):
        after = rest.lstrip(';, ').strip()
        return plain[:end], '' if after.startswith(('#', '//')) else after
    return plain, ''


_SHOW = re.compile(r'^(?:do |run )?(?:show|view|open|expand|print|read)\(\s*(?:ref\s*=\s*)?["\']?@?([hr]\d+)["\']?\s*\)$')


def _contains(goal):
    """`A contains B`, the way it is said, as `B in A`; None for anything with a second condition in it."""
    tokens = _tokens(goal) or []
    words = [token for token in tokens if token.kind == 'word' and token.text in {'contains', 'and', 'or', 'not', 'in'}]
    if [token.text for token in words] != ['contains'] or any(token.text in {'==', '!=', '<', '>', '<=', '>='} for token in tokens):
        return None
    left, right = goal[:words[0].start].strip(), goal[words[0].end:].strip()
    return right + ' in ' + left if left and right else None


def _unwrap_print(body):
    match = re.match(r'^print\s*\((.*)\)\s*$', body, re.S) or re.match(r'^print\s+(.+)$', body, re.S)
    return match.group(1).strip() if match else None


def rewrite(text):
    """Return (text, notes): the batch in plain CL, with one I line per rewrite. Unparseable text is returned as is."""
    if not isinstance(text, str) or not text.strip():
        return text, []
    text, notes = _whole_calls(text)
    try:
        sources = list(logical_lines(text))
    except CLParseError:
        return text, notes
    out, bindings, in_block, changed = [], {}, False, False
    sources.reverse()
    while sources:
        raw = sources.pop()
        line = raw.strip()
        indent = len(raw) - len(raw.lstrip(' '))
        if not line or line.startswith('--'):
            out.append(raw)
            continue
        if line.startswith(('#', '```')):
            changed = True  # a comment or a code fence: nothing to run and nothing to explain
            continue
        plain, after = _dressed(line)
        if plain != line:
            if after: sources.append(after)
            if not any(said.startswith('one call per line') for said in notes):
                notes.append('one call per line with nothing around it: ran ' + plain[:100])
            raw = line = plain
        if in_block and indent:
            continue  # body of a Python block already reported
        in_block = False
        if _BLOCK.match(line) and line.rstrip().endswith(':'):
            in_block = True
            notes.append('CL has no loops or blocks (' + line[:40] + '); every call prints its whole result, so read it there')
            continue
        saved = _SHOW.match(line)
        if saved:
            line = 'project(ref=' + saved.group(1) + ')'
            notes.append('a saved result is shown in full by ' + line)
        printed = _unwrap_print(line)
        if printed is not None:
            if printed in bindings or not printed:
                notes.append('print(' + printed[:30] + ') is not needed: each call prints its result when it runs')
                continue
            if not _CALL.match(printed):
                notes.append('print is not CL and ' + printed[:30] + ' is not a call; each call prints its own result')
                continue
            notes.append('print(...) is not needed: ran the call inside it, its result is printed')
            line = printed
        bare = re.sub(r'^run\s+', '', line)
        if bare in bindings:
            notes.append(bare + ' was shown when its call ran; a bare name is not a statement')
            continue
        goal = re.match(r'^goal\s*\(\s*(?:[A-Za-z_]+\s*=\s*)?("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')\s*\)\s*$', line)
        if goal:
            import ast
            line = 'G: ' + ast.literal_eval(goal.group(1))
            notes.append('goal("...") is written G: <expression>')
        elif re.match(r'^G\s*=(?!=)', line):
            line = 'G: ' + line.split('=', 1)[1].strip()
            notes.append('G = <expression> is written G: <expression>')
        elif (re.match(r'^G\s+\S', line) and not re.match(r'^G(?:\s+[\w.-]+)?\s*:', line)
              and not line.startswith('G-')):
            line = 'G: ' + line[1:].strip()
            notes.append('a G line needs its colon: G: <expression>')
        said = _contains(line[2:]) if line.startswith('G:') else None
        if said:
            line = 'G: ' + said
            notes.append('A contains B is written B in A')
        generic = re.match(r'^((?:[A-Za-z_]\w*\s*=\s*)?)(?:run\s+|do\s+)?(?:tool|call|invoke|native)\s*\(\s*["\']([A-Za-z_][\w.-]*)["\']\s*,?\s*(.*)$', line, re.S)
        if generic:
            # tool("terminal.exec", {...}): the generic JSON tool-call shape; the host reads the object as arguments.
            line = generic.group(1) + generic.group(2).removeprefix('neyvia.') + '(' + generic.group(3)
            notes.append('tool("name", {...}) is written name(field=value): ran ' + generic.group(2))
        if re.match(r'^run\s+[A-Za-z_]\w*\s*=(?!=)', line):
            line = line[4:]
        assigned = _ASSIGN.match(line) if not line.startswith('G') else None
        if assigned:
            name, value = assigned.group(1), assigned.group(2).strip()
            value = _unwrap_print(value) or value
            if _single_call(value):
                bindings[name] = ('call', re.sub(r'^(?:run|do)\s+', '', value))
                notes.append(name + ' = <call>: ran the call (its result is printed and kept as a ref such as h1); '
                             'in a G the name reads the observer again')
                line = value
            elif _literal(value):
                bindings[name] = ('literal', value)
                notes.append(name + ' = ' + value[:30] + ': put the value in place of ' + name + ' in later lines')
                continue
        is_goal = line.startswith('G') and re.match(r'^G(?:\s+[\w.-]+)?\s*:', line) is not None
        if bindings and (is_goal or _CALL.match(line)):
            line = _substitute(line, bindings, goal=is_goal)
        if _CALL.match(line) and not _single_call(line):
            # agents.work_state(...)["status"]: a field read after a call. The call prints its whole result; run it.
            tokens = _tokens(line)
            depth, end = 0, None
            for token in tokens or []:
                if token.text == '(':
                    depth += 1
                elif token.text == ')':
                    depth -= 1
                    if depth == 0:
                        end = token.end
                        break
            rest = line[end:].strip() if end else ''
            if end and re.fullmatch(r'(\[[^\]]*\]|\.[A-Za-z_]\w*)+', rest):
                notes.append('a field read after a call (' + rest[:30] + ') is not CL; ran the call, its whole result is printed')
                line = line[:end]
        if _CALL.match(line):
            missing = _closers(line)
            if missing:
                line += missing
                notes.append('closed the call with ' + missing + ' (it ended without it)')
        out.append(' ' * indent + line if line.startswith(('E ', 'D ')) else line)
    rewritten = '\n'.join(out)
    return (rewritten, notes) if notes or changed else (text, [])


def shell_hint(lines):
    """The corrected call for shell lines sent to neyvia.cl, or ''."""
    shell = [line for line in lines if _SHELL.match(line)]
    if not shell:
        return ''
    import json
    command = '; '.join(line.strip() for line in shell)
    return (' Shell lines are not CL: run them as one command, do terminal.exec(command=' + json.dumps(command[:300])
            + '). To read files use workspace.read(path=...) or workspace.search(query=...).')
