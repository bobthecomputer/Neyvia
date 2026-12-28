# Neyvia

Keep the agent you like. Use every other one. One setup.

Neyvia is a local workspace for coding agents, their sessions, and the apps they work on. It brings Claude Code, Codex, OpenCode and Neyvia's own agent into one interface on your PC.

Every coding agent is good at something, and each leaves something missing. Useful features are scattered across tools. You end up maintaining several setups, switching between sessions, and building workarounds to connect them. Neyvia brings those pieces together while keeping the agent and sign-in you already use.

## What you can do

### Work with your agents

**Work with your agents together.** Choose agents by their real logos, open sessions beside your work, and follow tasks and subagents. The optional Neyvia mod puts its tools and live status inside Claude Code. Neyvia also installs its skills into Codex.

**Give every agent eleven tools instead of a thousand.** Look, find, change, run, check, make, remember, agents, plan, show and apps. Each one picks the exact tool behind it, repairs small mistakes in a call, and answers a missing input with an example that works. The same eleven work in Claude Code, Codex and Neyvia's own chats, and existing approvals still apply.

**Browse alongside an agent.** The Browser has Search-style controls, and an agent opens its page as a tab beside yours in the desktop app. (Obscura, the background browser for agents, is not part of the download yet.) Agents can inspect a page, act on observed controls, and check the result. Desktop browser takeover still needs release validation.

**Give agents a view of apps.** LAYA is a small local model, built on Laya by Convai Innovations, that reads app screens and learns from verified outcomes. Learned browser, routing and visual checks can avoid repeat model calls. Its model can't be downloaded yet, so for now your chat model does this. The app shows estimated tokens saved; these estimates are not provider-metered savings or a promise about every task.

### Leave it working

**Leave it working.** Under Work on its own, queue whole tasks with limits, and come back to what ended, what it cost and what waits for you. Trust your work folder once so chats do not stop to ask. Start several sessions from one card; one quiet overseer watches them and shows the one thing that needs you. Money, access, taste and anything that leaves your PC still wait.

**Say when an agent should stop.** When a task works, an agent asks Neyvia for one next move: prove it, finish it, keep what still holds when it misread you, improve it, or stop. You choose whether it only finishes or also improves, how much of each plan it leaves, and whether it may do new things unasked.

### Check what was done, and learn from it

**See whether a check means anything.** A passing check only helps if it would have failed without the work. Neyvia can take an agent's change out piece by piece in separate copies, run the check again, and name the lines it would not miss. It does not repeat a check that reaches outside its copy unless someone asks.

**Run manuals, then reuse what worked.** Manuals are executable procedures with checks and receipts. A verified workspace procedure and its plan can run again with no model calls. When Neyvia needs a model, it records that too. Completion checks make the result inspectable before a task is marked done.

**Learn from its mistakes.** A correction you make is kept as a short hint, used the next time, and yours to undo.

### Everyday

**Keep your working tools close.** Files, Notes and PDF support real documents. App Factory can produce a starter app with a live preview and checks. Browse the marketplace, install and remove mods, and use compatibility checks before loading them. Native mobile builds are still being validated.

**Understand usage and choose your surroundings.** Usage shows tokens, cache use, plan windows and API-equivalent prices: a comparison, not your bill. Themes give the workspace different looks. Follow the sun changes supported paired themes through the day, with sunrise and sunset times you control.

**Learn it inside the app.** Learn has short lessons that run on your real screen and point at the real control. Agents get a course of their own, with a check for every lesson.

**Update without losing your place.** The installed app tells you when a new version is ready. It downloads the new installer, checks that it is really from Neyvia and restarts, and your chats and files stay. In a source checkout an update replaces only what changed, starts beside the running app before it takes over, and goes back by itself when it does not start well.

## Install

