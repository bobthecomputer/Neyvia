---
name: neyvia-agents
description: "Other agents: hand part of the work to a helper, wait for it, message or read a chat, see who is working, run a team. Never start an agent from the shell yourself. Every job with a call ready to send, and the manuals behind it."
---

Call Neyvia's `agents` tool with the job in `do` and its inputs beside it. Each line is a call ready to send:

- {"do": "start", "brief": "Read src/app.py and list every unused function. Change nothing.", "agent": "codex", "title": "Unused functions"} also: delegate, spawn, new helper, hand off
- {"do": "wait", "id": "hlp-448a65b06304", "seconds": 240} also: wait for helper, helper result, result
- {"do": "helpers"} also: list helpers, my helpers, helper status
- {"do": "stop", "id": "hlp-448a65b06304"} also: stop helper, cancel helper
- {"do": "message", "to": "external:codex:my-pc:01a2", "text": "The port changed to 5174."} also: tell, send to, send message, ask another chat
- {"do": "read", "childId": "external:codex:my-pc:01a2", "limit": 20} also: read chat, thread, what did it say
- {"do": "working"} also: who is working, running, overview, status
- {"do": "limits"} also: quota, plan usage, capacity
- {"do": "chat", "prompt": "Review the README", "requestId": "readme-review-1"} also: new chat, new session
- {"do": "team", "goal": "Make the title screen", "roles": [{"role": "director", "task": "Choose the direction"}, {"role": "builder", "task": "Build it"}]} also: start team, roles
- {"do": "board", "teamId": "team-1"} also: team board
- {"do": "post", "teamId": "team-1", "note": {"to": "all", "text": "Frames are ready"}} also: post to team
- {"do": "parallel", "repo": "C:/Projects/app", "goal": "Ship search", "tracks": [{"id": "api", "title": "API", "brief": "Add the search route", "agent": "codex"}]} also: worktrees, parallel workers, branches
- {"do": "parallel status", "run": "run-1"} also: parallel state

A call that misses something comes back filled in, ready to send. `used` names the exact tool that ran; tools_describe gives its full inputs.

A helper is a chat linked under yours and works at this chat's own permission level; an outside chat's helpers read only unless you send permissionMode="workspace". The same start sent again within ten minutes returns the first helper.

Without MCP, send the same call through the command bridge at the end of the installed pack instructions: `<bridge> call --tool agents --arguments '{...}'`.

## Manuals

Load one only when the task needs more than the lines above: `find` with {"do": "manual", "id": "<id>"}, or `cl` with lines `help("<id>")`.

- agents: Start and follow Neyvia chats: owner chats take priority, helpers yield, failures keep their reason and Try again. Inspect, stop or restore running work through its owner.
- antigravity: Gemini on the Google AI Pro/Ultra subscription through Google's official Antigravity ACP agent, off until the person accepts the stated risk.
- autopilot: Intent-driven scoped runs with executable per-ask receipts.
- chat-folders: Start without a folder, match a project, create a folder, and correct the next working folder.
- conductor: Goal to routed task tree, review, durable execution and verifier receipts.
- gemini: Gemini through Google: Sign in with Google (the person's own Desktop OAuth client) or an AI Studio key, models and observed limits, native chats.
- handoff-recovery: Reviewed handoff intake, stale-write reconciliation, judgement stops and scoped Files restoration.
- main-chat-work: Use orchestration when the owner asks for a plan. For script or hand-off work, or when told to proceed, do the work yourself if helpers are unavailable; never wait for an approval click.
- mission-plan: Sectioned plan, separate worktrees, Claude builders, Codex verification and plan hold.
- mission-timeline: Mission activity timeline: goal received, work distributed, issue detected, correction verified and ready for review, from durable records only.
- model-routing: Model choices for each chat step, stepping up when stuck, handing back, measured costs and off switches.
- nightshift: Work on its own: hand off tasks with budgets and evidence; start, stop, inspect and read the recap. Night Shift is no longer a separate mode: a chat waiting on the person decides the safe part itself while they are away (neyvia.waiting.check).
- nightshift-loop: Night Shift overnight: capacity resume, contract-verified repairs, the morning recap and the self-improvement loop.
- orchestra: Orchestration in the chat: a confirm card with model, effort and step choices, then live sub-agent cards you can open, read and message.
- orchestration-plans: Mission plan checks: task order, approvals, chosen skills, the compiled plan hash and the context each step sees.
- parallel: Parallel Git worktrees, connected workers, inbox questions, ordered merge conflict resolution and safe settlement.
- sidebar: Transcript agent trees, event-based lanes and local semantic preview/confirm/undo.
- team: Team: agents in roles (director, builder, detail, critic) on any model working live on one shared board, with frame-bound hand-offs and redirects that never stop anyone.
- toolbelt: Per-model toolbelts: each model gets the tools that worked best for it (own, family or everyone's measured results), shown in the picker and first in its chats.

<!-- Generated by scripts/build_claude_plugin_skills.py from config/neyvia_tool_doors.json and the manuals. -->
