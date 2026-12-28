# Neyvia in every harness

Settings → Connections, each runtime's details, and the new-chat agent picker
have **Add Neyvia to …**, update and remove controls. They call the same installer
as:

```sh
neyvia mods install codex
neyvia mods install cursor --project /path/to/project
neyvia mods list
neyvia mods update
neyvia mods remove codex
```

For a source checkout, use `node scripts/neyvia-cli.mjs mods …` or
`uv run python scripts/run_grant_agent_cli.py mods …`. An installation talks to the
Neyvia that runs on this PC, so start Neyvia first. `--home /tmp/pack-proof` isolates
an installation; `--backend http://127.0.0.1:48500` selects a scratch Neyvia.
`NEYVIA_MODS_HOME` is a host-side override for a scratch backend's installer.
It is never accepted from a browser or model payload.

`plugins/neyvia-core` owns the reviewed routes, stdlib MCP transport, command
bridge and generated neutral skills. The desktop backend owns the registry,
manuals, CL checks, project memory, standing corrections, approvals and local
session authentication. The Claude adapter bundles a generated private copy of
the transport so installing just its plugin folder still works. Its existing
hook files and launch policy remain intact.

Generate the common skills and all 17 route ledgers/instructions with:

```sh
uv run python scripts/build_harness_mods.py
uv run python scripts/build_harness_mods.py --check
uv run python scripts/build_claude_plugin_skills.py
uv run python scripts/build_claude_plugin_skills.py --check
```

Both builders use the same authored manual catalog. A per-harness parity file
includes **every registered tool** as routed, natively excluded with a reason,
or unavailable with a missing prerequisite. A route remains discoverable when
its provider is missing; the live backend returns the prerequisite. The LAYA,
task-loop and craft judges are routed, and so are the judge's checkpoint, contest
and quick look; each ledger says which of them its harness reaches.
Native workspace/terminal access remains with the harness; Python through its
terminal is not a shared persistent notebook.

## Documented adapters and local proof

| Harness | Connection | Instructions and skills | Local verification |
| --- | --- | --- | --- |
| Codex | `~/.codex/config.toml`, `mcp_servers.neyvia`; merged `~/.codex/hooks.json` prompt hook | `~/.codex/AGENTS.md`, `~/.agents/skills` | `codex mcp list --json`; review/trust the exact Neyvia hook in `/hooks`; connect the installed server with an MCP client |
| Claude Code | `~/.claude.json`, `mcpServers.neyvia` | `~/.claude/CLAUDE.md`, `~/.claude/skills`; native mod hook source bundled for compatible launches | `claude mcp list`; verify a Neyvia-launched native mod session with the existing parity proof |
| OpenCode | `~/.config/opencode/opencode.json`, `mcp.neyvia` | user `AGENTS.md`, `skills/`, `plugins/neyvia.ts` in the same config directory | `opencode mcp list`; start a session and verify automatic context/reports |
| Grok Build | `~/.grok/config.toml`, `mcp_servers.neyvia`; personal `hooks/neyvia.json` | `~/.grok/AGENTS.md`, `~/.grok/skills` | `grok mcp doctor neyvia --json`, `grok inspect`; verify hook reports in a real turn |
| Hermes | `~/.hermes/config.yaml`, `mcp_servers.neyvia` | project `AGENTS.md`, user `~/.hermes/skills` | `hermes chat`; list Neyvia tools, call `pack_context`, send a report |
| Cursor | `~/.cursor/mcp.json`, `mcpServers.neyvia` | project `.cursor/rules/neyvia.mdc`, user `~/.cursor/skills` | Open Cursor in the chosen project; enable the configured server and call `pack_context` |
| Kimi Code | `~/.kimi/mcp.json`, `mcpServers.neyvia` | project `AGENTS.md`, project `.agents/skills` | `kimi mcp test neyvia`; read the project's instructions and use the installed tools |
| gptme | `~/.config/gptme/config.toml`, named `mcp.servers` entry; client enabled and auto-started | project `AGENTS.md`, project `.agents/skills` | `gptme-util mcp list`, `gptme-util mcp test neyvia` |
| OpenClaw, pi | project instructions and skills; local Python command bridge | Registry-declared project roots | Run the installed `client.py context`; verify actual skill discovery locally. No native MCP client is assumed. |
| Prime Agent, DeepSeek Harness, Rook, Wallbreaker | project instructions and skills; local Python command bridge | Registry-declared project roots | Run the installed `client.py context`; verify local command permission and instruction/skill loading in the real runtime. Native workspace mappings remain explicitly unavailable. |
| Neyvia Native, Neyvia Hybrid | Already built in | Existing native manuals, tools and permissions | No separate installation required |