Download the [Windows installer](https://github.com/bobthecomputer/Neyvia/releases/download/neyvia-v1.0.0/Neyvia_1.0.0_x64-setup.exe). Run it and open Neyvia. The first start downloads what it still needs, so keep the internet connection on; nothing else has to be installed first.

Status: **beta, Windows first**.

The installer is not signed yet, so Windows may say "Windows protected your PC" and name an unknown publisher. If you downloaded it from the link above, choose **More info**, then **Run anyway**. A Windows 11 PC with Smart App Control on can refuse it. Leave that protection on; this beta then does not run on that PC.

Agents keep working when you close the window. To end them too, choose **Quit and stop agents** in the menu of Neyvia's tray icon. Uninstalling also stops them. It keeps your chats and settings unless you tick **Delete the application data**. Even then your apps, your projects and the files in a chat's own folder stay, and it says where they are.

To run Neyvia from its source, get it with [Git](https://git-scm.com/downloads). A copy downloaded as a ZIP file runs too, but cannot update itself:

```bash
git clone https://github.com/bobthecomputer/Neyvia.git
cd Neyvia
```

You also need [Node.js](https://nodejs.org) 22.12 or newer and [uv](https://docs.astral.sh/uv/). uv brings a suitable Python (3.12 to 3.14) when your PC has none:

```bash
npm ci
uv sync --extra pdf --extra cl
uv run python scripts/launch_neyvia.py
```

This installs the Python runtime dependencies, builds the interface, starts the local service and opens Neyvia in your browser. The first source launch may need a few minutes to prepare Python bytecode. For a headless start, add `--no-browser`; use `--port <free-port>` to select a different local port. The launcher waits up to ten minutes; adjust this with `--startup-timeout <seconds>`. The desktop app uses the same service. Install the coding agents you want to connect and sign into their own accounts; availability depends on the agents and optional components you have installed.

To get a newer version, stop Neyvia, run `git pull` in its folder and then the three commands again. Your chats and settings are in the hidden folders `.agent_control` and `.neyvia` of the copy you run.

To go on in another copy of Neyvia on the same computer, stop Neyvia and copy these two folders into it before you start it there. Your chats, what Neyvia remembers and your mods come along, also when you then delete the first copy. A chat without a project goes on in the copied folder. What you allowed for the first copy's folder is not allowed for the new one: Neyvia asks again. If you keep the first copy, its own files stay as they were.

Changes you make to the source while Neyvia runs go in with **Apply update** under Settings > Updates and help. It tries them on a copy in a hidden browser first, so it needs Chrome or Edge on the computer.

There is no Mac download yet. On a Mac with Apple silicon and macOS 14 or newer you can use the source checkout, or build the app from it after `npm ci`: `npm run mac-app` puts `Neyvia.app` in `src-tauri/target/mac`, with its own Python, Node.js and uv inside. Building needs Xcode's command line tools and [Rust](https://rustup.rs), and an app built this way opens on that Mac only.

Public source exports contain no bundled user profile, private sessions or raw evidence. Local credentials and workspace data belong to each user's own installation.

Big working files (its own checks, builds, videos and study documents) go to a folder named `NeyviaRuns`: in your home folder on a Mac or Linux, on drive C: on Windows. Set `NEYVIA_RUNS_ROOT` to keep it somewhere else.

### Stop, start again, remove

This is about a Neyvia that runs from its source. The Windows app has its own ways, described above.

**Stop.** Press `Ctrl+C` in the terminal that Neyvia runs in, or close that window. Closing the browser tab does not stop it. An agent that is still working is cut off. If you start Neyvia again within two hours, it goes on by itself; later, send the chat a message. Codex may finish its answer while Neyvia is stopped.

**Start again.** Open a terminal in Neyvia's folder and run the third command, `uv run python scripts/launch_neyvia.py`. Neyvia opens at <http://127.0.0.1:47880/control> with your chats. The first two commands are needed only after an update.

**Remove completely.**

1. In Neyvia, open Settings > Updates and help > Setup > Extra downloads and switch off **Add Neyvia to my Claude Code** and **Neyvia skills for Codex** if they are on. In Settings > Connections, press **Remove** at every agent you added Neyvia to. Otherwise these parts stay in those programs.
2. Stop Neyvia and restart the computer, so that nothing it started still runs.
3. Delete Neyvia's folder. Files that agents made in chats without a project are in `.neyvia/chats` inside it: copy out what you want to keep.
4. Delete what Neyvia keeps outside that folder. In your home folder these are `.neyvia`, `.neyvia-codex-host`, `.local/state/neyvia`, `.cache/Neyvia` and `NeyviaRuns`. On Windows they are `.neyvia` and `.neyvia-codex-host` in your home folder, `%LOCALAPPDATA%\Neyvia` and `C:\NeyviaRuns`. Not every computer has all of them. Earlier versions also made `.local/home`. Look into `.neyvia/file-cleanup` first: files that a clean-up set aside for you are in there. On Windows, apps you made and installed are in `%LOCALAPPDATA%\Neyvia\Apps`: keep that folder if you still use them. Other copies of Neyvia and the installed app use the same folders, so keep them while you use one of those.

`Neyvia Notes` in your home folder and `Neyvia/Projects` in your Documents hold your own notes and projects. They stay until you delete them yourself. A Mac app you built keeps its data in `~/Library/Application Support/Neyvia`.

## Known limits of this beta

- Windows first.
- 0.1.x installations need a manual reinstall.
- The installed app cannot go back to an earlier version by itself. Install the earlier release again.
- Some automated release checks are still being repaired.
- LAYA's small model can't be downloaded yet. Your chat model makes those small decisions instead.
- The offline speech engine can't be downloaded yet. You can dictate with an OpenAI API key or with your computer's own dictation.
- Making pictures needs Codex, signed in with a ChatGPT plan.

## Learn more

- [Neyvia guide](docs/NEYVIA_GUIDE.md)
- [Operator guide](docs/NEYVIA_OPERATOR_GUIDE.md)
- [Neyvia's own tools](docs/NEYVIA_NATIVE_RUNTIME.md)
- [Working on the interface](docs/LIVE_UI_DEVELOPMENT.md)

## Licence

Neyvia is [MIT licensed](LICENSE), copyright Paul Schmidt de la Brelie.

Third-party components retain their own licences. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) before redistributing a build.

## Credits

Neyvia stands on work by people we are grateful to. Full license texts and notices are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

- [T3 Code](https://github.com/pingdotgg/t3code) by T3 Tools: the GitHub and pull-request flow we learned from.
- [HyperFrames](https://github.com/heygen-com/hyperframes) by HeyGen: the video studio Neyvia runs for agents.
- [browser-use](https://github.com/browser-use/browser-use) by Gregor Zunic: earlier versions used its browser-task code; none is in this one.
- Obscura: the headless browser our agent proofs run on.
- [Laya](https://github.com/NandhaKishorM/laya) by Convai Innovations: the model and code that LAYA is built on, with ModernBERT by Answer.AI, LightOn and others inside.
- cinetic by Leonxlnx: the motion-design skill behind our film work.
- typesafe-ai skill by TypeSafe AI (MIT).
- [cool-retro-term](https://github.com/Swordfish90/cool-retro-term) by Swordfish90: the look behind our terminal theme (ideas only).
- [fframes](https://github.com/dmtrKovalenko/fframes) by its author (dmtrKovalenko): evaluated for release video.
- [Remotion](https://www.remotion.dev): the React video renderer we looked at for release film work.
- [Tauri](https://tauri.app), [React](https://react.dev), [Vite](https://vite.dev), [Tailwind CSS](https://tailwindcss.com),
  [Motion](https://motion.dev), [Lucide](https://lucide.dev), [Phosphor Icons](https://phosphoricons.com),
  [dnd kit](https://dndkit.com), [react-markdown](https://github.com/remarkjs/react-markdown),
  [Fontsource](https://fontsource.org) (Fraunces, Newsreader, Inter, Geist), [Playwright](https://playwright.dev),
  [Pillow](https://python-pillow.github.io), [websockets](https://github.com/python-websockets/websockets),
  [jsonschema](https://github.com/python-jsonschema/jsonschema), [cryptography](https://github.com/pyca/cryptography),
  and [OpenAI Agents SDK](https://github.com/openai/openai-agents-python).
- The Cua Driver project, pinned for Windows computer use.

Thank you to every maintainer and contributor who makes this work possible.
