# Neyvia inside Claude Code

Both the native mod hooks and standalone MCP expose the reviewed routes in
`parity.json`. Each registered tool has an exact route or a reasoned native
file/terminal exclusion. Discovery includes unavailable tools: the owning
backend reports the missing prerequisite instead of silently dropping a feature.

## Discover and call

- Native mod: ToolSearch for `mcp__neyvia__<name>`, then call it.
- Standard MCP (on by default): ToolSearch for
  `mcp__plugin_neyvia_neyvia__<name>`, then call it.
- `neyvia.image.jobs` becomes `image_jobs`. Tools outside the `neyvia.` namespace
  have a `native_` prefix, e.g. `preview.inspect` becomes `native_preview_inspect`.
- `tools_search`, `tools_describe`, and `tools_call` retain compact discovery.
  Native hooks call their generic target `toolName`; standalone MCP calls it `tool`.
- Skills are generated for the entire manual index and supplementary CL/Markdown
  references, with family-specific chapters and tool names. `neyvia-lab` remains
  the alias for `hill-climb`; the hand-authored study-document skill is preserved.

A launcher may set `NEYVIA_MCP=0` only when native hook registration is verified.
The plugin MCP command uses NEYVIA_PYTHON when supplied by Neyvia, otherwise
Python from PATH. Claude Code expands the configuration variable; no shell is used.

## Host routes

All routes are loopback-only and use Neyvia's existing local-session or scoped
mod-token authentication. GET `/api/ui/claude-code/mod/catalog` serves the same
catalog as bootstrap. POST `/api/ui/claude-code/mod/tool` handles both transports,
including project-scoped memory. Bootstrap, state, inbox, report and stop retain
plan-29 session identity, caching and plan-limit behavior.

Every effect still passes the owner CL gateway with its original permissions.
An agent cannot answer approvals, impersonate a person's click, widen nested CL
scope, or start another provider to evade its own plan limit. Image generation,
asset packs, video rendering, RSI, Night Shift and device transfers are routes,
not a grant to spend, install, connect, publish, or change owner policy. A tool
may return an observed-goal recovery, approval request or unavailable reason.
Use that response; never turn it into a claimed successful output.

## Native exclusions

Only the exact entries and reasons in `parity.json/nativeExclusions` are omitted:
local workspace file/search/edit/git and terminal/Python execution use Claude
Code's own file and Bash tools under its permission rules. Neyvia's Files UI
(including Recycle Bin and Undo), Notes, previews, browser, research, memory and
all other registered families remain exposed. Approve/decline are human HTTP
controls and are never registered model tools.

## Keeping compatibility

Run `python scripts/build_claude_plugin_skills.py`, then `--check`.
Run the `mod.parity.complete` CL contract via `grant_agent.proofs_mod_parity.self_check`.
A new registered tool needs a reviewed manifest route (or an exact native
file/terminal exclusion with a reason). A new manual needs a generated current
skill. Missing routes, stale skills, name collisions and stale manifest entries
fail the contract. `plans/35-mod-parity.md` contains the complete audit and the
headless Claude acceptance evidence. Provider availability and a successful
representative call do not claim that every effect was exercised.

## Shared pack core

The executable stdlib MCP transport and reviewed policy now live in
`plugins/neyvia-core`. This adapter keeps a generated self-contained copy under
`core/` so a Claude plugin-only installation does not depend on a sibling
checkout. `scripts/build_claude_plugin_skills.py --check` checks that copy too.
The native hook files and launch permissions retain their existing behavior.

The same authored manuals also generate neutral skills and per-harness
instructions/parity through `scripts/build_harness_mods.py --check`.
`neyvia.mods`, `neyvia.mods.inspect` and `neyvia.mods.session` expose pack
management and outside-session linking through this adapter as well. See
`plugins/harness-mods/README.md` for supported scopes, limitations and local
proof commands. Standalone installs made by the pack installer use the neutral
backend entrypoint; the existing Claude transports keep their original routes.
