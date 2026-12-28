"""Small model-facing core; full catalogs remain behind discovery."""
from __future__ import annotations

from .cl.protocol import primer_context
from .tool_doors import welcome

INSTRUCTIONS = primer_context() + "\n" + welcome().strip()

def core_tools(*, plugin=False, ask_user=False):
    def row(name, description, properties=None, required=None, read=True):
        return {"name": name.replace("neyvia.", "").replace(".", "_") if plugin else name,
                "description": description,
                "inputSchema": {"type":"object", "properties":properties or {}, "required":required or [], "additionalProperties":False},
                "annotations":{"readOnlyHint":read}}
    from .neyvia_cl import ABOUT
    text = {"type":"string"}
    from .tool_doors import READ_DOORS, described, table
    # The doors stand in front of every other tool (tool_doors.py); the rest load on search, describe or an exact name.
    rows = []
    for name in table():
        description, schema = described(name)
        rows.append({**row("neyvia." + name, description, read=name in READ_DOORS), "inputSchema": schema})
    rows += [
        row("neyvia.cl", ABOUT,
            {"lines": text, "actionId": text}, ["lines"], False),
        row("neyvia.tools.search", "Find the tool for a job in plain words: the doors that do it with a call ready to send, then exact tools and when to use each.",
            {"query":text,"limit":{"type":"integer","minimum":1,"maximum":20}}, ["query"]),
        row("neyvia.tools.describe", "One exact tool's inputs, its call target and a worked example call.", {"name":text}, ["name"]),
    ]
    if plugin:
        rows += [row("neyvia.tools.call", "Call a discovered neyvia.* tool; existing approvals apply.",
                    {"tool":text,"arguments":{"type":"object"}}, ["tool","arguments"], False),
                 row("neyvia.state", "Observe current project, panes and app state.")]
    else:
        rows += [row("neyvia.native.call", "Call a native tool by exact ID. Reuse stable actionId for mutations.",
                    {"toolId":text,"arguments":{"type":"object"},"actionId":text}, ["toolId","arguments"], False),
                 row("neyvia.tools.invoke", "Call a described deferred managed gateway; original authority checks apply.",
                    {"tool":text,"arguments":{"type":"object"}}, ["tool","arguments"], False),
                 row("neyvia.access.context", "Observe this run's effective permissions and local capabilities."),
                 row("neyvia.actions.inspect", "Recover saved action receipts without replay. CL batch IDs reveal child action IDs; page with after when incomplete.", {"actionId":text,"after":text})]
        if ask_user:
            # Read-only: asking changes nothing in the workspace. A read-only Codex session withholds tools that
            # are not marked read-only, which left read-only chats unable to ask.
            rows += [row("neyvia.ask_user", "Ask a necessary question, then stop for the real reply. Settle routine reversible choices yourself and say what you chose; mark the sensible reversible option '(Recommended)' and with full access Neyvia answers with it at once (status answered: carry on).",
                         {"question":text,"options":{"type":"array","items":text,"maxItems":3},"context":text}, ["question"])]
    return rows

def deferred_tools():
    """Wrapper-owned tools that are absent from the managed server's catalog."""
    return [
        {"name":"neyvia.operations.inspect","description":"Inspect retained verified-operation evidence without replay.",
         "inputSchema":{"type":"object","properties":{"operationId":{"type":"string"},"limit":{"type":"integer"}}},"annotations":{"readOnlyHint":True}},
        {"name":"neyvia.terminal.exec","description":"Execute a bounded local command through the original Native authority gate; reuse actionId.",
         "inputSchema":{"type":"object","properties":{"command":{"type":"string","minLength":1},"shell":{"type":"string","enum":["auto","powershell","python","bash","cmd"]},"cwd":{"type":"string"},"timeoutMs":{"type":"integer","minimum":1,"maximum":3600000},"maxOutputChars":{"type":"integer","minimum":128,"maximum":200000},"stallSeconds":{"type":"integer","minimum":10,"maximum":3600,"description":"Stop after this many seconds with no output and no CPU (default 300)."},"wideScan":{"type":"boolean","description":"Allow a recursive search over a whole drive or the home folder."},"actionId":{"type":"string","maxLength":160}},"required":["command","actionId"],"additionalProperties":False},"annotations":{"readOnlyHint":False}},
    ]
