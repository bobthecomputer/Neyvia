---
name: neyvia-make
description: "Make something new: an image, icon set, 3D model, texture, sprite, effect, sound, video, slides, sheet, document, logo, app or project. Every job with a call ready to send, and the manuals behind it."
---

Call Neyvia's `make` tool with the job in `do` and its inputs beside it. Each line is a call ready to send:

- {"do": "image", "kind": "single", "name": "lantern", "subject": "a brass lantern, three-quarter view"} also: picture, illustration, concept art, asset
- {"do": "icons", "kind": "icons", "name": "weather", "subject": "sun, rain, snow, wind", "count": 4} also: icon set, ui kit, buttons
- {"do": "sprite sheet", "prompt": "a slime hopping", "rows": 1, "columns": 6} also: animation frames, sprites
- {"do": "sprite", "prompt": "a mushroom knight", "size": 32} also: pixel art
- {"do": "animation", "image": "C:/Projects/game/hero.png", "action": "idle", "motion": "breathe"} also: animate character, animate sprite, idle loop
- {"do": "cutout", "image": "C:/Projects/game/potion.png"} also: remove background, transparent picture
- {"do": "3d", "prompt": "a worn oak treasure chest", "name": "chest"} also: 3d model, model, mesh, glb
- {"do": "texture", "out": "C:/Projects/game/textures", "materials": ["brick"]} also: material, pbr, seamless
- {"do": "effect", "out": "C:/Projects/game/vfx", "effects": ["charge"]} also: vfx, spell effect, flipbook
- {"do": "sound", "want": "a soft wooden click", "out": "C:/Projects/game/click.wav"} also: sound effect, sfx, audio, click sound
- {"do": "music bed", "file": "C:/Projects/film/music.wav", "plan": "C:/Projects/film/plan.json"} also: bedfit, fit the music, music under a film, beats
- {"do": "narration", "out": "C:/Projects/film/voice.wav", "script": "C:/Projects/film/script.docx"} also: narrate, voice over, voiceover, read a script aloud
- {"do": "video", "out": "C:/Projects/film/cut.mp4", "clips": [{"path": "C:/Projects/film/a.mp4", "in": 0, "out": 3}]} also: film, cut clips, trailer, edit video
- {"do": "slides", "out": "C:/Projects/talk/deck.pptx", "slides": [{"title": "Results", "body": ["Twice as fast"]}]} also: deck, powerpoint, presentation
- {"do": "sheet", "out": "C:/Projects/lab/data.xlsx", "rows": [["run", "ms"], ["a", 12]]} also: spreadsheet, excel, table, workbook
- {"do": "document", "out": "C:/Projects/lab/report.docx", "blocks": [{"heading": "Results", "level": 1}, {"paragraph": "It works."}]} also: word document, docx, report file, letter
- {"do": "study document", "path": "C:/Projects/notes/waves", "variant": "course", "title": "Waves", "chapters": ["Harmonic motion"]} also: course pdf, formula sheet, latex
- {"do": "poster", "out": "C:/Projects/club/poster.pdf", "headline": "Open night"} also: flyer, page layout, one pager
- {"do": "icon", "out": "C:/Projects/game/icons", "name": "star", "shape": "star"} also: logo, svg icon, badge
- {"do": "drawing", "out": "C:/Projects/app/mark.svg", "shapes": [{"kind": "circle", "cx": 64, "cy": 64, "r": 40, "fill": "#2f6f4f"}]} also: vector, svg, diagram
- {"do": "pdf", "inputs": ["C:/Projects/a.pdf", "C:/Projects/b.pdf"], "out": "C:/Projects/all.pdf"} also: combine pdf, merge pdf
- {"do": "title card", "out": "C:/Projects/film/title.mp4", "text": "Open night"} also: animated title, motion title
- {"do": "app", "path": "C:/Projects/counter", "name": "Counter", "kind": "web"} also: web app, desktop app, pwa
- {"do": "phone app", "path": "C:/Projects/pocket", "name": "Pocket"} also: mobile app, iphone app, android app
- {"do": "project", "name": "Weather", "template": "git"} also: new project, repo
- {"do": "game project", "kind": "game", "folder": "C:/Projects/slime", "starter": "godot"} also: godot, game, mod
- {"do": "workflow", "text": "every morning list my notes and write a summary"} also: routine, pipeline, automation
- {"do": "page direction", "brief": "a small bakery in Lyon", "sector": "hospitality"} also: art direction, web page look, landing page design

