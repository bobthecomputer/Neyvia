"""The Craft apps' own verbs for agents: each turns a plain request (a deck of titled slides, a logo from
shapes and paths, a plate with holes, a mixed and normalised track) into the app's engine commands, runs
it headless through craft_apps.run_app, and reads the result back with Neyvia's own readers.

The step recipes were found by running each tested app version headless and reading its files back; the
ids, parameter names and quirks they rely on are noted where they matter. A verb never overwrites a file.
Goals are judged separately by LAYA (laya_craft.judge_file, the mod action <app>.judge), so a procedure
reads: make it with the verb, then judge it against the brief.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .craft_apps import CraftError, cli, observe, run_app, scratch, status
from .proofs_craft_apps import checked
from .subprocess_utils import hidden_windows_subprocess_kwargs


def _new(path, *suffixes):
    """The output file a verb writes: one of the given formats, not there yet (Craft verbs never overwrite)."""
    if not path:
        raise CraftError("Name the output file (out)")
    path = Path(path).resolve()
    if suffixes and path.suffix.lower() not in suffixes:
        raise CraftError(f"out must end with {' or '.join(suffixes)}")
    if path.exists():
        raise CraftError(f"Already exists (Craft verbs never overwrite): {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _sibling(path, suffix):
    target = path.with_suffix(suffix)
    if target.exists():
        raise CraftError(f"Already exists (Craft verbs never overwrite): {target}")
    return target


def _colour(value, default=None):
    value = value or default
    if value in (None, "none"):
        return None
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
        raise CraftError(f"Colours are #rrggbb: {value!r}")
    return value


def _col(index):
    """0-based column index to spreadsheet letters (0 -> A, 26 -> AA)."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


# ---------------------------------------------------------------- VectorCraft: shapes, paths, boolean ops, text

_VECTOR_SHAPES = {
    "rect": ("shape.rectangle", ("x", "y", "width", "height", "radius")),
    "ellipse": ("shape.ellipse", ("x", "y", "width", "height")),
    "star": ("shape.star", ("cx", "cy", "radius1", "radius2", "points")),
    "polygon": ("shape.polygon", ("cx", "cy", "radius", "sides")),
    "path": ("path.create", ("d", "anchors", "closed")),
}
_PATHFINDER = {"unite": "object.pathfinder.unite", "subtract": "object.pathfinder.minusFront", "intersect": "object.pathfinder.intersect",
               "exclude": "object.pathfinder.exclude"}


def _paint(item):
    steps = []
    if "fill" in item:
        fill = _colour(item["fill"])
        steps.append({"id": "paint.setFill", "params": {"color": fill} if fill else {"none": True}})
    if "stroke" in item:
        stroke = _colour(item["stroke"])
        steps.append({"id": "paint.setStroke", "params": {"color": stroke} if stroke else {"none": True}})
    if item.get("strokeWidth"):
        steps.append({"id": "stroke.set", "params": {"weight": float(item["strokeWidth"]), "cap": "round", "join": "round"}})
    return steps


@checked("craft.output.observed")
def vector_draw(out, *, root=None, width=512, height=512, shapes=(), texts=(), formats=("png",)):
    """Draw with VectorCraft: shapes (rect, ellipse, circle, star, polygon), Bezier paths (SVG d or anchors with
    in/out handles), boolean operations on earlier shapes (unite, subtract, intersect, exclude), fills, strokes
    and text, on a transparent artboard; writes the SVG plus each requested format (png, pdf, eps, ai)."""
    svg = _new(out, ".svg")
    extra = [_sibling(svg, "." + f.lower().lstrip(".")) for f in formats or ()]
    if not shapes and not texts:
        raise CraftError("Draw at least one shape or text")
    steps = [{"id": "file.new", "params": {"width": int(width), "height": int(height), "units": "Pixels", "backgroundContents": "transparent",
                                           "name": svg.stem}}]
    ids, live, next_id = {}, set(), 2  # a new document is object 1; every new object (a boolean result too) takes the next id
    for index, item in enumerate(shapes):
        if "op" in item:
            op = _PATHFINDER.get(item["op"])
            of = [ids.get(int(i)) for i in item.get("of", [])]
            if not op or len(of) < 2 or None in of or not set(of) <= live:
                raise CraftError(f"shape {index}: an op is {{op: unite|subtract|intersect|exclude, of: [two or more earlier shape indexes still on the artboard]}}")
            steps += [{"id": "select.set", "params": {"ids": of}}, {"id": op, "params": {}}]
            live -= set(of)
        else:
            kind = item.get("kind", "rect")
            if kind == "circle":
                r = float(item["r"])
                item = {**item, "kind": "ellipse", "x": float(item["cx"]) - r, "y": float(item["cy"]) - r, "width": 2 * r, "height": 2 * r}
                kind = "ellipse"
            if kind not in _VECTOR_SHAPES:
                raise CraftError(f"shape {index}: kind is rect, ellipse, circle, star, polygon or path")
            command, keys = _VECTOR_SHAPES[kind]
            params = {k: item[k] for k in keys if k in item}
            if kind == "path" and not (params.get("d") or params.get("anchors")):
                raise CraftError(f"shape {index}: a path needs d (SVG path data) or anchors [{{x,y,in?,out?}}]")
            steps.append({"id": command, "params": params})
        ids[index] = next_id
        live.add(next_id)
        next_id += 1
        steps += _paint(item)
    for text in texts:
        steps.append({"id": "text.create", "params": {"x": text.get("x", width / 2), "y": text.get("y", height / 2), "text": str(text["text"])[:200],
                                                      "size": text.get("size", 48), "justify": text.get("justify", "center"),
                                                      "color": _colour(text.get("color"), "#000000")}})
        next_id += 1
    done = run_app("vectorcraft", root=root, steps=steps, outputs=[svg, *extra])
    seen = done["outputs"][0]
    return {**done, "svg": str(svg), "paths": seen.get("paths"), "bounds": seen.get("bounds"), "colours": seen.get("colours"),
            "checks": {"drawn": seen.get("elements", 0) >= len(live) + len(texts), "exports": all(o.get("exists") for o in done["outputs"])}}


# ---------------------------------------------------------------- FigCraft: a component, instances, auto layout