Format references are recorded in every ledger:
[Codex](https://developers.openai.com/codex/mcp/),
[Claude](https://code.claude.com/docs/en/mcp),
[OpenCode](https://opencode.ai/docs/mcp-servers/),
[Grok MCP](https://docs.x.ai/build/features/mcp-servers),
[Grok hooks](https://docs.x.ai/build/features/hooks),
[Hermes MCP](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp/),
[Hermes context](https://hermes-agent.nousresearch.com/docs/user-guide/features/context-files/),
[Cursor](https://cursor.com/docs/context/mcp),
[Kimi](https://moonshotai.github.io/kimi-cli/en/customization/mcp.html),
[gptme](https://gptme.org/docs/mcp.html), and
[pi skills](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md).

## Outside sessions and honest degradation

`pack_context` returns the CL primer, scope-bound provider-exportable memory and
standing corrections. `tools_search` → `tools_describe` → `tools_call` provides
live schemas and the same owner CL/effect checks as Neyvia. The pack does not
change models, provider routing, permissions, approvals or plan limits.

`pack_report` creates a normal sidebar chat labelled with the outside harness.
A reply in that chat queues text; it **does not launch another model**.
`pack_inbox` delivers oldest messages first and returns a conversation-bound
acknowledgement cursor. Repeating without acknowledgement redelivers them.
The session's project binding cannot change. Reports record what the agent said,
not an assertion that its checks passed. Tools and memory use the same bound
project, including CL calls.

Without native session metadata, a generic MCP connection has one sidebar link
per server process. Set `NEYVIA_PACK_SESSION` to a unique stable id to keep it
across restarts. OpenCode's plugin uses its actual session id; Grok's hooks use
its actual session id. Their automatic reports may be separate from a generic
MCP connection's lifecycle aliases. All use the same durable report/inbox path.

OpenCode refreshes context and messages through its documented system-transform
plugin and reports real final text when available. Grok's passive hooks can
report lifecycle/tool events; their stdout cannot inject prompt context. Codex's prompt hook refreshes context and messages after the owner trusts its
exact definition in `/hooks`; the installer never writes hook trust or bypasses
it. Until trusted, the written instructions apply. Other
adapters rely on written instructions to fetch context, poll messages, check
completion and report proof. There is no simulated stop gate, automatic edit
tracking or guaranteed mid-tool steering where the harness does not supply it.

A harness without MCP can run the installed bridge. Its instructions end with the
full command for this computer, after "Installed command bridge:"; here it is
`<bridge>`:

```sh
export NEYVIA_PACK_SESSION=my-unique-chat-id
<bridge> context --query "the task"
<bridge> call --tool tools_search --arguments '{"query":"memory"}'
<bridge> inbox
<bridge> report --state idle --answer "actual result and proof"
```

## Files, updates and removal

A receipt under `~/.neyvia/mods` lists every managed path. Structured edits own
only `neyvia`'s server entry; JSONC comments, TOML/YAML comments, other servers
and permission settings survive. Instructions own marked blocks. Skills and
scripts own exact hashes. Shared user connections/skills survive removal from
one of several projects. Editable config values are not shown in the UI.

Installation preflights every change before writing. A cross-process lock,
atomic replacements and recovery journal support interrupted installs. A
changed owned file refuses without partial effects; it is never overwritten or
deleted to make an update pass. The next install, remove or Neyvia start undoes
an interrupted write by itself, for every pack; `neyvia mods recover` does it at
once. A settings file its agent saved since then keeps those changes and loses
only the entry that write had added.
Remove is idempotent and removes empty owned directories. User changes outside
the pack's keys/blocks remain.

Starting a new Neyvia build refreshes every installed receipt, including
project installs. It does not download or update harness runtimes. Update
conflicts appear on the card and can be retried after resolving the edited file.

## Reproduce the cloud proof

Start the scratch backend, then:

```sh
python scripts/prove_harness_mods.py --backend http://127.0.0.1:48500
```

This installs all packs in a scratch home, captures valid native config files,
checks Codex's actual config loader and OpenCode's actual MCP connection, lists
MCP tools and calls real context, CL-primer and project-memory handlers. It also
calls the real Python command bridge for all six bridge adapters. No paid model
conversation is involved. The remaining harnesses need the local checks above;
parsing their documented files is not presented as a real runtime launch.