A call that misses something comes back filled in, ready to send. `used` names the exact tool that ran; tools_describe gives its full inputs.

Without MCP, send the same call through the command bridge at the end of the installed pack instructions: `<bridge> call --tool make --arguments '{...}'`.

## Manuals

Load one only when the task needs more than the lines above: `find` with {"do": "manual", "id": "<id>"}, or `cl` with lines `help("<id>")`.

- art: Measured art direction on any frame: two-value read, squint, palette and saturation budget, where the eye lands, detail lead, horizon tilt, banding, silhouette.
- art-direction: Art direction for public web pages: dealt directions from studied sites, real pictures of the subject's world with credits, and a headless house-rules gate.
- cadcraft: CadCraft 2D CAD: technical drawings and parts with holes, fillets, slots and dimensions; DXF and plot.
- craft: Craft apps suite and ArtCraft: link your own copies, status, Routines across apps (launch film), ArtCraft window read-only.
- deckcraft: DeckCraft slides: build a slide deck, presentation or pitch deck with titles, bullets and layouts; PPTX and PDF.
- design-references: Design references: study real work from portfolios, products and other fields, credited, turned into directions with look books.
- designcraft: DesignCraft page layout: posters, flyers and pages with a headline, body text, colour band and image; PDF and PNG.
- documents: Study-document template: create, Tectonic build, outcome checks, page renders.
- effectcraft: EffectCraft motion graphics: animated title cards, text animation, compositions, sprite sheets; render video, judged by LAYA.
- figcraft: FigCraft interface design: screens, mockups and UI components such as buttons and lists; PNG export.
- filmcraft: FilmCraft video editor: cut clips and slides into a film or video with a title, cuts, dissolves and music; export MP4, judged frame by frame by LAYA.
- forge: Make a 3D model from words or a picture (neyvia.forge.model3d), check and refine it. The kit that builds and tests whole games and mods does not come with Neyvia; its tools say so.
- game-art: 2D game art made production-ready: pixel art, sprite sheets, cut-outs and scan cleanup, each one tool improved by LAYA with no model calls in the loop.
- game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets.
- gridcraft: GridCraft spreadsheet: tables, sums, totals, formulas and charts in a workbook; XLSX.
- hyperframes: HyperFrames (HeyGen) HTML video compositions rendered headless for agents.
- image-studio: Generate and edit images, inpaint, make variations, upscale, build asset packs and 3D models in Neyvia Image Studio; inspect jobs and library. Provider use requires the existing approval.
- laya-video: Deterministic sound effects and picture timing before video completion.
- lightcraft: LightCraft photo developer: develop photos warmer, brighter or punchier (exposure, contrast, white balance, crop); JPEG export.
- motion: Frame-addressed edits, timeline deltas, exact-detail handles and cached CPU previews.
- pdf: PDF shared state, pages, search, highlights and extraction.
- pdfcraft: PdfCraft PDF editor: combine, merge, rotate, watermark and number PDFs into a pack; judged by LAYA.
- photocraft: PhotoCraft image editor: layered PSD edits, adjustment layers, type, game textures; Image Studio images edited and handed back.
- roblox: Roblox Studio: .rbxlx/.rbxmx read and written by Neyvia, Luau checks, Rojo-named round trips, reachability, LAYA tuning repair, playtests through the Studio plugin.
- scroll-generator: Scroll Study: notes to checked revision cards, review, export and one-use phone links.
- soundcraft: SoundCraft audio editor: narrate a script, mix voice over music, master loudness (LUFS, true peak), bounce WAV.
- texture: Seamless 4K PBR materials drawn by code and aged by a weather simulation on their own relief (streaks, grime, rust runs, salt crust), checked, no model calls and no uploads.
- unity: Headless Unity scenes, prefabs, checks, previews and editor playtests.
- vectorcraft: VectorCraft vector editor: draw logos, icons and illustrations with shapes, paths and text; SVG and PNG.
- vfx: Anime spell and ability VFX drawn by code: cel flipbooks (wind-up, strike, aftermath) a game decodes at runtime with any colours, checked, no model calls and no uploads.
- video: HyperFrames video editing through EDLs, LAYA video observers, predicates with fixes and fast outcome contracts.
- wordcraft: WordCraft word processor: write documents, scripts, letters and reports with headings, lists and tables; DOCX and PDF, tracked changes.

<!-- Generated by scripts/build_claude_plugin_skills.py from config/neyvia_tool_doors.json and the manuals. -->