@checked("craft.output.observed")
def fig_components(out, *, root=None, component=None, screen=None, items=(), scale=1):
    """Design with FigCraft: a main component (a button: background, label), a screen frame with vertical auto
    layout, a title and one instance of the component per item with its label overridden; saves the
    .figcraft and exports the screen frame as PNG. Neyvia reads the node tree back (types, instances, bounds)."""
    target = _new(out, ".figcraft")
    png = _sibling(target, ".png")
    c = {"name": "Button", "width": 240, "height": 56, "fill": "#1f6f4a", "radius": 12, "label": "Continue", "textColor": "#ffffff", "fontSize": 22,
         **(component or {})}
    s = {"name": "Screen", "width": 360, "height": 480, "fill": "#f4efe6", "layout": "vertical", "padding": 24, "gap": 16, "title": "",
         "titleSize": 28, "titleColor": "#1b1b1b", **(screen or {})}
    items = [str(i)[:80] for i in items or []]
    if not items:
        raise CraftError("items: one label per instance of the component")
    left = int(c["width"]) + 160
    steps = [{"id": "frame.create", "params": {"x": 0, "y": 0, "width": c["width"], "height": c["height"], "name": c["name"]}},  # id 2
             {"id": "node.set", "params": {"ids": [2], "props": {"fills": [], "cornerRadius": c["radius"]}}},
             {"id": "shape.rectangle", "params": {"x": 0, "y": 0, "width": c["width"], "height": c["height"], "parent": 2,
                                                   "props": {"fill": _colour(c["fill"]), "cornerRadius": c["radius"], "name": "Bg"}}},  # id 3
             {"id": "text.create", "params": {"text": c["label"], "x": 24, "y": max(0, (int(c["height"]) - int(c["fontSize"]) * 1.3) / 2), "parent": 2,
                                              "props": {"fontSize": c["fontSize"], "fill": _colour(c["textColor"]), "name": "Label"}}},  # id 4
             {"id": "component.create", "params": {"ids": [2]}},
             {"id": "frame.create", "params": {"x": left, "y": 0, "width": s["width"], "height": s["height"], "name": s["name"]}},  # id 5
             {"id": "node.set", "params": {"ids": [5], "props": {"fill": _colour(s["fill"]), "layout": s["layout"], "padding": s["padding"],
                                                                  "gap": s["gap"], "crossAlign": s.get("crossAlign", "center")}}}]
    next_id = 6
    if s["title"]:
        steps.append({"id": "text.create", "params": {"text": s["title"], "x": 0, "y": 0, "parent": 5,
                                                      "props": {"fontSize": s["titleSize"], "fill": _colour(s["titleColor"]), "name": "Title"}}})
        next_id += 1
    for label in items:  # an instance takes three ids: the instance, then its Bg and Label copies
        instance, copy = next_id, next_id + 2
        steps += [{"id": "instance.create", "params": {"component": 2, "parent": 5}},
                  {"id": "node.set", "params": {"ids": [instance], "props": {"name": label}}},
                  {"id": "node.set", "params": {"ids": [copy], "props": {"characters": label}}}]
        next_id += 3
    steps.append({"id": "file.export", "params": {"ids": [5], "format": "png", "scale": scale, "path": str(png)}})
    done = run_app("figcraft", root=root, steps=steps, outputs=[target])
    tree, image = done["outputs"][0], observe(png)
    if not image.get("exists"):
        raise CraftError("FigCraft saved the design but did not export the screen PNG")
    labels = [i["name"] for i in tree.get("instances", [])]
    checks = {"component": c["name"] in tree.get("components", []), "instances": labels == items,
              "png": [image.get("width"), image.get("height")] == [int(s["width"]) * scale, int(s["height"]) * scale]}
    if not all(checks.values()):
        raise CraftError("The design is not what was asked: " + json.dumps({"checks": checks, "instances": labels, "png": image})[:900])
    return {**done, "outputs": [tree, image], "png": str(png), "instances": labels, "checks": checks}


# ---------------------------------------------------------------- CadCraft: a plate with holes, slots and dimensions

@checked("craft.output.observed")
def cad_part(out, *, root=None, width=120, height=80, fillet=0, holes=(), slots=(), dimensions=True, title=""):
    """Draft a part with CadCraft on named layers: a rectangular outline (optional fillet), round holes
    {x, y, d}, closed slots {x0, y0, x1, y1}, linear dimensions and a title; saves DXF plus a PNG plot.
    Neyvia reads the DXF geometry back: holes and diameters, the outline's bounds, the dimension values."""
    dxf = _new(out, ".dxf")
    png = _sibling(dxf, ".png")
    w, h = float(width), float(height)
    steps = [{"id": "layer.new", "params": {"name": "OUTLINE", "color": 7, "current": True}},
             {"id": "rectang", "params": {"p1": [0, 0], "p2": [w, h], **({"fillet": float(fillet)} if fillet else {})}}]
    if holes:
        steps.append({"id": "layer.new", "params": {"name": "HOLES", "color": 1, "current": True}})
        for hole in holes:
            if not (0 < float(hole["x"]) < w and 0 < float(hole["y"]) < h):
                raise CraftError(f"hole {hole} is outside the {w}x{h} outline")
            steps.append({"id": "circle.cd", "params": {"center": [float(hole["x"]), float(hole["y"])], "diameter": float(hole["d"])}})
    if slots:
        steps.append({"id": "layer.new", "params": {"name": "SLOT", "color": 3, "current": True}})
        for slot in slots:
            x0, y0, x1, y1 = (float(slot[k]) for k in ("x0", "y0", "x1", "y1"))
            steps.append({"id": "pline", "params": {"vertices": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "closed": True}})
    if dimensions:
        steps += [{"id": "layer.new", "params": {"name": "DIMS", "color": 2, "current": True}},
                  {"id": "dimlinear", "params": {"p1": [0, 0], "p2": [w, 0], "at": [w / 2, -14]}},
                  {"id": "dimlinear", "params": {"p1": [w, 0], "p2": [w, h], "at": [w + 14, h / 2]}}]
    if title:
        steps.append({"id": "text", "params": {"at": [0, h + 6], "text": str(title)[:120], "height": 5}})
    done = run_app("cadcraft", root=root, steps=steps, outputs=[dxf, png])
    seen = done["outputs"][0]
    bounds = seen.get("geometryBounds")
    checks = {"holes": len(seen.get("circles", [])) == len(holes), "outline": bool(bounds) and abs(bounds[2] - bounds[0] - w) < 1e-6 and abs(bounds[3] - bounds[1] - h) < 1e-6,
              "dimensions": sorted(seen.get("dimensions", [])) == (sorted([w, h]) if dimensions else []), "plot": done["outputs"][1].get("width", 0) > 0}
    if not all(checks.values()):
        raise CraftError("The part is not what was asked: " + json.dumps({"checks": checks, "dxf": {k: seen.get(k) for k in ("circles", "geometryBounds", "dimensions")}})[:900])
    return {**done, "dxf": str(dxf), "png": str(png), "holes": seen.get("circles"), "bounds": bounds, "checks": checks}


# ---------------------------------------------------------------- GridCraft: a formatted table with totals and a chart

