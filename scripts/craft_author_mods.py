"""Author the ArtCraft Craft mods: apps/<app>/neyvia.module.json, <app>_mod.py, host-contract.json and the
executable CL manual (apps/<app>/manual.cl and manuals/cl/<app>.cl), plus the `craft` suite mod.

One pattern for all thirteen apps (grant_agent.craft_apps). Every action is bound to a read observer in a
procedure, so CL never stops to ask; every write is also grounded by grant_agent.cl.craft_effects.
Run with system Python: python scripts/craft_author_mods.py
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.cl.manuals import manual_to_cl  # noqa: E402
from grant_agent.craft_apps import APPS, CREDIT, REPOSITORY  # noqa: E402
from grant_agent.native_tools import NativeToolSpec  # noqa: E402
from grant_agent.proofs_craft_apps import ROUND_TRIPS  # noqa: E402


def S(**k):
    return {"type": "string", "maxLength": 4000, **k}


OBJ = {"type": "object"}
STEP = {"type": "object", "properties": {"id": S(maxLength=200), "params": OBJ}, "required": ["id"]}
OUTPUTS = {"type": "array", "items": {"type": "object", "properties": {"path": S(), "sha256": {"type": "string"}, "exists": {"type": "boolean"}}}}
WRITE_RETURNS = {"type": "object", "properties": {"ok": {"type": "boolean"}, "path": S(), "preview": S(), "outputs": OUTPUTS}}  # path feeds the judge's file input, so it carries the same limits
PROOFS = {"area": "craft-apps", "manifests": ["config/proofs/craft-apps.json"]}
PRE = "The mod is enabled and your own copy of the app is linked (mod.{app}.link); nothing is downloaded"

# ---------------------------------------------------------------- each app's own verbs (grant_agent.craft_verbs), judged by LAYA

N = {"type": "number"}
I = {"type": "integer"}
B = {"type": "boolean"}
ARR = lambda items, **k: {"type": "array", "items": items, **k}
BRIEF = {"type": "object", "description": "What must be true of the result; LAYA turns each key into a measured fact (see the judge action)."}

# app -> the goals a brief can name, per the LAYA domain its outputs fall in (grant_agent.laya_craft)
BRIEF_KEYS = {
    "document": "title, headings [..], contains [..], minWords/maxWords, tables, tableHeader [..], revisions true|false; a PDF also pages, pageContains {n: text}, rotations {n: deg}, info {Title, Author}",
    "slides": "slides (count), titles {n: title} or [..], layouts {n: name or type}, notes {n: text}, contains [..]",
    "vector": "minPaths, maxColours, colours [#rrggbb], artboard [w, h], contains [text]",
    "image": "width, height, transparent, pow2, tile (+maxSeam), frames (sprite sheets), brighterThan / warmerThan (a reference image)",
    "audio": "durationS (+durationTolerance), lufs (+lufsTolerance), truePeakMax, channels",
    "sheet": "cells {ref: value}, formulas {ref: =F()}, sheets [names], charts",
    "drawing": "holes, holeDiameters [..], size [w, h], entities {KIND: n}, contains [text]",
    "design": "components [names], instances {component: n}, frames [names], contains [text]",
    "film": "durationS, titleText, titleWindow [start, end] s, cuts [s], hasAudio, holds (a title card or still may hold: frozen frames allowed), plus LAYA video contracts (black, frozen, clipping)",
}
APP_DOMAINS = {"wordcraft": "document", "pdfcraft": "document", "designcraft": "document", "deckcraft": "slides", "vectorcraft": "vector",
               "photocraft": "image", "lightcraft": "image", "effectcraft": "image", "soundcraft": "audio", "gridcraft": "sheet", "cadcraft": "drawing",
               "figcraft": "design", "filmcraft": "film"}

# app -> [(verb, description, properties, required, judged result key, a worked brief)]
VERBS = {
    "vectorcraft": [("draw", "Draw with VectorCraft: shapes {kind: rect|ellipse|circle|star|polygon|path, geometry, fill, stroke, strokeWidth}, Bezier paths (d or anchors with in/out handles), boolean ops {op: unite|subtract|intersect|exclude, of: [earlier shape indexes]} and texts {text, x, y, size, color} on a transparent artboard; writes SVG plus png/pdf/eps/ai.",
                     {"out": S(), "width": I, "height": I, "shapes": ARR(OBJ, maxItems=200), "texts": ARR(OBJ, maxItems=40),
                      "formats": ARR({"type": "string", "enum": ["png", "pdf", "eps", "ai"]}, maxItems=4)}, ["out", "shapes"], "path",
                     {"minPaths": 3, "maxColours": 6, "contains": ["NEYVIA"]})],
    "figcraft": [("components", "Design with FigCraft: a main component (a button: fill, radius, label), a screen frame with vertical auto layout and a title, and one instance per item with its label overridden; saves .figcraft and exports the screen PNG.",
                  {"out": S(), "component": OBJ, "screen": OBJ, "items": ARR(S(maxLength=80), minItems=1, maxItems=24), "scale": I}, ["out", "items"], "path",
                  {"components": ["Button"], "instances": {"Button": 3}, "contains": ["Choose a plan"]})],
    "cadcraft": [("part", "Draft a part with CadCraft on named layers: rectangular outline (optional fillet), holes [{x, y, d}], closed slots [{x0, y0, x1, y1}], linear dimensions and a title; saves DXF and a PNG plot.",
                  {"out": S(), "width": N, "height": N, "fillet": N, "holes": ARR(OBJ, maxItems=200), "slots": ARR(OBJ, maxItems=50), "dimensions": B, "title": S(maxLength=120)},
                  ["out", "width", "height"], "path", {"holes": 4, "holeDiameters": [8], "size": [120, 80]})],
    "gridcraft": [("table", "Build a workbook with GridCraft: header row (bold, filled), data rows, SUM/AVERAGE total rows under every numeric column, a number format, an optional chart {type, title} and more sheets [{name, rows}]; GridCraft computes every formula.",
                   {"out": S(), "rows": ARR(ARR({}), minItems=2, maxItems=2000), "sheet": S(maxLength=60), "totals": ARR({"type": "string", "enum": ["sum", "average"]}),
                    "numberFormat": S(maxLength=60), "chart": OBJ, "sheets": ARR(OBJ, maxItems=10)}, ["out", "rows"], "path", {"cells": {"B5": 3610.25}, "charts": 1})],
    "wordcraft": [("compose", "Write a document with WordCraft: blocks [{heading, level 1-3} | {paragraph, style?} | {bullets: [..]} | {numbered: [..]} | {table: [[..]]}] in the real Heading styles, by an author; also a PDF.",
                   {"out": S(), "blocks": ARR(OBJ, minItems=1, maxItems=500), "author": S(maxLength=80), "pdf": B}, ["out", "blocks"], "path",
                   {"title": "Launch script", "headings": ["Scenes"], "tables": 1}),
                  ("revise", "Revise a document with track changes on, as an author: replace [{find, with}], delete [text], append [{after, text}]; earlier revisions are kept; also a PDF with the changes marked up.",
                   {"input": S(), "out": S(), "author": S(maxLength=80), "replace": ARR(OBJ, maxItems=100), "delete": ARR(S(maxLength=2000), maxItems=100),
                    "append": ARR(OBJ, maxItems=100), "markupPdf": B}, ["input", "out"], "path", {"revisions": True, "contains": ["one-minute film"]})],
    "deckcraft": [("slides", "Make a deck with DeckCraft: slides [{title, body: [bullets] or text, layout: title|titleAndContent|section|twoContent|comparison|titleOnly|blank, notes}] with each title in its layout's real title placeholder; saves .pptx and a PDF.",
                   {"out": S(), "slides": ARR(OBJ, minItems=1, maxItems=200), "title": S(maxLength=200), "author": S(maxLength=80), "pdf": B}, ["out", "slides"], "path",
                   {"slides": 3, "titles": {"3": "Details"}, "layouts": {"1": "title"}})],
    "designcraft": [("layout", "Lay out a page with DesignCraft: a bold headline frame, a body text frame, a colour band and an optional placed image fitted proportionally; exports PDF and PNG and keeps the .designcraft.",
                     {"out": S(), "preset": {"type": "string", "enum": ["A4", "A5", "Letter"]}, "headline": S(maxLength=200), "body": S(), "band": S(maxLength=20),
                      "image": S(), "headlineSize": N, "bodySize": N}, ["out", "headline"], "path", {"pages": 1, "contains": ["Thirteen apps"]})],
    "pdfcraft": [("pack", "Assemble a PDF pack with PdfCraft: combine inputs in order, rotate pages {n: degrees}, stamp a diagonal watermark, add 'Page n of N' footers, set title and author.",
                  {"inputs": ARR(S(), minItems=1, maxItems=50), "out": S(), "rotate": OBJ, "watermark": S(maxLength=60), "pageNumbers": B, "title": S(maxLength=200),
                   "author": S(maxLength=80)}, ["inputs", "out"], "path", {"pages": 2, "rotations": {"2": 90}, "pageContains": {"1": "Page 1 of 2"}})],
    "photocraft": [("texture", None, None, None, "path", {"width": 64, "height": 64, "pow2": True, "tile": True}),
                   ("layered_edit", None, None, None, "preview", {"brighterThan": "<the source image>"})],
    "effectcraft": [("sprite", None, None, None, "path", {"frames": 16, "transparent": True}),
                    ("title", "Animate a title card with EffectCraft: the text fades in over a second while it rises into place, then holds on a solid background; exports MP4 and a contact sheet. Judge it with holds: true (a title card holds on purpose).",
                     {"out": S(), "text": S(maxLength=120), "seconds": N, "width": I, "height": I, "fps": I, "background": S(maxLength=20), "color": S(maxLength=20), "size": I},
                     ["out", "text"], "path", {"durationS": 3.0, "holds": True})],
    "filmcraft": [("cut", "Cut a film with FilmCraft: clips [{path, in, out}] trimmed and cut together on V1 (each fitted to the frame), optional cross dissolves of transitionFrames, a music bed on A2, a centred title on V2 from titleAt for titleSeconds; exports MP4 and the cut list LAYA reads to measure the title window, the cuts and the dissolves frame by frame.",
                   {"out": S(), "clips": ARR(OBJ, minItems=1, maxItems=200), "title": S(maxLength=120), "titleAt": N, "titleSeconds": N, "transitionFrames": I, "music": S(),
                    "width": I, "height": I, "fps": I}, ["out", "clips"], "path",
                   {"durationS": 4.0, "titleWindow": [0, 1.6], "cuts": [2.0], "hasAudio": True, "titleText": "Neyvia x Craft"})],
    "soundcraft": [("master", "Master a track with SoundCraft: a voice (or any lead; or script, a WordCraft .docx or text, narrated offline by Windows speech, voice narrator) with an optional music bed at bedDb under it, trimmed to [start, start+length], faded in and out, and brought to an integrated loudness target (SoundCraft's normalise is peak only) with SoundCraft's Maximizer holding the true peak under ceiling (dBTP, default -1); Neyvia measures EBU R128 loudness and true peak after every pass.",
                    {"out": S(), "voice": S(), "script": S(), "narrator": S(maxLength=80), "bed": S(), "bedDb": N, "start": N, "length": N, "fadeIn": N, "fadeOut": N, "lufs": N, "ceiling": N},
                    ["out"], "path",
                    {"lufs": -16, "truePeakMax": -1.0, "durationS": 5.0})],
    "lightcraft": [("develop", "Develop a photo with LightCraft: a look (warm, bright, cool, punchy, mono) or explicit controls {wb.temp, wb.tint, light.exposure, light.contrast, light.shadows, light.highlights, color.vibrance, color.saturation, effects.clarity}, an optional crop {x0, y0, x1, y1} (0-1) and long edge; exports JPEG and checks the look moved the pixels the right way. With no input it develops the image open in Image Studio and hands the result back as a new revision (toStudio does that for any photo).",
                    {"input": S(), "out": S(), "look": {"type": "string", "enum": ["warm", "bright", "cool", "punchy", "mono"]}, "controls": OBJ, "longEdge": I, "crop": OBJ,
                     "toStudio": B}, ["out"], "path", {"brighterThan": "<the source photo>", "warmerThan": "<the source photo>"})],
}
VERBS["vectorcraft"].append(("icon", None, None, None, "path", {"transparent": True, "width": 64}))

# app -> chained procedures: (name, goal, inputs, steps); steps reference actions by verb and earlier saves.
VERB_DEFAULTS = {"lufs": -16.0}  # an optional chain input defaults to what the verb itself would use
CHAINS = {
    "wordcraft": [("draft-and-review", "Write the draft, then revise it with tracked changes as a reviewer, and judge the revised document against the brief",
                   {"out": S(), "revised": S(), "blocks": ARR(OBJ, minItems=1), "replace": ARR(OBJ), "brief": BRIEF}, ["out", "revised", "blocks", "replace", "brief"],
                   [("compose", {"out": {"$input": "out"}, "blocks": {"$input": "blocks"}}, "draft", "wrote"),
                    ("revise", {"input": {"$result": "draft.path"}, "out": {"$input": "revised"}, "replace": {"$input": "replace"}, "author": "Reviewer"}, "made", "wrote"),
                    ("judge", {"file": {"$result": "made.path"}, "brief": {"$input": "brief"}}, "judged", "goal")])],
    "pdfcraft": [("review-pack", "Combine the documents into one numbered, watermarked review pack and judge it against the brief (pages, page text, rotation, info)",
                  {"inputs": ARR(S(), minItems=1), "out": S(), "watermark": S(maxLength=60), "title": S(maxLength=200), "brief": BRIEF}, ["inputs", "out", "watermark", "title", "brief"],
                  [("pack", {"inputs": {"$input": "inputs"}, "out": {"$input": "out"}, "watermark": {"$input": "watermark"}, "title": {"$input": "title"}}, "made", "wrote"),
                   ("judge", {"file": {"$result": "made.path"}, "brief": {"$input": "brief"}}, "judged", "goal")])],
    "soundcraft": [("narrate-and-score", "Narrate the script (a WordCraft .docx or text) offline, master it over the music bed to the loudness target and judge the bounce (loudness, true peak, length, no dead air)",
                    {"out": S(), "script": S(), "bed": S(), "length": N, "lufs": N, "brief": BRIEF}, ["out", "script", "bed", "brief"],
                    [("master", {"out": {"$input": "out"}, "script": {"$input": "script"}, "bed": {"$input": "bed"}, "length": {"$input": "length"}, "lufs": {"$input": "lufs"}}, "made", "wrote"),
                     ("judge", {"file": {"$result": "made.path"}, "brief": {"$input": "brief"}}, "judged", "goal")])],
    "filmcraft": [("cut-review", "Cut the film, judge the export (title window, cuts, dissolves, audio, LAYA video contracts) and pull frames for the cut judgement",
                   {"out": S(), "clips": ARR(OBJ, minItems=1), "title": S(maxLength=120), "music": S(), "brief": BRIEF}, ["out", "clips", "brief"],
                   [("cut", {"out": {"$input": "out"}, "clips": {"$input": "clips"}, "title": {"$input": "title"}, "music": {"$input": "music"}}, "made", "wrote"),
                    ("judge", {"file": {"$result": "made.path"}, "brief": {"$input": "brief"}}, "judged", "goal")])],
}

# app -> one judgement point for taste LAYA cannot measure (a J line; procedures never stop on it).
JUDGE_POINTS = {
    "wordcraft": ("tone", ["keep", "revise"], "Does the document read in the voice and order the brief asks for?"),
    "deckcraft": ("story", ["keep", "revise"], "Do the slide titles, read in order, tell the brief's story?"),
    "designcraft": ("hierarchy", ["keep", "revise"], "Does the page lead with the headline and keep the body readable at arm's length?"),
    "pdfcraft": ("pack-order", ["keep", "reorder"], "Is the pack in the order a reviewer needs?"),
    "vectorcraft": ("mark", ["keep", "revise"], "Does the mark read as one shape at icon size?"),
    "figcraft": ("screen", ["keep", "revise"], "Does the screen make the primary action obvious?"),
    "cadcraft": ("fit", ["keep", "revise"], "Will the part fit and be machinable as drawn (edge distances, hole sizes)?"),
    "gridcraft": ("table", ["keep", "revise"], "Does the table answer the question it was built for?"),
    "photocraft": ("look", ["keep", "revise"], "Does the edit keep the subject and improve the look?"),
    "lightcraft": ("look", ["keep", "revise"], "Is the develop natural for the scene (no clipped highlights, plausible colour)?"),
    "effectcraft": ("motion", ["keep", "revise"], "Does the motion read clearly at the target size and speed?"),
    "soundcraft": ("mix", ["keep", "revise"], "Does the voice sit clearly above the bed?"),
    "filmcraft": ("cut", ["keep", "recut"], "Does the cut land on the story beats with the title readable?"),
}


def judge_action(app):
    domain = APP_DOMAINS[app]
    return action(app, "judge", f"LAYA judges a file {APPS[app][0]} made ({domain}): Neyvia's own reader (and, for documents, slides and designs, a render read by LAYA Glance) turns the brief into measured facts; returns goal (every goal met and no error predicate), goals.misses, errors, warnings and the renders. Brief keys: {BRIEF_KEYS[domain]}.",
                  "read", {"file": S(), "brief": BRIEF, "render": B}, ["file"])


def window_action(app):
    return action(app, "window", f"Open a file in {APPS[app][0]}'s own window on Neyvia's private agent desktop (never on the person's screen): the window is captured and read by LAYA (text it reads and Glance findings); click names text LAYA read to click in the background, expect names text that must be read afterwards; record (seconds) also films the window as a video take, from before the click until that long after it. Returns the captures, the take, what LAYA read before and after, and the zero-disturbance guard receipt.",
                  "artifact_write", {"file": S(), "out": S(), "click": S(), "expect": S(), "record": {"type": "number", "minimum": 0, "maximum": 120}}, ["file"])


def verb_rows(app, existing):
    rows = []
    for verb, description, properties, required, _, _ in VERBS.get(app, []):
        if description is None or any(r["name"].endswith("." + verb) for r in existing):
            continue
        rows.append(action(app, verb, description, "artifact_write", properties, required))
    return rows


# Per app: guidance learned from its headless CLI on the tested version, and what an agent should know first.
GUIDANCE = {
    "filmcraft": ["Cut real clips with mod.filmcraft.assemble (clips with source in/out seconds, an optional span to remove, a centred title), export with mod.filmcraft.export (checked against the sequence by ffprobe), then look at mod.filmcraft.frames.",
                  "Any other edit is an engine command through mod.filmcraft.run with a .fcproj in outputs: timeline.place {item,track,seconds,sourceIn,duration}, timeline.razor {time}, edit.rippleDelete {clips}, graphics.newText {text,size,seconds,time,track}, graphics.set {clip,layer,props}; times are ticks (254016000000 per second) or seconds=.",
                  "Read the sequence back with mod.filmcraft.inspect (a CL Scene) after every edit; the workflow film-cut-title runs the whole cut."],
    "photocraft": ["mod.photocraft.layered_edit takes Image Studio's current image (or source) into a PSD with a blurred copy, a Hue/Saturation adjustment layer and a type layer; the PSD is re-opened by PhotoCraft and read again by Neyvia.",
                   "Game textures: mod.photocraft.texture {out, name, size} makes a power-of-two PNG (plus a layered PSD) from Image Studio's current image; the workflow mod-craft-assets packs it into a Luanti mod.",
                   "Other edits: mod.photocraft.run with steps such as layer.duplicate {name}, filter.blur.gaussianBlur {radius}, layer.newAdjustmentLayer.<kind> {...}, type.create {x,y,text,size,color}; outputs[0] is the saved file (.psd keeps layers)."],
    "wordcraft": ["mod.wordcraft.run writes a document headless: text.insert {text}, text.newParagraph {}, para.style {style}, insert.table {...}; outputs .docx (also .odt, .rtf, .md). Convert to PDF with mod.wordcraft.convert."],
    "pdfcraft": ["mod.pdfcraft.run runs automation tools in order ({id: tool, params: args}: doc_open, page_rotate, page_insert_blank, doc_set_info, doc_save ...; mod.pdfcraft.commands lists all 163 with schemas).",
                 "mod.pdfcraft.convert renders page 1 to an image; mod.pdfcraft.info reads pages, title, author and producer."],
    "vectorcraft": ["Game icons: mod.vectorcraft.icon {out, name, shape, color, background, sizes} draws on a transparent artboard; set colours with paint.setFill {color} right after a shape when using mod.vectorcraft.run.",
                    "mod.vectorcraft.run starts a new artboard (or opens input) and runs shape.rectangle {x,y,width,height,radius}, shape.star {cx,cy,radius1,radius2}, text.create {x,y,text,size}; each output's extension picks the format (.svg, .pdf, .ai, .png, .eps, .dxf, .psd)."],
    "lightcraft": ["mod.lightcraft.run develops one photo into one output: a step is a develop control {id: 'light.exposure', params: {value: 0.6}} (mod.lightcraft.commands lists controls) or an export option {id: 'opt.longEdge', params: {value: 1200}}."],
    "designcraft": ["mod.designcraft.run: file.new {preset:'A4'}, frame.create {rect:[x0,y0,x1,y1], content:'text'}, text.insert {text}; outputs .pdf and .png (one page per file) or .idml."],
    "effectcraft": ["Animated sprites: mod.effectcraft.sprite {out, name, frames, size, spin, pulse} renders transparent frames into a vertical sprite sheet with an atlas; layer.newShape {kind,size,fill,stroke,position} and prop.addKey {layer, path:'transform/rotation', time, value} are the engine commands underneath.",
                    "mod.effectcraft.run with outputs [x.ecproj, x.mp4]: comp.new {name,width,height,frameRate,duration}, layer.newText {text,name,size,fill,position}, effect.apply {...}, prop.addKey {layer,path,time,value}; the .mp4 is rendered after the steps."],
    "gridcraft": ["mod.gridcraft.run: cell.set {cell:'B4', input:'=SUM(B2:B3)'} and other commands; outputs .xlsx (or .csv/.json/.html); Neyvia reads formulas and cached values back from the .xlsx itself."],
    "cadcraft": ["mod.cadcraft.run on a new metric drawing: line {points:[[x,y],...], closed}, circle.cd {center, diameter}, text {at, text, height}; outputs .dxf/.dwg and an image (.png/.svg/.pdf)."],
    "deckcraft": ["mod.deckcraft.run: insert.textBox {rect:[x,y,w,h], text} on the current slide, slide.new {layout:'title'}; outputs .pptx (and .pdf/.png exports)."],
    "soundcraft": ["mod.soundcraft.convert with options ['--normalize', '--bit-depth', '24'] normalizes to -0.1 dBFS; mod.soundcraft.run edits a .scraft session (outputs .scraft and a bounced .wav)."],
    "figcraft": ["mod.figcraft.run: frame.create {x,y,width,height,name} (the first frame of a new file is id 2), shape.rectangle {x,y,width,height,parent}, text.create {text,x,y,parent,props:{fontSize}}; outputs .figcraft; export a frame with mod.figcraft.convert or an image output."],
}
# What the tested versions do not do, with the observed error or limit.
FRONTIER = {
    "filmcraft": ["H.264 export renders on the CPU at about 7-8 frames per second for 1080p on this PC (a 9 s cut takes about 37 s); the export runs under the mod's one-hour limit.",
                  "Titles default to point text anchored at the left; mod.filmcraft.assemble centres them with graphics.set align:center."],
    "photocraft": ["After a PSD round trip PhotoCraft 0.9.0 reports a type layer's bounds as one line high (e.g. [87,86,898,95] for text drawn at [87,86,985,181]); the pixels are right, the reported bounds are not."],
    "wordcraft": ["The first layout of a session scans fonts (about 5 s)."],
    "pdfcraft": [], "vectorcraft": [], "lightcraft": ["A develop takes about 15 s per photo headless on this PC."], "designcraft": ["Text frames take the default 12 pt style; set styles with the paragraph/character commands."],
    "effectcraft": [], "gridcraft": [], "cadcraft": ["line with closed:true writes one LINE entity per side, not a polyline."],
    "deckcraft": ["insert.textBox goes onto the current slide; slide.new adds a slide after it without switching the target of later inserts."],
    "soundcraft": ["convert writes 24-bit by default only when asked; pass --bit-depth."], "figcraft": ["Nodes created without parent land on the page, outside any frame."],
}


def action(app, verb, desc, mutability, props, required):
    return {"name": f"neyvia.mod.{app}.{verb}", "description": desc, "file": f"apps/{app}/{app}_mod.py", "function": verb,
            "mutability": mutability, "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


def actions_for(app):
    name = APPS[app][0]
    rows = [action(app, "status", f"Whether your own copy of {name} is linked and answers headless (path, version, tested version).", "read", {}, []),
            action(app, "link", f"Link your own {name}: its folder, {app}-cli.exe or the portable .zip (extracted into a new empty folder). Nothing is downloaded.", "artifact_write", {"path": S()}, ["path"]),
            action(app, "commands", f"List {name}'s engine commands (id, label, params) matching a filter.", "read", {"filter": S(maxLength=200)}, []),
            action(app, "info", f"Read a file with {name} and with Neyvia's own reader side by side.", "read", {"file": S()}, ["file"]),
            action(app, "run", f"Run {name} headless: open input (or start new), run engine commands in order, write outputs; every output is observed.", "artifact_write",
                   {"input": S(), "steps": {"type": "array", "maxItems": 500, "items": STEP}, "outputs": {"type": "array", "minItems": 1, "maxItems": 8, "items": S()}}, ["steps", "outputs"]),
            action(app, "convert", f"Convert or render a file with {name} (the output extension picks the format; options are the app's own flags).", "artifact_write",
                   {"input": S(), "out": S(), "options": {"type": "array", "maxItems": 12, "items": S(maxLength=100)}}, ["input", "out"]),
            action(app, "verify", f"Real round trip: write a document with {name} headless, re-open it with {name} and observe it with Neyvia's own reader.", "artifact_write", {}, [])]
    if app == "filmcraft":
        clip = {"type": "object", "properties": {"path": S(), "in": {"type": "number", "minimum": 0}, "out": {"type": "number", "minimum": 0}}, "required": ["path"]}
        rows += [action(app, "assemble", "Cut real clips into a new sequence: source in/out per clip, an optional span removed (razor and ripple delete), a centred title; saves the .fcproj.", "artifact_write",
                        {"clips": {"type": "array", "minItems": 1, "maxItems": 40, "items": clip}, "project": S(), "title": S(maxLength=200),
                         "remove": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number", "minimum": 0}},
                         "width": {"type": "integer", "minimum": 16, "maximum": 8192}, "height": {"type": "integer", "minimum": 16, "maximum": 8192}, "fps": {"type": "number", "minimum": 1, "maximum": 120}},
                        ["clips", "project"]),
                 action(app, "export", "Export the active sequence and check the file with ffprobe against the sequence (duration, frames, size, streams).", "artifact_write",
                        {"project": S(), "out": S(), "format": S(maxLength=20)}, ["project", "out"]),
                 action(app, "inspect", "Observe a project's active sequence as a CL Scene: tracks, clips with in/out, effects, markers.", "read", {"project": S()}, ["project"]),
                 action(app, "frames", "Extract PNG frames from a video at given seconds plus a contact sheet (ffmpeg, not FilmCraft).", "artifact_write",
                        {"video": S(), "at": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "number", "minimum": 0}}, "out": S()}, ["video", "at", "out"])]
    if app == "photocraft":
        rows.append(action(app, "layered_edit", "Hand Image Studio's current image (or source) to PhotoCraft for a layered edit saved as PSD: blurred copy, Hue/Saturation adjustment layer, type layer; re-opened and read back.",
                           "artifact_write", {"out": S(), "source": S(), "title": S(maxLength=200), "blur": {"type": "number", "minimum": 0, "maximum": 250},
                                              "saturation": {"type": "integer", "minimum": -100, "maximum": 100}}, ["out"]))
        rows.append(action(app, "texture", "Make a game texture from an image (Image Studio's current one by default): PhotoCraft crops a centred square, adds a Hue/Saturation adjustment layer (kept in a PSD) and writes a power-of-two PNG; Neyvia checks the size and measures the tiling seam.",
                           "artifact_write", {"out": S(), "name": S(maxLength=60), "source": S(), "size": {"type": "integer", "minimum": 8, "maximum": 2048},
                                              "saturation": {"type": "integer", "minimum": -100, "maximum": 100}}, ["out", "name"]))
    if app == "vectorcraft":
        rows.append(action(app, "icon", "Draw a game/inventory icon with VectorCraft on a transparent 256 px artboard (SVG + PNG: a background disc and a star, circle, square, diamond or hexagon, optional letter), scaled to each size; transparent corners and an opaque centre are checked.",
                           "artifact_write", {"out": S(), "name": S(maxLength=60), "shape": {"type": "string", "enum": ["star", "circle", "square", "diamond", "hexagon"]},
                                              "color": S(maxLength=20), "background": S(maxLength=20), "letter": S(maxLength=2),
                                              "sizes": {"type": "array", "minItems": 1, "maxItems": 8, "items": {"type": "integer", "minimum": 8, "maximum": 1024}}}, ["out", "name"]))
    if app == "effectcraft":
        rows.append(action(app, "sprite", "Animate a shape with EffectCraft over one second (spin and pulse keyframes), render every frame with transparency and stack them into a vertical sprite sheet with an atlas (Luanti vertical_frames or any engine's frame grid); frames must move and keep transparent corners.",
                           "artifact_write", {"out": S(), "name": S(maxLength=60), "shape": {"type": "string", "enum": ["star", "ellipse", "rect", "rounded", "polygon"]},
                                              "color": S(maxLength=20), "stroke": S(maxLength=20), "frames": {"type": "integer", "minimum": 2, "maximum": 64},
                                              "size": {"type": "integer", "minimum": 16, "maximum": 512}, "spin": {"type": "number", "minimum": -3600, "maximum": 3600},
                                              "pulse": {"type": "number", "minimum": 0, "maximum": 200}}, ["out", "name"]))
    rows += verb_rows(app, rows)
    rows.append(judge_action(app))
    rows.append(window_action(app))
    return rows


def contract(identity, claim, checked_at, impact, phase="post"):
    return {"id": identity, "phase": phase, "claim": claim, "checkedAt": checked_at, "impact": impact}


GOALS = {  # app -> (verb, the goal the contract proves, in words)
    "wordcraft": ("compose then revise", "a script with a Heading 1 title, Heading 2 sections, a bulleted list and a table, then a tracked revision by a second author: LAYA finds the title, the section headings, one table and tracked changes (w:ins/w:del) in the .docx and reads the rendered page clean"),
    "deckcraft": ("slides", "a deck whose slide 3 is titled as asked on the section layout and whose slide 1 uses the title layout: LAYA reads titles and layouts from the slide parts and OCRs each rendered slide to confirm the title is on it"),
    "designcraft": ("layout", "a one-page layout whose rendered page says the headline and body: LAYA reads the PDF text and glances at the rendered page"),
    "pdfcraft": ("pack", "a two-document review pack whose page 2 is rotated 90 degrees, with 'Page 1 of 2' footers and the asked title: LAYA reads rotation, page text and info with pypdf and glances at each rendered page"),
    "vectorcraft": ("draw", "a logo of at least three paths (a boolean union and a Bezier band) in at most six colours with the asked word: LAYA reads paths, bounds and colours from the SVG geometry"),
    "figcraft": ("components", "a Button component with three instances in an auto-layout screen titled as asked: LAYA reads the node tree (component, instances, texts) from the .figcraft and glances at the exported frames"),
    "cadcraft": ("part", "a 120 x 80 plate with five holes of 8 and 25 mm: LAYA reads circles, diameters and the outline's bounds from the DXF"),
    "gridcraft": ("table", "a sales table whose SUM row has the right cached total and a chart: LAYA reads cells, formulas, sheets and charts from the .xlsx"),
    "photocraft": ("texture", "a 64 x 64 power-of-two texture from Image Studio's image that tiles: LAYA measures size, power of two and the edge seam"),
    "lightcraft": ("develop", "a develop that is brighter and warmer than the source photo: LAYA compares mean luma and red-blue warmth against the source"),
    "effectcraft": ("sprite", "a 16-frame sprite sheet whose frames move and keep transparent corners: LAYA reads the atlas and compares the frames"),
    "soundcraft": ("master", "a mixed track at the asked integrated loudness with a true peak under -1 dBTP: LAYA measures EBU R128 loudness and true peak with ffmpeg"),
    "filmcraft": ("cut", "a cut with the title readable inside its window and a cut where the sequence says: LAYA's video contracts and judge on the export"),
}


def goal_contract(app):
    verb, goal = GOALS[app]
    return contract(f"craft.{app}.goal-judged",
                    f"An agent asks the user's own {APPS[app][0]} for {goal}. The work runs headless through the mod's {verb} action and is accepted only when mod.{app}.judge (LAYA, grant_agent.laya_craft) returns goal true: every goal of the brief is a measured fact of the file and no error predicate fired; a brief the file does not meet is reported as a miss, never passed.",
                    ["grant_agent.proofs_craft_apps.check_goals", "src/grant_agent/laya_craft.py:judge_file", "src/grant_agent/craft_verbs.py", "manuals/cl/laya-craft.cl",
                     "grant_agent.proofs_craft_apps.self_check"],
                    [f"Agents use {APPS[app][0]} for real jobs with goals", "LAYA judges every Craft output type"])


def contracts_for(app):
    name = APPS[app][0]
    if app == "filmcraft":
        return [contract("craft.filmcraft.cut-title-export",
                         "A Neyvia workflow (film-cut-title) cuts real clips with the user's own FilmCraft headless: each clip's source in/out, a span razored out and ripple-deleted, a centred title on V2; the export is accepted only when ffprobe finds a video stream at the sequence size whose frame count equals the sequence's and whose duration matches, frames extracted from it exist, and LAYA's video contracts (render, duration and frames, no black or frozen frames) pass on it while LAYA's judge records its findings.",
                         ["grant_agent.proofs_craft_apps.check_film", "src/grant_agent/craft_apps.py:film_assemble", "src/grant_agent/craft_apps.py:film_export",
                          "src/grant_agent/craft_apps.py:frames", "config/workflows/film-cut-title.json", "grant_agent.proofs_craft_apps.self_check"],
                         ["Agents and workflows edit video for real", "Exports are never called good from an exit code"]), goal_contract(app)]
    if app == "photocraft":
        return [contract("craft.photocraft.image-studio-psd",
                         "Image Studio's current image (bus image:requested) goes to the user's own PhotoCraft headless for a layered edit saved as PSD; Neyvia's own PSD reader finds type, adjustment and two pixel layers at the source size, and PhotoCraft re-opens the same layer stack. The edit comes back: its preview is Image Studio's current image and the newest revision in its history (operation photocraft.layered_edit), and LightCraft, given no photo, develops that image and hands the develop back as the next revision.",
                         ["grant_agent.proofs_craft_apps.check_photo", "src/grant_agent/craft_apps.py:photo_layered_edit", "src/grant_agent/craft_apps.py:psd_layers",
                          "src/grant_agent/craft_apps.py:back_to_studio", "src/grant_agent/craft_verbs.py:light_develop",
                          "grant_agent.proofs_craft_apps.self_check"],
                         ["Image Studio hands images to a layered editor", "Layered PSDs for designers"]), goal_contract(app)]
    return [contract(ROUND_TRIPS[app], f"The user's own {name} writes a document headless, re-opens it, and Neyvia's own reader confirms the content (its verify round trip).",
                     ["grant_agent.craft_apps.verify", "src/grant_agent/craft_apps.py:observe", "grant_agent.proofs_craft_apps.self_check"],
                     [f"Agents use {name} ({APPS[app][1]}) headless"]), goal_contract(app)]


SUITE_CONTRACTS = [
    contract("craft.install.own-copy",
             "A Craft app is used only from the user's own copy (NEYVIA_<APP>_CLI, a linked folder/CLI/portable zip, NEYVIA_CRAFT_HOME or its install folder): a missing path or a program that is not the app's CLI is refused, a zip member outside its folder is refused before extraction, an unlinked app says how to link it and that nothing is downloaded, and every run gets its own scratch folder with no window.",
             ["grant_agent.proofs_craft_apps.check_install", "src/grant_agent/craft_apps.py:link", "src/grant_agent/craft_apps.py:locate", "src/grant_agent/craft_apps.py:cli",
              "grant_agent.proofs_craft_apps.self_check"], ["Trade-dress and patent risk stays with the user's own install", "Nothing appears on screen"], phase="pre"),
    contract("craft.output.observed",
             "Every Craft result that reports files (run, convert, assemble, export, layered edit) is checked through checked(): each reported output exists now with the reported size and sha256 and reads as its format with Neyvia's own reader.",
             ["grant_agent.proofs_craft_apps.checked", "grant_agent.proofs_craft_apps.check", "src/grant_agent/craft_apps.py:run_app", "src/grant_agent/craft_apps.py:convert",
              "grant_agent.proofs_craft_apps.self_check"], ["No Craft output is reported from an exit code alone"], phase="invariant"),
    contract("craft.effects.grounded",
             "Every mutating Craft mod action has a CL effect in cl/craft_effects.py whose observer re-reads the files: a forged hash or an output the action did not write fails it; every read action is classified read; and every Craft manual passes manual.validate against the live tools (schemas as the tools show them, every procedure reference meeting its target), so its procedures can run.",
             ["grant_agent.proofs_craft_apps.check_effects", "src/grant_agent/cl/craft_effects.py", "src/grant_agent/cl/frontier_effects.py", "src/grant_agent/neyvia_manuals.py:validate", "grant_agent.proofs_craft_apps.self_check"],
             ["Agents drive Craft apps through CL without operator stops"], phase="invariant"),
    contract("craft.mod-assets.luanti-loaded",
             "The workflow mod-craft-assets makes a mod's art with the user's own Craft apps: PhotoCraft turns Image Studio's current image into a power-of-two texture (layered PSD kept), VectorCraft draws a transparent inventory icon, EffectCraft renders a transparent animated sprite sheet whose frames move; gamedev packs them into a Luanti mod whose init.lua uses all three (tile, inventory_image, vertical_frames animation), and a real headless Luanti server reports the mod loaded.",
             ["grant_agent.proofs_craft_apps.check_mod_assets", "src/grant_agent/craft_apps.py:photo_texture", "src/grant_agent/craft_apps.py:vector_icon",
              "src/grant_agent/craft_apps.py:effect_sprite", "src/grant_agent/rea_game.py:_template", "config/workflows/mod-craft-assets.json", "grant_agent.proofs_craft_apps.self_check"],
             ["Mod making includes real asset creation", "Game art is checked by Neyvia and loaded by the game, not assumed"]),
    contract("craft.launch-film.routine",
             "The Routine craft-launch-film runs through Neyvia's workflow engine on the user's own Craft apps: WordCraft writes the script, DeckCraft the slides, SoundCraft narrates the script offline (Windows speech) and masters it, FilmCraft cuts slide, footage and slide with the title over the footage and the narration under it; each step's output is accepted only when its mod.<app>.judge returns goal true, and the film's title window and cuts at 2 s and 4 s are measured frame by frame.",
             ["grant_agent.proofs_craft_apps.check_launch_film", "config/workflows/craft-launch-film.json", "src/grant_agent/craft_verbs.py:film_cut",
              "src/grant_agent/craft_verbs.py:sound_master", "src/grant_agent/laya_craft.py:film_facts", "grant_agent.proofs_craft_apps.self_check"],
             ["One brief through four Craft apps as a Routine", "LAYA judges every step, not only the end"]),
    contract("craft.parallel.side-by-side",
             "Two Craft mod actions run at once through Neyvia's mod dispatch: a FilmCraft cut started first does not hold the catalog lock while it works, so a DeckCraft deck started after it finishes while the film is still cutting, and both outputs are observed.",
             ["grant_agent.proofs_craft_apps.check_parallel", "src/grant_agent/module_plugins.py:dispatch", "grant_agent.proofs_craft_apps.self_check"],
             ["Cross-app jobs run in parallel"]),
    contract("craft.chat.outputs",
             "A Craft write verified inside a chat (the gateway's work scope) lands on that chat's Outputs card: the file, its PDF when it has one, and an image preview (a film still, a waveform) as the thumbnail; outside a chat nothing is published, and publishing never undoes a verified effect. The card finds them by the chat list's own id (external:<app>:<device>:<id>), and a Claude Code chat's outputs are filed under that chat, not the owner's HTTP channel.",
             ["grant_agent.proofs_craft_apps.check_chat_outputs", "src/grant_agent/cl/craft_effects.py:to_chat", "src/grant_agent/neyvia_outputs.py:publish", "src/grant_agent/neyvia_outputs.py:listing", "src/grant_agent/claude_code_host.py",
              "grant_agent.proofs_craft_apps.self_check"], ["Chat cards preview Craft output with Open"]),
    contract("craft.nightshift.job",
             "The craft-launch-film Routine handed to Night Shift (workflow.nightshift) is a dormant, headless task whose prompt names one exact run; Night Shift refuses the worker's report until that run reads back completed through neyvia.workflow.run_get, and then verifies the Craft job from the run itself.",
             ["grant_agent.proofs_craft_apps.check_nightshift_job", "src/grant_agent/neyvia_workflows.py:nightshift_task", "src/grant_agent/nightshift_evidence.py:check",
              "config/workflows/craft-launch-film.json", "grant_agent.proofs_craft_apps.self_check"], ["Night Shift runs Craft jobs overnight and checks them"]),
    contract("craft.rsi.gap",
             "A Craft engine that refuses a command or parameter (unknown command, bad parameters, not supported) records one suggestion (source craft) naming the refused command, the app version and the app's own words, which the self-improvement loop's observe step lists as a weakness; a good run records none, and a repeat is the same suggestion.",
             ["grant_agent.proofs_craft_apps.check_rsi_gap", "src/grant_agent/craft_apps.py:note_gap", "src/grant_agent/rsi_loop.py:observe", "grant_agent.proofs_craft_apps.self_check"],
             ["The self-improvement loop turns Craft gaps into work"]),
    contract("craft.artcraft.window",
             "The person's own ArtCraft is linked from an installed or unpacked artcraft.exe (an installer is refused, never run) with its version read from the executable's resource; mod.craft.artcraft_window opens it on Neyvia's private agent desktop with its profile in the task area, LAYA reads its signed-out home and credits, a click is refused (Neyvia never signs in, signs up or spends credits), and the zero-disturbance guard records nothing on the person's desktop.",
             ["grant_agent.proofs_craft_apps.check_artcraft", "src/grant_agent/craft_gui.py:artcraft_link", "src/grant_agent/craft_gui.py:window", "src/grant_agent/cua_desktop.py:admit_craft_gui",
              "grant_agent.proofs_craft_apps.self_check"], ["The ArtCraft main app works with Neyvia without an account", "Nothing appears on the person's screen"]),
    contract("craft.gui.agent-desktop",
             "A Craft app's own window opens on Neyvia's private agent desktop (mod.<app>.window): DeckCraft shows the agent's deck, LAYA reads slide 1 from the window's pixels, a background click on the second slide's thumbnail LAYA read moves the app to slide 2 (LAYA reads Slide 2 of 3), and the zero-disturbance guard records no foreground change, new visible window or injected input on the person's desktop.",
             ["grant_agent.proofs_craft_apps.check_gui", "src/grant_agent/craft_gui.py:window", "src/grant_agent/cua_desktop.py:admit_craft_gui", "src/grant_agent/cua_fast.py",
              "grant_agent.proofs_craft_apps.self_check"], ["LAYA glance and computer use on Craft windows", "Nothing appears on the person's screen"]),
    contract("craft.agent-turn.lessons",
             "What a real agent turn tripped on stays fixed: image files given to mod.filmcraft.cut as clip paths become held stills, LAYA measures the cut out of a still and back into one at the planned times (a planned cut the film lacks fails), and a narrated SoundCraft master fades out although its length in seconds rounds a sample short of the clip end, still mastered to -16 LUFS under -1 dBTP; and a Craft preference saved with app and task cues is recalled from a situation that names them only in words.",
             ["grant_agent.proofs_craft_apps.check_agent_lessons", "src/grant_agent/craft_verbs.py:_held_shots", "src/grant_agent/craft_verbs.py:sound_master", "src/grant_agent/laya_craft.py:film_facts",
              "src/grant_agent/memory_recall.py:matched_cues",
              "grant_agent.proofs_craft_apps.self_check"], ["A real agent turn does a cross-app job judged by LAYA"]),
]


def chapter(title):
    return {"title": title, **{key: {} for key in ("state", "actions", "checks", "procedures", "judge")}, **{key: [] for key in ("pitfalls", "frontier", "guidance")}}


def manual(mid, title, rows, contracts, guidance, frontier, pitfalls):
    content = chapter(title)
    schemas = {}
    status = next(r for r in rows if r["name"].endswith(".status"))["name"]
    info = next((r["name"] for r in rows if r["name"].endswith(".info")), None)
    judge = next((r["name"] for r in rows if r["name"].endswith(".judge")), None)
    content["checks"]["linked"] = {"tool": status, "args": {}, "expect": {"path": "ok", "op": "eq", "value": True}}
    content["state"]["installed"] = {"tool": status, "args": {}, "inputs": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                                     "shape": {"type": "object", "properties": {"ok": {"type": "boolean"}, "linked": {"type": "boolean"}, "version": {"type": "string"}}}}
    if info:
        content["checks"]["wrote"] = {"tool": info, "args": {"file": {"$result": "made.path"}}, "expect": {"path": "observed.exists", "op": "eq", "value": True}}
        content["checks"]["observed"] = {"tool": info, "args": {"file": {"$input": "file"}}, "expect": {"path": "observed.exists", "op": "eq", "value": True}}
        content["state"]["reading"] = {"tool": info, "args": {"file": {"$input": "file"}},
                                       "inputs": {"type": "object", "properties": {"file": S()}, "required": ["file"], "additionalProperties": False},
                                       "shape": {"type": "object", "properties": {"reading": OBJ, "observed": OBJ}, "required": ["observed"]}}
    if judge:
        content["checks"]["goal"] = {"tool": judge, "args": {"file": {"$result": "made.path"}, "brief": {"$input": "brief"}}, "expect": {"path": "goal", "op": "eq", "value": True}}
        content["state"]["judged"] = {"tool": judge, "args": {"file": {"$input": "file"}, "brief": {"$input": "brief"}},
                                      "inputs": {"type": "object", "properties": {"file": S(), "brief": BRIEF}, "required": ["file", "brief"], "additionalProperties": False},
                                      "shape": {"type": "object", "properties": {"goal": {"type": "boolean"}, "goals": OBJ, "errors": {"type": "array"}, "renders": {"type": "array"}},
                                                "required": ["goal", "goals"]}}
    for row in rows:
        key = row["name"].removeprefix("neyvia.")
        verb = key.rsplit(".", 1)[1]
        # The manual records the schema exactly as the live tool shows it (manual.validate compares them): the mod loader
        # passes only properties and required, and every native tool also advertises its non-empty required values.
        schemas[row["name"]] = NativeToolSpec(row["name"], "", "mod", {"type": "object", "properties": row["inputSchema"]["properties"],
                                                                     "required": row["inputSchema"]["required"]}).input_schema
        writes = row["mutability"] != "read" and verb not in {"link"}
        content["actions"][key] = {"tool": row["name"], "schema": row["name"], "returns": WRITE_RETURNS if writes else OBJ, "pre": PRE.format(app=mid),
                                   "effect": row["description"], "reversible": row["mutability"] == "read"}
        required = row["inputSchema"]["required"]
        inputs = {"type": "object", "properties": {k: row["inputSchema"]["properties"][k] for k in required}, "required": required, "additionalProperties": False}
        check = "wrote" if writes and info else ("observed" if verb == "info" else "linked")
        if verb == "inspect":
            content["checks"]["inspected"] = {"tool": row["name"], "args": {"project": {"$input": "project"}}, "expect": {"path": "ok", "op": "eq", "value": True}}
            check = "inspected"
        procedure = f"verify-{mid}" if verb == "verify" else verb.replace("_", "-")
        steps = [{"action": key, "args": {k: {"$input": k} for k in required}, "save": "made", "check": check}]
        judged = next((spec[4] for spec in VERBS.get(mid, []) if spec[0] == verb), None)
        if judge and judged:  # a made thing is done when LAYA finds every goal of the brief true of it
            inputs = {**inputs, "properties": {**inputs["properties"], "brief": BRIEF}, "required": [*required, "brief"]}
            if judged != "path":
                content["checks"]["goal-" + judged] = {"tool": judge, "args": {"file": {"$result": "made." + judged}, "brief": {"$input": "brief"}},
                                                       "expect": {"path": "goal", "op": "eq", "value": True}}
            steps.append({"action": judge.removeprefix("neyvia."), "args": {"file": {"$result": "made." + judged}, "brief": {"$input": "brief"}}, "save": "judged",
                          "check": "goal" if judged == "path" else "goal-" + judged})
        if verb == "judge":
            content["checks"]["judged-goal"] = {"tool": row["name"], "args": {"file": {"$input": "file"}, "brief": {"$input": "brief"}},
                                                "expect": {"path": "goal", "op": "eq", "value": True}}
            inputs = {"type": "object", "properties": {"file": S(), "brief": BRIEF}, "required": ["file", "brief"], "additionalProperties": False}
            steps = [{"action": key, "args": {"file": {"$input": "file"}, "brief": {"$input": "brief"}}, "save": "judged", "check": "judged-goal"}]
        content["procedures"][procedure] = {"goal": row["description"] + (" Done when LAYA's judge finds every goal of the brief true." if len(steps) > 1 else ""),
                                            "inputs": inputs, "steps": steps}
    for name, goal, properties, required, chain in CHAINS.get(mid, []):
        # An input a step passes on carries that action's own limits (manual.validate proves each reference meets them),
        # and an optional one gets the neutral default the verbs read as "not given" (0 = whole length, "" = none).
        live = {row["name"].removeprefix("neyvia."): row["inputSchema"]["properties"] for row in rows}
        properties = dict(properties)
        for verb, args, _, _ in chain:
            for arg, ref in args.items():
                if isinstance(ref, dict) and set(ref) == {"$input"} and ref["$input"] in properties:
                    schema = {**live.get(f"mod.{mid}.{verb}", {}).get(arg, properties[ref["$input"]])}
                    if ref["$input"] not in required and "default" not in schema:
                        schema["default"] = VERB_DEFAULTS.get(arg, {"number": 0, "integer": 0, "string": "", "boolean": False}[schema["type"]])
                    properties[ref["$input"]] = schema
        for verb, args, save, check in chain:  # a written step saved under another name is checked on that result
            if check == "wrote" and save != "made":
                content["checks"]["wrote-" + save] = {**content["checks"]["wrote"], "args": {"file": {"$result": save + ".path"}}}
        content["procedures"][name] = {"goal": goal, "inputs": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
                                       "steps": [{"action": f"mod.{mid}.{verb}", "args": args, "save": save,
                                                  "check": "wrote-" + save if check == "wrote" and save != "made" else check} for verb, args, save, check in chain]}
    if mid in JUDGE_POINTS:
        point, options, question = JUDGE_POINTS[mid]
        content["judge"][point] = {"question": question, "options": options,
                                   "constraints": "Taste, not a measured fact: answer from the renders the judge action returns and the brief; LAYA's findings and goal misses are facts and are fixed first. Procedures never stop here."}
    content["guidance"] = guidance + [
        "Judge before you hand over: every verb's result goes to mod." + mid + ".judge with a brief of the goals the person asked for; fix each goal miss and error LAYA names, then judge again. The judge's renders are what you look at.",
        "Preferences live in Neyvia memory: when the person states one for this app (a narrator voice, a loudness target, an author name, brand colours, a film size), save it with neyvia.memory.remember {kind: preference, key: '" + mid + " <setting>', cues: {app: ['" + mid + "']}}; before a job, neyvia.memory.recall {situation: '" + mid + " job'} and pass what comes back as the verb's arguments.",
        "To see or operate the app itself, mod." + mid + ".window opens a file in its own window on the private agent desktop, LAYA reads the window, and click/expect act on and check what LAYA read; nothing appears on the person's screen (the guard receipt says so).",
        "Inside a chat, every verified output lands on the chat's Outputs card with Open (and an image preview: a still for films, a waveform for audio, the PDF for documents and decks).",
        "Installs switched off from Marketplace > Apps & mods; read this manual and the declared permissions, then enable it and link your own copy."]
    content["frontier"] = frontier
    content["pitfalls"] = pitfalls
    return {"schema": "neyvia.manual.v1", "id": mid, "kind": "environment", "schemas": schemas, "chapters": {"overview": content},
            "proofs": {**PROOFS, "contracts": contracts}}


PITFALLS = [{"failure": "The app is not linked", "recovery": "Link your own copy with mod.<app>.link (folder, -cli.exe or portable zip); Neyvia never downloads or bundles a Craft app."},
            {"failure": "The app crashed or refused a step (early alpha)", "recovery": "The error carries the app's own words and exit code; read it, change the step, and never retry blindly. Outputs are only reported when Neyvia observed them."},
            {"failure": "An output exists but is wrong", "recovery": "Read the observed block (ffprobe streams and duration, PSD layers, OOXML text, PDF pages); never call an output good from an exit code."}]


def write(folder, mid, row, document, host_checks):
    folder.mkdir(parents=True, exist_ok=True)
    # The mods' own mutability, not the live registry: this run is what creates the registry's rows.
    text = manual_to_cl(document, {a["name"]: {"mutability_class": a["mutability"]} for a in row["actions"]})
    (folder / "manual.cl").write_text(text, encoding="utf-8")
    (folder / "host-contract.json").write_text(json.dumps({"schema": "neyvia.source-contracts.v1", "checks": host_checks}, indent=1) + "\n", encoding="utf-8")
    (folder / "neyvia.module.json").write_text(json.dumps(row, indent=1) + "\n", encoding="utf-8")
    (REPO / "manuals/cl" / f"{mid}.cl").write_text(text, encoding="utf-8")


def author_app(app):
    name, purpose, formats, tested = APPS[app]
    folder = REPO / "apps" / app
    rows = actions_for(app)
    mod = folder / f"{app}_mod.py"
    readme = folder / "README.md"
    files = [f"apps/{app}/{app}_mod.py", f"apps/{app}/manual.cl", f"apps/{app}/host-contract.json", *([f"apps/{app}/README.md"] if readme.exists() else [])]
    row = {"requires": {"neyviaApi": ">=1.0 <2"}, "schema": "neyvia.module.v1", "id": app, "name": name,
           "purpose": f"Agent-usable {name} (ArtCraft/storytold, {purpose}) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.",
           "files": files, "manual": app, "sourceManual": "manual.cl", "contract": "host-contract.json", "ownerSurface": "Marketplace / Mods",
           "settings": ["enabled"], "events": [], "dependencies": ["craft"],
           "permissions": [f"Runs your own copy of {name} ({app}-cli) headless: no window, its own scratch folder, a time limit",
                           f"window only: opens {name}'s own window on Neyvia's private agent desktop (never your screen) and reads it",
                           "Reads the files you name and writes the outputs you name", "Never downloads or bundles the app; no network"],
           "actions": rows, "upstream": {"repository": REPOSITORY.format(app=app), "license": "MIT OR Apache-2.0", "version": tested},
           "sourceRepository": REPOSITORY.format(app=app), "license": "Apache-2.0",
           "credit": CREDIT.format(name=name, app=app)}
    mod.parent.mkdir(parents=True, exist_ok=True)
    mod.write_text(f'"""{name} (ArtCraft/storytold) for Neyvia agents: the shared Craft pattern in grant_agent.craft_apps, from your own copy."""\n'
                   "from grant_agent.craft_apps import mod_actions\n\n"
                   f"globals().update(mod_actions({app!r}))\n", encoding="utf-8")
    document = manual(app, row["purpose"], rows, contracts_for(app), GUIDANCE[app], [*FRONTIER[app], CREDIT.format(name=name, app=app)],
                      [{**p, "recovery": p["recovery"].replace("<app>", app)} for p in PITFALLS])
    write(folder, app, row, document, [f"{app}.verify-{app}"])
    return row


def author_suite():
    folder = REPO / "apps" / "craft"
    rows = [action("craft", "status", "Every Craft app at once: linked or not, version against the tested version, working headless.", "read", {}, []),
            action("craft", "link", "Link every Craft app found under one folder of your own copies (portable zips or install folders). Nothing is downloaded.",
                   "artifact_write", {"path": S()}, ["path"]),
            action("craft", "artcraft_status", "Whether your own ArtCraft (the suite's AI image and video IDE) is linked: its artcraft.exe, version and source. Generation in ArtCraft uses your own account and credits; Neyvia never signs in or spends them.", "read", {}, []),
            action("craft", "artcraft_link", "Link your installed or unpacked artcraft.exe (or the folder holding it). An installer is refused: Neyvia never runs one and never downloads ArtCraft.",
                   "artifact_write", {"path": S()}, ["path"]),
            action("craft", "artcraft_window", "Open ArtCraft's own window on Neyvia's private agent desktop (never your screen) and read it with LAYA: what it shows, whether it is signed in, the credits it states. Read-only: Neyvia never clicks in ArtCraft, signs in, signs up or spends credits.",
                   "artifact_write", {"out": S(), "expect": S()}, [])]
    for row in rows:
        row["file"] = "apps/craft/craft_mod.py"
    row = {"requires": {"neyviaApi": ">=1.0 <2"}, "schema": "neyvia.module.v1", "id": "craft", "name": "Craft apps",
           "purpose": "The ArtCraft Craft suite (storytold: FilmCraft, PhotoCraft, WordCraft, PdfCraft, VectorCraft, LightCraft, DesignCraft, EffectCraft, GridCraft, CadCraft, DeckCraft, SoundCraft, FigCraft) from your own copies: link and check them in one place.",
           "files": ["apps/craft/craft_mod.py", "apps/craft/manual.cl", "apps/craft/host-contract.json"], "manual": "craft", "sourceManual": "manual.cl",
           "contract": "host-contract.json", "ownerSurface": "Marketplace / Mods", "settings": ["enabled"], "events": [], "dependencies": [],
           "permissions": ["Runs each linked Craft CLI with --version, headless", "Opens your linked ArtCraft only on Neyvia's private agent desktop, read-only: never signs in or spends credits", "Extracts a portable zip you name into a new empty folder under ~/.neyvia/craft/apps", "Never downloads or bundles a Craft app; no network"],
           "actions": rows, "sourceRepository": "https://github.com/storytold", "license": "Apache-2.0",
           "credit": "The Craft apps are by the ArtCraft team (storytold), MIT OR Apache-2.0; Neyvia runs your own unmodified copies."}
    (folder).mkdir(parents=True, exist_ok=True)
    (folder / "craft_mod.py").write_text('"""The Craft suite: link and check every ArtCraft app from your own copies (grant_agent.craft_apps)."""\n'
                                        "from grant_agent.craft_apps import suite_link, suite_status\n\n\n"
                                        "def status(args, *, root):\n    return suite_status(args, root=root)\n\n\n"
                                        "def link(args, *, root):\n    return suite_link(args, root=root)\n\n\n"
                                        "def artcraft_status(args, *, root):\n    from grant_agent.craft_gui import artcraft_status as status\n    return status(root)\n\n\n"
                                        "def artcraft_link(args, *, root):\n    from grant_agent.craft_gui import artcraft_link as link\n    return link(args[\"path\"], root)\n\n\n"
                                        "def artcraft_window(args, *, root):\n    from pathlib import Path\n    from grant_agent.craft_gui import window\n"
                                        "    out = args.get(\"out\")\n    out = str(out if Path(out).is_absolute() else Path(root) / out) if out else None\n"
                                        "    return window(\"artcraft\", None, root=root, out=out, expect=args.get(\"expect\"))\n", encoding="utf-8")
    guidance = ["Craft apps are clean-room Rust rewrites of Adobe and Office tools by the ArtCraft team, each driven by engine commands over CLI, JSON and MCP. Neyvia runs each one's headless CLI.",
                "Start with mod.craft.status; link a folder holding your copies with mod.craft.link (each portable zip is extracted into its own new empty folder), or one app with mod.<app>.link.",
                "Each app's manual (filmcraft, photocraft, wordcraft, pdfcraft, vectorcraft, lightcraft, designcraft, effectcraft, gridcraft, cadcraft, deckcraft, soundcraft, figcraft) lists its commands and a real round trip (mod.<app>.verify).",
                "Routines: craft-launch-film (WordCraft script, DeckCraft slides, SoundCraft narration, FilmCraft cut, each judged by LAYA), film-cut-title, photo-layered-edit (Image Studio image to a layered PSD and back) and mod-craft-assets (game art into a Luanti mod).",
                "Cross-app jobs that do not depend on each other (a deck and a film) run as separate Routine runs (wait: false) or parallel lanes; each app runs as its own headless process.",
                "ArtCraft itself (the suite's AI image/video IDE) is linked with mod.craft.artcraft_link and seen with mod.craft.artcraft_window on the private agent desktop; its generation needs the person's own account and credits, so Neyvia only reads its window and never signs in, signs up or spends credits.",
                "LAYA judges every Craft output type (mod.<app>.judge; skill laya-craft): documents and slides from their structure and their renders, vector geometry, image pixels, audio loudness, sheets, drawings, designs and films frame by frame."]
    frontier = ["The apps are early alpha (FilmCraft 0.8, PhotoCraft 0.9, FigCraft 0.6 ...): a crash comes back with the app's exact error; the tested versions are listed by mod.craft.status.",
                "Neyvia never bundles a Craft app (trade dress and patent risk stay with the user's own install)."]
    document = manual("craft", row["purpose"], rows, SUITE_CONTRACTS, guidance, frontier, PITFALLS[:2])
    write(folder, "craft", row, document, ["craft.status"])
    return row


def main():
    author_suite()
    print("authored craft")
    for app in APPS:
        author_app(app)
        print("authored", app)


if __name__ == "__main__":
    main()
