---
name: neyvia-check
description: "Check work before calling it done: your code change, your own steps, a page, picture, sound, video, words, 3D model or game file, or whether to wait for the person. Every job with a call ready to send, and the manuals behind it."
---

Call Neyvia's `check` tool with the job in `do` and its inputs beside it. Each line is a call ready to send:

- {"do": "work", "claim": "The page loads and the form saves"} also: my steps, am i done, is it done, finished
- {"do": "second opinion", "claim": "The import bug is fixed"} also: independent judge, checkpoint, another model
- {"do": "prove", "check": "pytest tests/test_import.py -q", "claim": "The import keeps accents"} also: prove a claim, run the proof, is my change tested, does the test notice my change
- {"do": "what broke it", "check": "npm test"} also: which edit broke it, narrow, bisect my change
- {"do": "race", "check": "npm test", "fixes": [{"name": "guard", "edits": [{"path": "src/cart.js", "old": "items.length", "new": "items?.length ?? 0"}]}, {"name": "default", "edits": [{"path": "src/cart.js", "old": "(items)", "new": "(items = [])"}]}]} also: try several fixes, which fix works, compare fixes
- {"do": "before and after", "check": "python scripts/price.py 3 14"} also: what behaves differently, did behaviour change, difference
- {"do": "still holds"} also: promises, what still holds, keep this true
- {"do": "page", "url": "http://127.0.0.1:5173/", "goal": "a clear settings page"} also: website, my ui, rendered page, screen
- {"do": "journey", "url": "http://127.0.0.1:5173/", "steps": [{"action": "click", "role": "button", "name": "Save"}]} also: try it like a person, click through, user journey, does the page work
- {"do": "layout", "report": ".agent_control/laya-human-journey/report.json"} also: glance, clipped text, overlap, off centre
- {"do": "public page", "url": "http://127.0.0.1:5173/"} also: landing page, marketing page, portfolio page
- {"do": "file", "path": "site/index.html"} also: html file, local page
- {"do": "picture", "image": "C:/Projects/game/frame.png"} also: art direction, art judge, composition, image quality
- {"do": "blank image", "path": "C:/Projects/game/icon.png", "transparent": true} also: is the image broken, image size, transparent
- {"do": "sprite", "kind": "sprites", "image": "C:/Projects/game/hero.png"} also: pixel art, sprite sheet, cutout
- {"do": "sound", "files": ["C:/Projects/game/hit.wav"]} also: audio, loudness, clipping
- {"do": "video", "path": "C:/Projects/film/cut.mp4"} also: film, render, black frames, cut
- {"do": "words", "text": "Saved. Open it from Outputs.", "kind": "ui"} also: language, text quality, slop, copy
- {"do": "model", "path": "C:/Projects/game/axe.glb"} also: 3d model, glb, mesh
- {"do": "texture", "dir": "C:/Projects/game/textures"} also: pbr, tiling, material maps
- {"do": "playtest", "place": "C:/Projects/game/place.rbxlx"} also: roblox playtest, play the place, studio playtest
- {"do": "roblox", "place": "C:/Projects/game/place.rbxlx"} also: luau, rbxlx, place file
- {"do": "document", "path": "C:/Projects/notes/course.tex"} also: study sheet, latex
- {"do": "waiting", "question": "Blue or green for the header?", "options": ["blue", "green"], "proposal": "green"} also: ask the person, may i go on, should i wait, are they there
- {"do": "conflict", "files": ["src/app.py"]} also: who else edits, is the file free, work board
- {"do": "impact", "paths": ["src/app.py"]} also: what does this touch, what breaks

A call that misses something comes back filled in, ready to send. `used` names the exact tool that ran; tools_describe gives its full inputs.

A check that looked at nothing says so; that is not a pass. Name the file, the page or the claim you want checked.

You changed code and the check is green: that says the check passes, not that it saw your change. Send `prove` with the check's command before you say done. It takes pieces of your change out in a copy and names the lines the check passes without: nothing proves those yet, or they are not needed. Read them, then write the case that fails without them, or take them out on purpose. Name the test file that covers the change, not the whole suite. Broke something after several edits: `what broke it`. Two or more fixes in mind: `race`. After a refactor: `before and after`, whose answer you can quote. `still holds` lists what earlier work proved here; an edit of such a line brings one note, so keep it true or say what is true now. A check that talks to another computer or writes elsewhere is repeated only when you ask.

Without MCP, send the same call through the command bridge at the end of the installed pack instructions: `<bridge> call --tool check --arguments '{...}'`.

## Manuals

Load one only when the task needs more than the lines above: `find` with {"do": "manual", "id": "<id>"}, or `cl` with lines `help("<id>")`.

- control-guards: Reading freshness and preservation of live-only changes before promotion.
- design: Neyvia's look: tokens, four themes, primitives, motion, layout, copy, accessibility, and the render-and-look check loop.
- hill-climb: Use Neyvia Improvement Lab, measured experiments, evolution and the RSI self-improvement loop; inspect proposals, builds, receipts and owner policy.
- judge: Independent trajectory checkpoints, citation-only contests and a nonblocking live side-judge.
- language: No-slop words in UI and reports: dashes, hype, filler, padding, numbers.
- laya-glance: Shared Scene core, UI defect vocabulary and instant episodic admission.
- media-review: Review a render, cut or score (black, frozen or repeated frames, edge-cut or tiny text via LAYA; silence, clipping, loudness; spec), watch a folder of renders, and raise a Neyvia alert when one has a problem.
- prove: After you change code: see which changed lines the check would pass without, find which edit broke it, try several fixes at once, say what the code does differently now, and keep a proven claim true for the next agent.
- turn-loop: Every working turn: proof from what ran, one send-back, a second reader, on another provider where the chat may go there.

<!-- Generated by scripts/build_claude_plugin_skills.py from config/neyvia_tool_doors.json and the manuals. -->