def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@checked("craft.output.observed")
def grid_table(out, *, root=None, rows=(), sheet="Sheet1", totals=("sum",), number_format="#,##0.00", chart=None, sheets=()):
    """Build a workbook with GridCraft: a header row in bold on a coloured fill, the data rows, total rows
    (SUM and/or AVERAGE under every numeric column), a number format, an optional chart and more sheets;
    GridCraft computes every formula and Neyvia reads the cached values back from the .xlsx."""
    xlsx = _new(out, ".xlsx")
    rows = [list(r) for r in rows or []]
    if len(rows) < 2:
        raise CraftError("rows: a header row and at least one data row")
    width = max(len(r) for r in rows)
    last = len(rows)
    numeric = [c for c in range(width) if all(_number(r[c]) or (isinstance(r[c], str) and r[c].startswith("=")) for r in rows[1:] if c < len(r))
               and any(_number(r[c]) for r in rows[1:] if c < len(r))]
    body = [list(r) + [""] * (width - len(r)) for r in rows]
    labels = {"sum": ("Total", "SUM"), "average": ("Average", "AVERAGE")}
    for kind in totals or ():
        if kind not in labels:
            raise CraftError("totals are sum and/or average")
        label, fn = labels[kind]
        body.append([label if c == 0 else (f"={fn}({_col(c)}2:{_col(c)}{last})" if c in numeric else "") for c in range(width)])
    end = f"{_col(width - 1)}{len(body)}"
    steps = [{"id": "sheet.rename", "params": {"name": sheet}},
             {"id": "range.setValues", "params": {"range": "A1", "values": body}},
             {"id": "home.bold", "params": {"range": f"A1:{_col(width - 1)}1", "on": True}},
             {"id": "home.fillColor", "params": {"range": f"A1:{_col(width - 1)}1", "color": "#1F6F4A"}},
             {"id": "home.fontColor", "params": {"range": f"A1:{_col(width - 1)}1", "color": "#FFFFFF"}}]
    if len(body) > last:
        steps.append({"id": "home.bold", "params": {"range": f"A{last + 1}:{end}", "on": True}})
    for c in numeric:
        steps.append({"id": "home.numberFormat", "params": {"range": f"{_col(c)}2:{_col(c)}{len(body)}", "code": number_format}})
    if chart:
        series = chart.get("range") or f"A1:{_col(max(numeric or [1]))}{last}"
        steps.append({"id": "insert.chart", "params": {"range": series, "type": chart.get("type", "column"), "subtype": chart.get("subtype", "clustered"),
                                                       "title": str(chart.get("title", ""))[:120], "at": chart.get("at", f"{_col(width + 1)}2")}})
    for extra in sheets or ():  # home.insertSheet makes the new sheet active, so its values land there
        steps += [{"id": "home.insertSheet", "params": {"name": extra["name"]}},
                  {"id": "range.setValues", "params": {"range": "A1", "values": [list(r) for r in extra["rows"]]}}]
    done = run_app("gridcraft", root=root, steps=steps, outputs=[xlsx])
    seen = done["outputs"][0]
    cells = (seen.get("sheetCells") or {}).get(sheet) or seen.get("cells") or {}
    total_cells = {f"{_col(c)}{last + 1 + i}": cells.get(f"{_col(c)}{last + 1 + i}", {}) for i, _ in enumerate(totals or ()) for c in numeric}
    checks = {"computed": all(v.get("value") not in (None, "") and v.get("formula") for v in total_cells.values()), "noErrors": not seen.get("errors"),
              "chart": (seen.get("charts") or 0) >= (1 if chart else 0), "sheets": [sheet, *[e["name"] for e in sheets or ()]] == (seen.get("sheetNames") or [])}
    if not all(checks.values()):
        raise CraftError("The workbook is not what was asked: " + json.dumps({"checks": checks, "totals": total_cells, "errors": seen.get("errors")})[:900])
    return {**done, "xlsx": str(xlsx), "totals": {ref: v.get("value") for ref, v in total_cells.items()}, "checks": checks}


# ---------------------------------------------------------------- WordCraft: headings, styles, lists, tables, tracked changes

_WORD_STYLES = {1: "Heading1", 2: "Heading2", 3: "Heading3"}


def _word_blocks(blocks):
    """Blocks -> WordCraft steps. Every block starts on an empty paragraph; after a table the caret goes to the
    empty paragraph Word keeps after it (caret.docEnd)."""
    steps = []
    for index, block in enumerate(blocks):
        if "heading" in block:
            level = int(block.get("level", 1))
            if level not in _WORD_STYLES:
                raise CraftError(f"block {index}: heading level is 1, 2 or 3")
            steps += [{"id": "para.style", "params": {"style": _WORD_STYLES[level]}}, {"id": "text.insert", "params": {"text": str(block["heading"])}},
                      {"id": "text.newParagraph", "params": {}}]
        elif "paragraph" in block:
            steps += [{"id": "para.style", "params": {"style": block.get("style", "Normal")}}, {"id": "text.insert", "params": {"text": str(block["paragraph"])}},
                      {"id": "text.newParagraph", "params": {}}]
        elif "bullets" in block or "numbered" in block:
            kind = "para.bullets" if "bullets" in block else "para.numbering"
            steps += [{"id": "para.style", "params": {"style": "Normal"}}, {"id": kind, "params": {}}]
            for item in block.get("bullets") or block.get("numbered"):
                steps += [{"id": "text.insert", "params": {"text": str(item)}}, {"id": "text.newParagraph", "params": {}}]
            steps.append({"id": kind, "params": {"off": True}})
        elif "table" in block:
            rows = [list(map(str, r)) for r in block["table"]]
            cols = max(len(r) for r in rows)
            steps += [{"id": "para.style", "params": {"style": "Normal"}}, {"id": "insert.table", "params": {"rows": len(rows), "cols": cols}}]
            cells = [c for r in rows for c in (r + [""] * (cols - len(r)))]
            for n, cell in enumerate(cells):  # insert.table leaves the caret in the first cell; text.tab moves to the next
                if cell:
                    steps.append({"id": "text.insert", "params": {"text": cell}})
                if n < len(cells) - 1:
                    steps.append({"id": "text.tab", "params": {}})
            steps.append({"id": "caret.docEnd", "params": {}})
        else:
            raise CraftError(f"block {index}: one of heading, paragraph, bullets, numbered, table")
    return steps + [{"id": "para.style", "params": {"style": "Normal"}}]


@checked("craft.output.observed")
def word_compose(out, *, root=None, blocks=(), author="Neyvia", pdf=True):
    """Write a document with WordCraft: headings (levels 1-3 in the Heading styles), styled paragraphs, bulleted
    and numbered lists and tables, by the given author; also a PDF of the final text. Neyvia reads headings,
    styles, tables and text back from the .docx itself."""
    docx = _new(out, ".docx")
    if not blocks:
        raise CraftError("blocks: [{heading, level} | {paragraph, style?} | {bullets: [...]} | {numbered: [...]} | {table: [[...]]}]")
    pdf_path = _sibling(docx, ".pdf") if pdf else None
    steps = [{"id": "file.setAuthor", "params": {"name": str(author)[:80]}}, *_word_blocks(blocks)]
    done = run_app("wordcraft", root=root, steps=steps, outputs=[docx])
    outputs = list(done["outputs"])
    if pdf_path:
        cli("wordcraft", ["convert", str(docx), str(pdf_path)], root=root, cwd=scratch(root, "wordcraft"))
        outputs.append(observe(pdf_path))
    seen = outputs[0]
    wanted = [str(b["heading"]) for b in blocks if "heading" in b]
    checks = {"headings": [h["text"] for h in seen.get("headings", [])] == wanted, "tables": len(seen.get("tables", [])) == sum("table" in b for b in blocks),
              "pdf": not pdf or (outputs[-1].get("pages") or 0) >= 1}
    if not all(checks.values()):
        raise CraftError("The document is not what was asked: " + json.dumps({"checks": checks, "headings": seen.get("headings")})[:900])
    return {**done, "outputs": outputs, "docx": str(docx), "headings": seen.get("headings"), "checks": checks}


