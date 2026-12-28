# Neyvia Operator Guide

This guide is for the person who installs, verifies, and releases Neyvia. For
everyday use of the app, read the [Neyvia guide](NEYVIA_GUIDE.md).

## Install

On a new machine you need Git, Node.js 22.12 or newer and [uv](https://docs.astral.sh/uv/), which
brings a suitable Python (3.12 to 3.14) when the machine has none. Clone the repository and run
`npm run neyvia`: the first launch installs the npm packages, creates `.venv` for the backend,
builds the UI and opens the workspace.
`npm run setup` stops after the install and build. `--no-install` skips the dependency check,
and `NEYVIA_BACKEND_PYTHON` points the launcher at another interpreter.

`npm run installer` builds the Windows installer from the checkout for testing on this PC (Rust
toolchain required). Its backend bundle is staged in dogfood mode: registered module files the
snapshot lacks, or whose registry hash is stale, are listed in `backend-bundle-manifest.json`
instead of failing the build. The signed release (`publish-desktop-release` workflow) stays
strict. The installed app pip-installs the hash-pinned `src-tauri/resources/backend-requirements.txt`
into `%LOCALAPPDATA%\Neyvia\runtime\venv`; regenerate it from `uv.lock` whenever dependencies change:
`uv export --frozen --no-dev --extra pdf --extra cl --no-emit-project --format requirements-txt -o src-tauri/resources/backend-requirements.txt`.
On start the installed app runs its backend as the PC service on `127.0.0.1:47881` (chats, models, connections
and other devices go through it) and logs to `%LOCALAPPDATA%\Neyvia\logs\pc-service.log` (on a Mac
`~/.neyvia/logs`); the window's own log is `desktop.log` beside it. After an update it replaces a service the
previous version left running, as soon as no chat, mission or task works in it. When the service cannot start, the
window says why and offers **Try again**. Chats and settings live in `%LOCALAPPDATA%\Neyvia\workspace` (on a Mac
`~/Library/Application Support/Neyvia/workspace`), never among the program's files: data an older version kept in
its `backend` folder is copied there once, compared, and then used; the old copy stays. Local add-ons under **Extra downloads** in Setup copy files out of
the installed backend; rerun `python scripts/package_onboarding_packs.py` whenever those files change.
Setup, the four tutorials (Beginners, Intermediate, Advanced, Game making) and the two longer tours sit under
Settings → **Updates and help**, and in the launcher (`Ctrl+K`, "tutorial" or "setup"). Setup's second screen offers
things to ask for with one tap; the same four tutorials are under **More walks and downloads** there. The pick is
saved as the setup tier.

Runtimes keep themselves current: the backend updates OpenClaw, Hermes and OpenCode when a newer
release exists. A release that needs a newer Node than this machine has is skipped and the
receipt (`.agent_control/runtime_update_preflight.json`) says which Node it wants; the
installed version keeps working. OpenClaw's current releases need Node 24.22 or newer.

## Launch

| Situation | Command |
| --- | --- |
| Source checkout, web workspace | `npm run neyvia` |
| Install and build only | `npm run setup` |
| Build the Windows installer from this checkout | `npm run installer` |
| Installed package | `npm exec -- neyvia` |
| Build the web UI and serve it with the backend | `npm run web:serve` |
| Desktop app while developing | `npm run tauri:dev` |

The launcher waits for the backend health route before it opens `/control`. The
startup screen stays up until the conversation list has loaded; if the page's
code cannot load it says so, tries again by itself and offers **Retry now** instead of a blank window.

## Before you trust a long run

Do this once on every new machine:

1. Open **Connections** (Settings → **Connections**, or `Ctrl+K`
   "connections"). It lists every agent app, key and local model with its real
   state and what it needs. Press **Connect** on at least one line; a line says
   **Connected** only after one tiny real chat with a tool call has worked (open
   the line, **Test it again** runs it again).
2. Confirm `uv` is present and every runtime you rely on for unattended runs
   reads ready there. A missing or failing runtime says why on its line.
3. Choose where new chats work: the folder button of a new chat, or
   Settings → Basics → **When I don't choose a folder**.
4. Run one small proving task before an unattended long run.

If the runtimes you need do not read ready in Connections, the machine is not
ready for unattended work.

## First proving task

1. Open a chat in the project you want to change, press **+** beside the message
   box and choose **Split this between agents**. The plan opens inside the chat.
2. Give a bounded goal, for example: *Tighten the desktop launch path and record
   proof for the changes.*
3. Name the checks that prove it worked: your project's own tests, or for a change
   to Neyvia `npm run frontend:build`.
4. Pick the model, effort and steps on the card, then **Save and start**. Each
   helper gets a live card in the chat that you can open, read and message; each
   reply lists its thoughts and tool calls in order, and file edits show their diff.
5. Restart the app mid-run once and confirm the work resumes where it left off.

The first task should show that Neyvia plans and executes without losing the
thread, that proof is visible, that approvals are understandable, and that a
restart does not break continuity.

## Work while you're away

**Work on its own** in the sidebar takes whole tasks with a budget, and each ends
with its proof. A chat that needs you while you are away decides the safe part
itself and says what it chose; money, access, taste and physical steps still wait.
When you come back, **Activity** shows what ended since you last looked.

## Proof-bearing mission packs

Some mission packs finish only with verifiable artifacts, never with a
convincing answer alone:

- **Source research** reads several source types and must produce the artifact
  files, a parseable manifest of consulted sources, valid screenshots, and an
  accepted verifier receipt linked to those files. `blocked` is the correct
  result when a browser, sign-in, model, or source reader is unavailable.

## Working on Neyvia itself

1. Run `npm run tauri:dev`, or `npm run frontend:dev` with the backend running.
2. Validate real behavior against the live backend.
3. To review waiting, failed and interrupted states, open `/control?fixtures=1`
   in the dev server. [Working on the interface](LIVE_UI_DEVELOPMENT.md) has the rest.
4. After each meaningful UI pass, run `npm run test:frontend` and
   `npm run frontend:build`. The public source has only the Python tests a release
   runs. In a checkout with the whole `tests` folder, also run
   `uv run python -m pytest tests -q`, or `npm run verify:desktop`, which runs them
   and builds the desktop app.
5. If the pass changes the composer, sidebar, or settings, walk the tutorial
   paths again (Settings → **Updates and help** → **Tutorials**), update
   `web/src/neyvia/next/nxTutorialPaths.js` when a control moved, and update the
   [Neyvia guide](NEYVIA_GUIDE.md) so both still match the app. The contract
   `onboarding.tutorial-paths` in `manuals/onboarding.manual.json` fails when a
   step points at a control no component renders or runs an action the shell
   does not know.

## Release bar

Do not call a machine ready for unattended use unless:

- at least one agent is connected and **Connections** shows the runtimes you
  need as ready;
- one real proving task has run, with visible and coherent proof;
- a restart mid-run resumed correctly.

Do not release a change to Neyvia itself unless `npm run verify:desktop` passes in a
checkout with the whole `tests` folder.