@checked("craft.output.observed")
def word_revise(input, out, *, root=None, author="Neyvia", replace=(), delete=(), append=(), markup_pdf=True):
    """Revise a document with track changes on, as the given author: replace text ({find, with}; every occurrence),
    delete text, and add paragraphs after a line ({after, text}); earlier revisions are kept. Saves a new .docx
    and a PDF with the changes marked up. Neyvia counts the w:ins/w:del revisions and their authors."""
    source = Path(input).resolve()
    if not source.is_file():
        raise CraftError(f"No such document: {source}")
    docx = _new(out, ".docx")
    pdf_path = _sibling(docx, ".pdf") if markup_pdf else None
    if not (replace or delete or append):
        raise CraftError("Give at least one of replace [{find, with}], delete [text], append [{after, text}]")
    steps = [{"id": "file.setAuthor", "params": {"name": str(author)[:80]}}, {"id": "review.trackChanges", "params": {"value": True}}]
    for row in replace:
        steps.append({"id": "edit.replaceAll", "params": {"text": str(row["find"]), "with": str(row["with"])}})
    for text in delete:
        steps += [{"id": "select.text", "params": {"text": str(text)}}, {"id": "text.delete", "params": {}}]
    for row in append:
        steps += [{"id": "select.text", "params": {"text": str(row["after"])}}, {"id": "caret.end", "params": {}}, {"id": "text.newParagraph", "params": {}},
                  {"id": "text.insert", "params": {"text": str(row["text"])}}]
    before = observe(source).get("revisions") or {}
    done = run_app("wordcraft", root=root, input=source, steps=steps, outputs=[docx])
    outputs = list(done["outputs"])
    if pdf_path:
        cli("wordcraft", ["convert", str(docx), str(pdf_path), "--markup"], root=root, cwd=scratch(root, "wordcraft"))
        outputs.append(observe(pdf_path))
    after = outputs[0].get("revisions") or {}
    added = (after.get("insertions", 0) + after.get("deletions", 0)) - (before.get("insertions", 0) + before.get("deletions", 0))
    checks = {"tracked": added >= len(replace) + len(delete) + len(append), "author": str(author)[:80] in after.get("authors", []), "tracking": after.get("tracking") is True}
    if not all(checks.values()):
        raise CraftError("The revision is not tracked as asked: " + json.dumps({"checks": checks, "revisions": after})[:900])
    return {**done, "outputs": outputs, "docx": str(docx), "revisions": after, "added": added, "checks": checks}


# ---------------------------------------------------------------- DeckCraft: titled slides on real layouts, notes

_DECK_LAYOUTS = {"title", "titleAndContent", "content", "section", "sectionHeader", "twoContent", "comparison", "titleOnly", "blank",
                 "contentWithCaption", "pictureWithCaption"}


@checked("craft.output.observed")
def deck_slides(out, *, root=None, slides=(), title="", author="Neyvia", pdf=True):
    """Make a deck with DeckCraft: one slide per item with its title in the layout's real title placeholder
    (layouts: title, titleAndContent, section, twoContent, comparison, titleOnly, blank...), bullet body and
    speaker notes; saves .pptx (and a PDF). Neyvia reads each slide's title, layout and notes back from the file."""
    pptx = _new(out, ".pptx")
    if not slides:
        raise CraftError("slides: [{title, body?: [bullets] or text, layout?, notes?}]")
    steps = []
    for index, slide in enumerate(slides):
        layout = slide.get("layout") or ("title" if index == 0 else "titleAndContent")
        if layout not in _DECK_LAYOUTS:
            raise CraftError(f"slide {index + 1}: layout is one of {', '.join(sorted(_DECK_LAYOUTS))}")
        body = slide.get("body") or ""
        body = "\n".join(map(str, body)) if isinstance(body, list) else str(body)
        steps.append({"id": "slide.new", "params": {"layout": layout, "title": str(slide.get("title") or ""), **({"body": body} if body else {})}})
        if index == 0:
            steps.append({"id": "slide.delete", "params": {"index": 0}})  # a new deck starts with one empty title slide
    for index, slide in enumerate(slides):
        if slide.get("notes"):
            steps.append({"id": "slide.notes", "params": {"index": index, "text": str(slide["notes"])}})
    steps.append({"id": "file.properties", "params": {"title": str(title or slides[0].get("title") or ""), "author": str(author)}})
    outputs = [pptx, *([_sibling(pptx, ".pdf")] if pdf else [])]
    done = run_app("deckcraft", root=root, steps=steps, outputs=outputs)
    seen = done["outputs"][0]
    wanted = [str(s.get("title") or "") or None for s in slides]
    checks = {"slides": seen.get("slides") == len(slides), "titles": [t or None for t in seen.get("titles", [])] == wanted,
              "pdf": not pdf or done["outputs"][1].get("pages") == len(slides)}
    if not all(checks.values()):
        raise CraftError("The deck is not what was asked: " + json.dumps({"checks": checks, "titles": seen.get("titles")})[:900])
    return {**done, "pptx": str(pptx), "titles": seen.get("titles"), "layouts": [s.get("layout") for s in seen.get("slide", [])], "checks": checks}


# ---------------------------------------------------------------- DesignCraft: a page layout with styled type, colour and an image

_PAGES = {"A4": (595.28, 841.89), "Letter": (612, 792), "A5": (419.53, 595.28)}


@checked("craft.output.observed")
def design_layout(out, *, root=None, preset="A4", headline="", body="", band="#1f6f4a", image=None, headline_size=40, body_size=14, title=""):
    """Lay out a page with DesignCraft: a bold headline frame, a body text frame, a colour band and an optional
    placed image fitted proportionally; exports PDF and PNG and keeps the .designcraft document."""
    pdf = _new(out, ".pdf")
    png, native = _sibling(pdf, ".png"), _sibling(pdf, ".designcraft")
    if preset not in _PAGES:
        raise CraftError("preset is A4, A5 or Letter")
    if not headline:
        raise CraftError("A layout needs a headline")
    w, h = _PAGES[preset]
    m = 48
    # The first --cmd opens a document of its own, so the explicit file.new is step 0 and "$N.id" names step N's result.
    steps = [{"id": "file.new", "params": {"preset": preset, "title": str(title or headline)[:120]}},
             {"id": "frame.create", "params": {"rect": [m, m, w - m, m + 82], "content": "text", "text": str(headline)}},
             {"id": "selection.set", "params": {"ids": ["$1.id"]}},
             {"id": "type.char", "params": {"attrs": {"size": float(headline_size), "fontStyle": "Bold"}}}]
    top = m + 102
    if body:
        # Reserve a readable image area on short sheets (especially A5).
        body_height = min(230, h - m - top - (90 if band else 0) - (150 if image else 0) - 20)
        at = len(steps)
        steps += [{"id": "frame.create", "params": {"rect": [m, top, w - m, top + body_height], "content": "text", "text": str(body)}},
                  {"id": "selection.set", "params": {"ids": [f"${at}.id"]}},
                  {"id": "type.char", "params": {"attrs": {"size": float(body_size)}}}]
        top += body_height + 20
    if band:
        at = len(steps)
        steps += [{"id": "frame.create", "params": {"rect": [m, top, w - m, top + 70], "shape": "rectangle", "content": "unassigned"}},
                  {"id": "object.color", "params": {"color": _colour(band), "target": "fill", "ids": [f"${at}.id"]}},
                  {"id": "object.stroke", "params": {"swatch": "[None]", "ids": [f"${at}.id"]}}]
        top += 90
    if image:
        picture = Path(image).resolve()
        if not picture.is_file():
            raise CraftError(f"No such image: {picture}")
        at = len(steps)
        steps += [{"id": "frame.create", "params": {"rect": [m, top, w - m, min(h - m, top + 300)], "content": "graphic"}},
                  {"id": "file.place", "params": {"path": str(picture), "frame": f"${at}.id"}},
                  {"id": "object.fit", "params": {"mode": "fitProportionally", "ids": [f"${at}.id"]}}]
    done = run_app("designcraft", root=root, steps=steps, outputs=[pdf, png, native])
    seen = done["outputs"][0]
    text = " ".join("\n".join(seen.get("pageTexts") or []).split())
    checks = {"pages": seen.get("pages") == 1, "headline": " ".join(str(headline).split()) in text, "png": done["outputs"][1].get("width", 0) > 0}
    if not all(checks.values()):
        raise CraftError("The layout is not what was asked: " + json.dumps({"checks": checks, "text": text[:300]})[:900])
    return {**done, "pdf": str(pdf), "png": str(png), "checks": checks}


# ---------------------------------------------------------------- PdfCraft: combine, rotate, watermark, page numbers, info

@checked("craft.output.observed")
def pdf_pack(inputs, out, *, root=None, rotate=None, watermark="", page_numbers=True, title="", author="Neyvia"):
    """Assemble a PDF pack with PdfCraft: combine the inputs in order, rotate pages ({"2": 90}), stamp a diagonal
    watermark, add "Page n of N" footers and set the title and author; Neyvia reads pages, rotations, page
    text and info back with its own PDF reader."""
    target = _new(out, ".pdf")
    sources = [Path(p).resolve() for p in inputs or []]
    if not sources or any(not p.is_file() for p in sources):
        raise CraftError("inputs: one or more existing PDFs")
    combined = target.with_name(target.stem + ".combined.pdf")
    if combined.exists():
        raise CraftError(f"Already exists (Craft verbs never overwrite): {combined}")
    steps = []
    if len(sources) > 1:  # doc ids count from 1 in the order documents are opened
        steps.append({"id": "doc_combine", "params": {"paths": [str(p) for p in sources], "out": str(combined)}})
    steps.append({"id": "doc_open", "params": {"path": str(combined if len(sources) > 1 else sources[0])}})
    for page, degrees in (rotate or {}).items():
        steps.append({"id": "page_rotate", "params": {"doc": 1, "degrees": int(degrees), "pages": [int(page)]}})
    if watermark:
        steps.append({"id": "doc_watermark", "params": {"doc": 1, "text": str(watermark)[:60], "opacity": 0.2, "rotation": 45, "font_size": 72, "color": "#C00000"}})
    if page_numbers:
        steps.append({"id": "doc_header_footer", "params": {"doc": 1, "footer_center": "Page <<1>> of <<n>>", "font_size": 9}})
    for key, value in (("Title", title), ("Author", author)):
        if value:
            steps.append({"id": "doc_set_info", "params": {"doc": 1, "key": key, "value": str(value)}})
    steps.append({"id": "doc_save", "params": {"doc": 1, "path": str(target)}})
    done = run_app("pdfcraft", root=root, input=sources[0], steps=steps, outputs=[target])
    seen = done["outputs"][0]
    expected = sum(observe(p).get("pages") or 0 for p in sources)
    texts = seen.get("pageTexts") or []
    checks = {"pages": seen.get("pages") == expected,
              "rotations": all(len(seen.get("rotations") or []) >= int(p) and seen["rotations"][int(p) - 1] % 360 == int(d) % 360 for p, d in (rotate or {}).items()),
              "watermark": not watermark or all(str(watermark) in t for t in texts),
              "numbers": not page_numbers or all(f"Page {i + 1} of {expected}" in t for i, t in enumerate(texts)),
              "info": not title or (seen.get("info") or {}).get("Title") == title}
    if not all(checks.values()):
        raise CraftError("The PDF pack is not what was asked: " + json.dumps({"checks": checks, "pdf": {k: seen.get(k) for k in ("pages", "rotations", "info")}})[:900])
    return {**done, "pdf": str(target), "pages": seen.get("pages"), "checks": checks}


# ---------------------------------------------------------------- FilmCraft: cut, trim, dissolve, music bed, a timed title, export

def _film_steps(project, steps, root):
    from .craft_apps import _film
    return _film(project, steps, scratch(root, "filmcraft"), root)


def _still_of(video, seconds):
    """One frame of a video as <stem>.preview.png: what the chat card shows for a film (the pane cannot play MP4)."""
    import subprocess
    from .craft_apps import NO_WINDOW, ffmpeg_tool
    from .kept_files import _free
    target = _free(Path(video).with_name(Path(video).stem + ".preview.png"))
    ffmpeg = ffmpeg_tool()
    subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{max(0.0, float(seconds)):.3f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=960:-2", str(target)],
                   capture_output=True, timeout=120, creationflags=NO_WINDOW, check=True)
    return target


def _waveform(audio):
    """The track's waveform as <stem>.preview.png (ffmpeg showwavespic) for the chat card."""
    import subprocess
    from .craft_apps import NO_WINDOW, ffmpeg_tool
    from .kept_files import _free
    target = _free(Path(audio).with_name(Path(audio).stem + ".preview.png"))
    ffmpeg = ffmpeg_tool()
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(audio), "-filter_complex", "showwavespic=s=960x200:colors=#3fbf7f:split_channels=0",
                    "-frames:v", "1", str(target)], capture_output=True, timeout=120, creationflags=NO_WINDOW, check=True)
    return target


def _held_shots(clips, folder, width, height, fps, root):
    """Clips may also be held stills: {image, seconds} or a DeckCraft slide {deck, slide (1-based), seconds}. Each
    becomes a short H.264 shot of the film's size (letterboxed, ffmpeg) so FilmCraft cuts it like footage and the
    LAYA judge can match its frames; the cut list marks it still, so its hold is not a frozen-frame fault."""
    import subprocess
    from .craft_apps import NO_WINDOW, cli, ffmpeg_tool
    out = []
    for index, clip in enumerate(clips):
        clip = dict(clip)
        image = clip.get("image")
        if not image and not clip.get("deck") and Path(str(clip.get("path") or "")).suffix.casefold() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            image, clip["seconds"] = clip.pop("path"), clip.get("seconds") or max(0.5, float(clip.get("out") or 2.0) - float(clip.get("in") or 0.0))  # an image given as a clip path is a held still too
        if clip.get("deck"):
            folder.mkdir(parents=True, exist_ok=True)
            image = folder / f"{Path(clip['deck']).stem}-slide-{int(clip.get('slide', 1)):02d}.png"
            image.unlink(missing_ok=True)
            cli("deckcraft", ["render", str(Path(clip["deck"]).resolve()), "--slide", str(int(clip.get("slide", 1)) - 1), str(image)], root=root, cwd=folder)
        if not image:
            out.append(clip)
            continue
        if not Path(image).is_file():
            raise CraftError(f"Shot {index + 1}: no such image {image}")
        folder.mkdir(parents=True, exist_ok=True)
        seconds = float(clip.get("seconds") or 2.0)
        shot = folder / f"{index + 1:02d}-{Path(image).stem}.mp4"
        ffmpeg = ffmpeg_tool()
        fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps},format=yuv420p"
        done = subprocess.run([ffmpeg, "-v", "error", "-y", "-loop", "1", "-t", f"{seconds + 0.5:.3f}", "-i", str(image), "-vf", fit, "-c:v", "libx264",
                               "-preset", "veryfast", "-crf", "16", str(shot)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=300, creationflags=NO_WINDOW)
        if done.returncode or not shot.is_file():
            raise CraftError(f"Shot {index + 1}: could not make a held shot from {image}: {done.stderr[-300:]}")
        out.append({"path": str(shot), "in": 0.0, "out": seconds, "still": True})
    return out


def _title_size(text, width, largest=96):
    """FilmCraft draws a title at a fixed pixel size, so a long title on a narrow frame ran off both edges (19 Oct: a
    32-character title at 96 px filled a 1536 px frame edge to edge). The size is the largest up to 96 px whose line
    fits 86% of the frame width, measured with Arial Bold (FilmCraft's bold sans measured within 0.3% of it)."""
    try:
        from PIL import ImageFont
        measured = ImageFont.truetype("arialbd.ttf", largest).getlength(text)
    except OSError:
        measured = 0.6 * largest * len(text)
    return max(24, min(largest, int(largest * 0.86 * width / max(measured, 1.0))))


@checked("craft.output.observed")
def film_cut(out, *, root=None, clips=(), title="", title_at=0.0, title_seconds=2.0, transition_frames=0, music=None, width=1280, height=720, fps=25):
    """Edit a film with FilmCraft: clips trimmed to their source in/out (or held stills: an image or a DeckCraft
    slide for N seconds) and cut together on V1 (each scaled to the frame), optional cross dissolves of N frames between clips, a music bed on A2 under the whole cut,
    a centred title on V2 for a chosen window; exports MP4 and writes the cut list (<out>.cut.json) the
    LAYA judge reads to find the title and the cuts in the exported frames."""
    from .craft_apps import TICKS, cli, film_assemble, film_export, film_sequence, json_lines
    mp4 = _new(out, ".mp4")
    project, cutlist = _sibling(mp4, ".fcproj"), _sibling(mp4, ".cut.json")
    if not clips:
        raise CraftError("clips: [{path, in, out}] in order")
    clips = _held_shots(clips, mp4.parent / (mp4.stem + " stills"), int(width), int(height), fps, root)
    made = film_assemble([{k: v for k, v in c.items() if k != "still"} for c in clips], project, root=root, width=int(width), height=int(height), fps=fps)
    seq = film_sequence(str(project), root)
    items = seq["video"][0]["items"]
    steps = [{"id": "clip.fitToFrame", "params": {"clips": [i["clip"] for i in items]}}]  # a sequence crops larger clips unless they are fitted
    if transition_frames and len(items) > 1:
        steps += [{"id": "sequence.applyVideoTransition", "params": {"clip": i["clip"], "effect": "cross_dissolve", "frames": int(transition_frames), "edge": "in"}}
                  for i in items[1:]]
    _film_steps(str(project), steps, root)
    total = seq.get("duration", 0)
    if music:
        bed = Path(music).resolve()
        if not bed.is_file():
            raise CraftError(f"No such music file: {bed}")
        work = scratch(root, "filmcraft")
        imported = json_lines(cli("filmcraft", ["--project", str(project), "--data-dir", str(work / "data"), "--save", "--compact", "import", str(bed)],
                                  root=root, cwd=work)["stdout"])[-1]
        if imported.get("errors") or not imported.get("items"):
            raise CraftError("FilmCraft could not import the music: " + json.dumps(imported)[:400])
        _film_steps(str(project), [{"id": "timeline.place", "params": {"item": imported["items"][0], "track": "A2", "seconds": 0, "duration": total, "video": False}}], root)
    if title:
        rows = _film_steps(str(project), [{"id": "graphics.newText", "params": {"text": str(title)[:120], "size": _title_size(str(title)[:120], int(width)), "seconds": float(title_seconds),
                                                                                "time": round(float(title_at) * TICKS), "track": 1}}], root)
        clip = rows[-1]["result"]["clip"]
        _film_steps(str(project), [{"id": "graphics.set", "params": {"clip": clip, "layer": 0, "props": {"align": "center", "position": [int(width) / 2, int(height) * 0.55], "font_style": "Bold", "background": True,
                                                                                                          "shadow": True}}}], root)
    seq = film_sequence(str(project), root)
    exported = film_export(str(project), str(mp4), root=root)
    rate = (seq.get("settings") or {}).get("frame_rate") or {"num": fps, "den": 1}
    sources = {Path(c["path"]).name: str(Path(c["path"]).resolve()) for c in clips}
    stills = {Path(c["path"]).name for c in clips if c.get("still")}
    plan = {"schema": "neyvia.craft-cut.v1", "fps": rate["num"] / rate["den"], "width": int(width), "height": int(height), "video": str(mp4), "project": str(project),
            "shots": [{"source": sources.get(i["name"]), "name": i["name"], "startS": i["start"] / TICKS, "endS": i["end"] / TICKS, "inS": i["sourceIn"] / TICKS,
                       "still": i["name"] in stills} for i in seq["video"][0]["items"]],
            "transitions": [{"atS": round((t["start"] + t["duration"] / 2) / TICKS, 4), "frames": round(t["duration"] / TICKS * rate["num"] / rate["den"]), "effect": t.get("effect")}
                            for t in seq["video"][0].get("transitions", [])],  # centred on the cut: start + duration / 2
            "title": {"text": title, "startS": float(title_at), "endS": float(title_at) + float(title_seconds)} if title else None,
            "music": str(music) if music else None}
    cutlist.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    seen = exported["outputs"][0]
    checks = {**exported["checks"], "music": not music or bool(seen.get("hasAudio")), "shots": len(plan["shots"]) == len(clips)}
    if not all(checks.values()):
        raise CraftError("The film is not what was asked: " + json.dumps({"checks": checks})[:600])
    still = _still_of(mp4, (float(title_at) + float(title_seconds) / 2) if title else min(1.0, (seq.get("duration", 0) / TICKS) / 2))
    return {"ok": True, "app": "filmcraft", "path": str(mp4), "preview": str(still), "project": str(project), "cut": str(cutlist),
            "outputs": [seen, observe(project), observe(cutlist), observe(still)],
            "shots": plan["shots"], "checks": checks, "encodeSeconds": exported.get("encodeSeconds"), "assembled": made["expectedS"]}


# ---------------------------------------------------------------- SoundCraft: trim, mix a bed under a voice, fades, loudness

def _stem(path):
    return Path(path).stem


def _script_text(script):
    """Narration text: the words themselves, or a .docx / .txt / .md script (a WordCraft script is read for its body text)."""
    path = Path(str(script)) if len(str(script)) < 400 else None
    if path and path.suffix.lower() in {".docx", ".txt", ".md"} and path.is_file():
        if path.suffix.lower() == ".docx":
            from xml.etree import ElementTree as ET
            from .craft_apps import _Unpacked, _main_part
            w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            with _Unpacked(path) as archive:
                body = ET.fromstring(archive.read(_main_part(archive) or "word/document.xml"))
            lines = []
            for para in body.iter(w + "p"):  # deleted runs (w:del) hold w:delText, so tracked deletions are not read aloud
                text = "".join(node.text or "" for node in para.iter(w + "t")).strip()
                style = para.find(f"{w}pPr/{w}pStyle")
                if text and not (style is not None and (style.get(w + "val") or "").lower().startswith("heading")):
                    lines.append(text if text.endswith((".", "!", "?", ":")) else text + ".")
            return " ".join(lines)
        return path.read_text(encoding="utf-8")
    return str(script)


def speak(text, out, *, voice=None, rate=0):
    """Narrate text with the speech voices Windows ships (System.Speech, offline, no window) into a WAV."""
    import os
    import subprocess
    import tempfile
    from .craft_apps import NO_WINDOW
    wav = Path(out).resolve()
    if not str(text).strip():
        raise CraftError("Nothing to narrate")
    if os.name != "nt":
        raise CraftError("Reading a script aloud uses the voices of Windows, which this computer does not have. "
                         "Record the narration, then give that sound file as voice.")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as handle:
        handle.write(str(text))
    script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "if ($env:NX_SPEAK_VOICE) { $s.SelectVoice($env:NX_SPEAK_VOICE) }; $s.Rate = [int]$env:NX_SPEAK_RATE; "
              "$s.SetOutputToWaveFile($env:NX_SPEAK_OUT); $s.Speak([IO.File]::ReadAllText($env:NX_SPEAK_TEXT)); $s.Dispose()")
    env = {**os.environ, "NX_SPEAK_TEXT": handle.name, "NX_SPEAK_OUT": str(wav), "NX_SPEAK_VOICE": voice or "", "NX_SPEAK_RATE": str(int(rate))}
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, encoding="utf-8", errors="console", timeout=300,
                              env=env, **hidden_windows_subprocess_kwargs())
    finally:
        Path(handle.name).unlink(missing_ok=True)
    if done.returncode or not wav.is_file():
        raise CraftError("Windows speech did not narrate: " + (done.stderr or done.stdout)[-400:])
    return wav


@checked("craft.output.observed")
def sound_master(out, *, root=None, voice=None, bed=None, bed_db=-12.0, start=0.0, length=None, fade_in=0.5, fade_out=1.0, lufs=-16.0,
                 script=None, narrator=None, ceiling=-1.0):
    """Master a track with SoundCraft: import a voice (or any lead; with no voice, the script narrated by Windows
    speech) and an optional music bed at bed_db, trim
    to [start, start+length], fade in and out, and bring the bounce to an integrated loudness target in two
    passes (SoundCraft's normalise is peak only): the first bounce's EBU R128 reading sets a clip gain in front of
    SoundCraft's Maximizer on the lead, which holds the true peak under the ceiling (dBTP); Neyvia re-measures with
    ffmpeg ebur128 and corrects until both hold."""
    from .craft_apps import loudness, probe_media
    wav = _new(out, ".wav")
    if not voice and script:  # no recorded voice: narrate the script (WordCraft's .docx or plain text) with Windows speech
        voice = speak(_script_text(script), _sibling(wav, ".voice.wav"), voice=narrator)
    lead = Path(voice or "").resolve()
    if not lead.is_file():
        raise CraftError("voice: the lead audio file")
    sources = [lead] + ([Path(bed).resolve()] if bed else [])
    if any(not p.is_file() for p in sources):
        raise CraftError("bed: no such file")
    if len({_stem(p) for p in sources}) != len(sources):
        raise CraftError("voice and bed need different file names (SoundCraft names tracks after them)")
    tracks = [_stem(p) for p in sources]
    available = min(probe_media(p).get("durationS") or 0 for p in sources) - float(start)
    span = min(float(length), available) if length else available
    if span <= 0.5:
        raise CraftError(f"Nothing to master: {available:.2f} s after start")
    base = [{"id": "file.import_audio", "params": {"path": str(p)}} for p in sources]
    base.append({"id": "mix.insert", "params": {"track": tracks[0], "plugin": "maximizer", "params": {"threshold": -6.0, "ceiling": float(ceiling) - 0.5}}})
    if bed:
        base.append({"id": "mix.volume", "params": {"tracks": [tracks[1]], "db": float(bed_db)}})
    if float(start) > 0 or length:
        clips = [3 + 3 * i for i in range(len(sources))]  # a fresh session numbers each import source, track, clip
        base += [{"id": "edit.select", "params": {"tracks": tracks, "start": {"seconds": float(start)}, "end": {"seconds": float(start) + span}}},
                 {"id": "edit.trim_to_selection", "params": {}}]
        if float(start) > 0:
            base.append({"id": "edit.move_clips", "params": {"clips": clips, "to": 0}})
    if fade_in:
        base.append({"id": "edit.fades_create", "params": {"tracks": tracks, "start": {"seconds": 0}, "end": {"seconds": float(fade_in)}, "shape": "linear"}})
    if fade_out:
        base.append({"id": "edit.fades_create", "params": {"tracks": tracks, "start": {"seconds": span - float(fade_out)}, "end": {"seconds": span + 0.05}, "shape": "linear"}})  # past the end: span in seconds can round a sample short of the clip end, and the selection must cover it
    base.append({"id": "edit.select_none", "params": {}})  # a bounce with a selection bounces only the selection
    first = scratch(root, "soundcraft") / "pass1.wav"
    run_app("soundcraft", root=root, steps=base, outputs=[first])
    measured = loudness(first).get("integratedLufs")
    if measured is None:
        raise CraftError("The first bounce is silent; nothing to bring to a loudness target")
    gain = round(float(lufs) - measured, 2)

    def gained(db):  # clip gain in front of the lead's Maximizer, so the limiter holds the peaks while the gain sets the loudness
        return base[:-1] + [{"id": "edit.select_all", "params": {}}, {"id": "clip.gain", "params": {"delta_db": db}}, {"id": "edit.select_none", "params": {}}]

    for attempt in range(3):  # the limiter eats a little loudness: re-measure and correct, at most three bounces
        trial = scratch(root, "soundcraft") / f"pass{attempt + 2}.wav"
        run_app("soundcraft", root=root, steps=gained(gain), outputs=[trial])
        heard = loudness(trial)
        off, over = float(lufs) - (heard.get("integratedLufs") or -99), (heard.get("truePeakDbtp") or 0) - float(ceiling)
        if abs(off) <= 0.3 and over <= 0:
            break
        gain = round(gain + (off if over <= 0 else min(off, -over - 0.2)), 2)
    done = run_app("soundcraft", root=root, steps=gained(gain), outputs=[wav])
    seen = done["outputs"][0]
    checks = {"loudness": seen.get("integratedLufs") is not None and abs(seen["integratedLufs"] - float(lufs)) <= 0.5,
              "length": abs((seen.get("durationS") or 0) - span) <= 0.05, "peak": (seen.get("truePeakDbtp") or 0) <= float(ceiling) + 0.05}
    if not all(checks.values()):
        raise CraftError("The master is not what was asked: " + json.dumps({"checks": checks, "observed": {k: seen.get(k) for k in ("integratedLufs", "truePeakDbtp", "durationS")},
                                                                         "gain": gain})[:900])
    wave = _waveform(wav)
    done = {**done, "outputs": [*done["outputs"], observe(wave)]}
    return {**done, "wav": str(wav), "path": str(wav), "preview": str(wave), "lufs": seen.get("integratedLufs"), "truePeakDbtp": seen.get("truePeakDbtp"), "gainDb": gain, "firstPassLufs": measured, "checks": checks}


# ---------------------------------------------------------------- EffectCraft: an animated title card

@checked("craft.output.observed")
def effect_title(out, *, root=None, text="", seconds=3.0, width=1280, height=720, fps=25, background="#101418", color="#ffffff", size=96, rise=40, fade=1.0):
    """Animate a title card with EffectCraft: the text fades in (opacity keys) while rising into place
    (position keys) with easy ease, holds, and renders to MP4; Neyvia reads the frames back to confirm it moves
    then settles."""
    from .craft_apps import frames as grab
    mp4 = _new(out, ".mp4")
    project = _sibling(mp4, ".ecproj")
    if not text:
        raise CraftError("text: the title")
    x, y = int(width) / 2, int(height) * 0.55
    steps = [{"id": "comp.new", "params": {"name": "Title", "width": int(width), "height": int(height), "frameRate": fps, "duration": float(seconds), "background": _colour(background)}},
             {"id": "layer.newText", "params": {"text": str(text)[:120], "name": "Title", "size": int(size), "fill": _colour(color), "position": [x, y]}},
             {"id": "prop.addKey", "params": {"layer": 1, "path": "transform/opacity", "time": 0, "value": 0}},
             {"id": "prop.addKey", "params": {"layer": 1, "path": "transform/opacity", "time": float(fade), "value": 100}},
             {"id": "prop.addKey", "params": {"layer": 1, "path": "transform/position", "time": 0, "value": [x, y + float(rise)]}},
             {"id": "prop.addKey", "params": {"layer": 1, "path": "transform/position", "time": float(fade), "value": [x, y]}},
             {"id": "keys.selectAll", "params": {}}, {"id": "keys.easyEase", "params": {}}]
    done = run_app("effectcraft", root=root, steps=steps, outputs=[project, mp4])
    video = done["outputs"][1]
    stills, sheet = grab(mp4, [0.0, float(fade) / 2, float(fade) + 0.2, float(seconds) - 0.2], scratch(root, "effectcraft") / "frames")
    from .laya_craft import _image_facts
    luma = [_image_facts(s["path"])["lumaMean"] for s in stills]
    stream = next((s for s in video.get("streams", []) if s["type"] == "video"), {})
    checks = {"duration": abs(video.get("durationS", 0) - float(seconds)) < 0.1, "fadesIn": luma[0] < luma[1] < luma[2], "settles": abs(luma[2] - luma[3]) < 0.5,
              "size": [stream.get("width"), stream.get("height")] == [int(width), int(height)]}
    if not all(checks.values()):
        raise CraftError("The title card does not animate as asked: " + json.dumps({"checks": checks, "luma": luma})[:600])
    return {**done, "outputs": [video, done["outputs"][0], sheet], "mp4": str(mp4), "path": str(mp4), "luma": luma, "sheet": sheet["path"], "checks": checks}


# ---------------------------------------------------------------- LightCraft: a develop look

_LOOKS = {"warm": {"light.exposure": 0.3, "wb.temp": 8000, "wb.tint": 10, "color.vibrance": 20},
          "bright": {"light.exposure": 0.6, "light.shadows": 30, "light.highlights": -20},
          "cool": {"wb.temp": 5200, "wb.tint": -5, "color.vibrance": 10},
          "punchy": {"light.contrast": 35, "color.vibrance": 30, "effects.clarity": 15},
          "mono": {"color.saturation": -100, "light.contrast": 25}}


@checked("craft.output.observed")
def light_develop(input, out, *, root=None, look="warm", controls=None, long_edge=None, crop=None, to_studio=False):
    """Develop a photo with LightCraft: a named look (warm, bright, cool, punchy, mono) plus any develop controls
    ({"light.exposure": 0.5, "wb.temp": 7500, ...}; lightcraft-cli controls lists 122), an optional crop
    rectangle (fractions x0,y0,x1,y1) and long edge; Neyvia compares mean luma and red-blue warmth with the source.
    With no input it develops Image Studio's current image and hands the result back (to_studio does that for any)."""
    from .laya_craft import _image_facts
    origin = "argument"
    if not input:  # no photo named: the image open in Image Studio, and the develop goes back to it
        from .craft_apps import image_studio_current
        asset = image_studio_current(root)
        input, origin = asset["path"], "image-studio:" + str(asset.get("id") or asset.get("sha256", ""))[:40]
    source = Path(input).resolve()
    if not source.is_file():
        raise CraftError(f"No such photo: {source}")
    target = _new(out, ".jpg", ".jpeg", ".png", ".tif", ".tiff")
    if look and look not in _LOOKS:
        raise CraftError("look is one of " + ", ".join(_LOOKS))
    values = {**(_LOOKS.get(look) or {}), **(controls or {})}
    args = ["render", str(source), "-o", str(target)]
    if crop:
        settings = scratch(root, "lightcraft") / "settings.json"
        settings.write_text(json.dumps({"crop": {"geometry": {"rect": {k: float(crop[k]) for k in ("x0", "y0", "x1", "y1")}, "angle": 0}}}), encoding="utf-8")
        args += ["--settings", str(settings)]
    for key, value in values.items():
        args += ["--set", f"{key}={value}"]
    if long_edge:
        args += ["--opt", f"longEdge={int(long_edge)}"]
    cli("lightcraft", args, root=root, cwd=scratch(root, "lightcraft"), timeout=600)
    seen = observe(target)
    if not seen.get("exists"):
        raise CraftError("LightCraft reported success but wrote no file")
    before, after = _image_facts(source), _image_facts(target)
    checks = {"written": seen.get("width", 0) > 0,
              "brighter": after["lumaMean"] > before["lumaMean"] if values.get("light.exposure", 0) > 0 else True,
              "warmer": after["warmth"] > before["warmth"] if values.get("wb.temp", 6500) > 6500 else True,
              "cooler": after["warmth"] < before["warmth"] if values.get("wb.temp", 6500) < 6500 else True}
    if not all(checks.values()):
        raise CraftError("The develop does not look as asked: " + json.dumps({"checks": checks, "before": before, "after": after})[:700])
    from .craft_apps import back_to_studio
    studio = back_to_studio(root, target, "lightcraft.develop", source) if root and (to_studio or origin.startswith("image-studio:")) else None
    return {"ok": True, "app": "lightcraft", "outputs": [seen], "path": str(target), "look": look, "controls": values, "origin": origin, "studio": studio,
            "lumaBefore": before["lumaMean"], "lumaAfter": after["lumaMean"], "warmthBefore": before["warmth"], "warmthAfter": after["warmth"], "checks": checks}
