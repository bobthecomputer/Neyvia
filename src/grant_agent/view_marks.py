"""Paul's marks on a page he is looking at (plan 41 L4): a project preview at desktop or phone width, the same preview
as a picture on his phone, or a real Search page handed to him.

A mark is a tap (point) or a box he drew (area), with his note. Each one is resolved against a real render of the page:
the element he meant (tag, words, selector), where it sits, a picture cropped around it with his mark drawn on, and,
for a project, where it comes from in the source. The chat gets all of it in plain words; `marks.read` gives an agent
the same batch as data, pictures included. Nothing here guesses silently: a mark whose element cannot be found again
says so, and its picture shows the spot he marked.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import time
from pathlib import Path

MAX_MARKS = 12
NOTE_MAX = 2000
DEVICES = {"desktop", "phone", ""}
TEXT = {"type": "string"}

# Plain names for what an element is, so a note reads "the button "Add"" and not "<button>".
KIND_WORDS = {"button": "the button", "a": "the link", "img": "the image", "svg": "the drawing", "canvas": "the canvas",
              "input": "the field", "textarea": "the text box", "select": "the menu", "label": "the label",
              "h1": "the main heading", "h2": "the heading", "h3": "the heading", "h4": "the heading", "p": "the paragraph",
              "li": "the list item", "ul": "the list", "ol": "the list", "nav": "the navigation", "header": "the header",
              "footer": "the footer", "section": "the section", "article": "the article", "form": "the form",
              "table": "the table", "tr": "the table row", "td": "the table cell", "th": "the table heading",
              "video": "the video", "iframe": "the embedded page", "main": "the main area", "aside": "the side area",
              "span": "the text", "strong": "the bold text", "em": "the text", "b": "the bold text", "small": "the small text",
              "div": "the block"}
ROLE_WORDS = {"button": "the button", "link": "the link", "heading": "the heading", "img": "the image", "tab": "the tab",
              "checkbox": "the checkbox", "switch": "the switch", "textbox": "the text box", "dialog": "the dialog",
              "navigation": "the navigation", "listitem": "the list item", "menuitem": "the menu item"}


def _number(value, low=-1e6, high=1e6) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("A mark has a position outside the page")
    return float(value)


def _box(raw, *, minimum=0.0) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("A box needs x, y, w and h")
    box = {key: round(_number(raw.get(key), -1e5, 1e6), 1) for key in ("x", "y", "w", "h")}
    if box["w"] < minimum or box["h"] < minimum:
        raise ValueError("A drawn box is too small to mean an area; a tap marks one element")
    return box


def _point(raw) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("A mark needs a point")
    return {"x": round(_number(raw.get("x"), -1e5, 1e6), 1), "y": round(_number(raw.get("y"), -1e5, 1e6), 1)}


def _words(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _page_words(value, limit: int) -> str:
    """Words the page wrote, for the person's message: one short line without quotation marks, so a page cannot end the
    quote it stands in and go on as if the person were speaking."""
    return _words(re.sub("[\"\uff02\u201c\u201d\u201e\u201f\u00ab\u00bb\u2039\u203a\u300c-\u300f]", "", str(value or "")), limit)


def clean_element(raw) -> dict | None:
    """What a page said about an element, kept to plain bounded fields (never a value typed into a field)."""
    if not isinstance(raw, dict) or not raw.get("tag"):
        return None
    tag = re.sub(r"[^a-z0-9-]", "", str(raw.get("tag")).lower())[:24]
    element = {"tag": tag or "element", "text": _words(raw.get("text"), 160), "id": _words(raw.get("id"), 80),
               "testId": _words(raw.get("testId"), 80), "role": _words(raw.get("role"), 40),
               "ariaLabel": _words(raw.get("ariaLabel"), 120), "selector": str(raw.get("selector") or "")[:300],
               "classes": [_words(name, 40) for name in (raw.get("classes") or [])[:6] if isinstance(name, str)],
               "href": _words(raw.get("href"), 300), "alt": _words(raw.get("alt"), 160)}
    for key in ("src", "srcFrom", "srcTag", "frame", "kind", "page"):
        if raw.get(key):
            element[key] = str(raw[key])[:300]
    if isinstance(raw.get("srcIndex"), int):
        element["srcIndex"] = raw["srcIndex"]
    if isinstance(raw.get("rect"), dict):
        try:
            element["rect"] = _box(raw["rect"])
        except ValueError:
            pass
    return element


def clean_mark(raw, n: int, *, device: str = "") -> dict:
    """One mark from a page or a picture, checked: kind, where (viewport point or box, the page's scroll), the note."""
    if not isinstance(raw, dict):
        raise ValueError("Each mark is an object")
    kind = raw.get("kind")
    if kind not in {"point", "area"}:
        raise ValueError("A mark is a tap (point) or a drawn box (area)")
    device = str(raw.get("device") or device or "")
    if device not in DEVICES:
        raise ValueError("A mark is from the desktop or the phone width")
    viewport = raw.get("viewport") or {}
    mark = {"n": n, "kind": kind, "device": device, "note": str(raw.get("note") or "").strip()[:NOTE_MAX],
            "point": _point(raw.get("point") if kind == "point" else _centre(_box(raw.get("area"), minimum=4))),
            "scroll": {"x": round(_number((raw.get("scroll") or {}).get("x", 0), 0, 1e6), 1),
                       "y": round(_number((raw.get("scroll") or {}).get("y", 0), 0, 1e6), 1)},
            "viewport": {"w": int(_number(viewport.get("w"), 200, 8000)), "h": int(_number(viewport.get("h"), 200, 20000))},
            "from": "picture" if raw.get("from") == "picture" else "page",
            "element": clean_element(raw.get("element")),
            "covered": [_words(row, 80) for row in (raw.get("covered") or [])[:8] if isinstance(row, str) and row.strip()]}
    if kind == "area":
        mark["area"] = _box(raw.get("area"), minimum=4)
    for key in ("url", "title"):
        if raw.get(key):
            mark[key] = _words(raw[key], 300)
    return mark


def clean_marks(raw, *, device: str = "") -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one mark: tap an element or draw a box around an area")
    if len(raw) > MAX_MARKS:
        raise ValueError(f"Send at most {MAX_MARKS} marks at once")
    return [clean_mark(row, index + 1, device=device) for index, row in enumerate(raw)]


def _centre(box: dict) -> dict:
    return {"x": box["x"] + box["w"] / 2, "y": box["y"] + box["h"] / 2}


def page_point(mark: dict) -> dict:
    """The mark's point in page coordinates (viewport point plus the scroll it was made at)."""
    return {"x": mark["point"]["x"] + mark["scroll"]["x"], "y": mark["point"]["y"] + mark["scroll"]["y"]}


def page_area(mark: dict) -> dict | None:
    area = mark.get("area")
    return {**area, "x": area["x"] + mark["scroll"]["x"], "y": area["y"] + mark["scroll"]["y"]} if area else None


def follow(mark: dict, before: dict | None, after: dict | None) -> dict:
    """Where the mark is now, in the render's viewport: kept at the same place relative to its element when the
    element was found again (it may have moved), else at the same page spot."""
    if before and after and before.get("w") and before.get("h"):
        def move(x, y):
            return (after["x"] + (x - before["x"]) / before["w"] * after["w"], after["y"] + (y - before["y"]) / before["h"] * after["h"])
        x, y = move(mark["point"]["x"], mark["point"]["y"])
        moved = {"point": {"x": round(x, 1), "y": round(y, 1)}}
        if mark.get("area"):
            ax, ay = move(mark["area"]["x"], mark["area"]["y"])
            moved["area"] = {"x": round(ax, 1), "y": round(ay, 1), "w": round(mark["area"]["w"] / before["w"] * after["w"], 1),
                             "h": round(mark["area"]["h"] / before["h"] * after["h"], 1)}
        return moved
    return {}


def label(element: dict | None) -> str:
    """The element in plain words: the button "Add", the heading "Trail Notes", the image "Ridge at dawn"."""
    if not element:
        return "no single element (the spot itself)"
    tag = element.get("tag", "")
    kind = ROLE_WORDS.get(element.get("role", "")) or KIND_WORDS.get(tag) or f"the <{tag}> element"
    name = _page_words(element.get("ariaLabel") or element.get("alt") or element.get("text"), 200)
    return f'{kind} "{name[:80]}{"…" if len(name) > 80 else ""}"' if name else kind


def identity(element: dict | None) -> str:
    if not element:
        return ""
    bits = [f"<{element.get('tag')}" + (f' id="{_page_words(element["id"], 80)}"' if element.get("id") else "")
            + (f' data-testid="{_page_words(element["testId"], 80)}"' if element.get("testId") else "") + ">"]
    if element.get("selector"):
        bits.append(f"selector {_words(element['selector'], 300)}")
    return ", ".join(bits)


def where_on(element: dict | None, mark: dict) -> str:
    """Which part of the element he touched, or what his box covered."""
    if mark["kind"] == "area":
        area = mark["area"]
        return f"they drew a box of {round(area['w'])}×{round(area['h'])} px around it"
    rect = (element or {}).get("rect")
    if not rect or not rect.get("w") or not rect.get("h"):
        return "they tapped there"
    fx = (mark["point"]["x"] - rect["x"]) / rect["w"]
    fy = (mark["point"]["y"] - rect["y"]) / rect["h"]
    across = "left" if fx < 0.34 else "right" if fx > 0.66 else ""
    down = "top" if fy < 0.34 else "bottom" if fy > 0.66 else ""
    part = "-".join(word for word in (down, across) if word)
    return f"they tapped its {part} part" if part else "they tapped its centre"


def crop(image_path: str | Path, mark: dict, element_rect: dict | None, out: str | Path, *, viewport_w: float) -> dict:
    """A picture of what he marked: the element outlined, his tap or box drawn and numbered, cropped around both.
    Coordinates are the render's viewport (CSS px); the screenshot may be at a device scale."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.open(image_path).convert("RGB")
    scale = image.width / float(viewport_w or image.width)
    draw = ImageDraw.Draw(image)
    region = []
    if element_rect:
        x, y, w, h = (element_rect[key] * scale for key in ("x", "y", "w", "h"))
        draw.rectangle([x, y, x + w, y + h], outline=(47, 158, 107), width=max(2, round(2 * scale)))
        region.append((x, y, x + w, y + h))
    accent = (232, 120, 30)
    radius = 11 * scale
    if mark.get("area"):
        area = mark["area"]
        x, y, w, h = (area[key] * scale for key in ("x", "y", "w", "h"))
        draw.rectangle([x, y, x + w, y + h], outline=accent, width=max(3, round(3 * scale)))
        pin = (x, y)
        region.append((x, y, x + w, y + h))
    else:
        tap = (mark["point"]["x"] * scale, mark["point"]["y"] * scale)
        region.append((tap[0] - radius, tap[1] - radius, tap[0] + radius, tap[1] + radius))
        pin = tap
        if element_rect:
            # The number sits on the outline's top-left corner and a small dot marks where he tapped, so the pin
            # never covers the words he pointed at ("Talk" is smaller than the pin).
            dot = 4 * scale
            draw.ellipse([tap[0] - dot, tap[1] - dot, tap[0] + dot, tap[1] + dot], outline=accent, width=max(2, round(1.5 * scale)))
            pin = (max(radius, element_rect["x"] * scale - radius * 0.7), max(radius, element_rect["y"] * scale - radius * 0.7))
            region.append((pin[0] - radius, pin[1] - radius, pin[0] + radius, pin[1] + radius))
    draw.ellipse([pin[0] - radius, pin[1] - radius, pin[0] + radius, pin[1] + radius], fill=accent, outline=(255, 255, 255), width=max(2, round(2 * scale)))
    try:
        font = ImageFont.truetype("arialbd.ttf", max(10, round(13 * scale)))
    except OSError:
        font = ImageFont.load_default()
    text = str(mark["n"])
    box = draw.textbbox((0, 0), text, font=font)
    draw.text((pin[0] - (box[2] - box[0]) / 2 - box[0], pin[1] - (box[3] - box[1]) / 2 - box[1]), text, fill=(255, 255, 255), font=font)
    left, top = min(row[0] for row in region), min(row[1] for row in region)
    right, bottom = max(row[2] for row in region), max(row[3] for row in region)
    margin = 48 * scale
    left, top, right, bottom = left - margin, top - margin, right + margin, bottom + margin
    min_w, min_h = 280 * scale, 160 * scale
    if right - left < min_w:
        grow = (min_w - (right - left)) / 2
        left, right = left - grow, right + grow
    if bottom - top < min_h:
        grow = (min_h - (bottom - top)) / 2
        top, bottom = top - grow, bottom + grow
    # A full-width element (a heading, a header bar) would shrink to a thin strip: keep the part around his mark.
    max_w = 760 * scale
    if right - left > max_w:
        centre = pin[0] + mark["area"]["w"] * scale / 2 if mark.get("area") else mark["point"]["x"] * scale
        left, right = centre - max_w / 2, centre + max_w / 2
    # Slide the window inside the picture rather than cutting it at an edge (a heading at the very top of the page).
    if left < 0:
        left, right = 0, right - left
    if top < 0:
        top, bottom = 0, bottom - top
    if right > image.width:
        left, right = left - (right - image.width), image.width
    if bottom > image.height:
        top, bottom = top - (bottom - image.height), image.height
    left, top = max(0, round(left)), max(0, round(top))
    right, bottom = min(image.width, round(right)), min(image.height, round(bottom))
    picture = image.crop((left, top, right, bottom))
    if picture.width > 1000:
        picture = picture.resize((1000, round(picture.height * 1000 / picture.width)))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    picture.save(out)
    return {"path": str(out), "width": picture.width, "height": picture.height,
            "box": {"x": round(left / scale), "y": round(top / scale), "w": round((right - left) / scale), "h": round((bottom - top) / scale)}}


def _source_line(located: dict | None) -> str:
    if not located:
        return ""
    if located.get("basis") == "compiler-jsx-source":
        where = f"{located['file']}:{located['line']}"
        return f"{where} (exact, from the compiler)" if located.get("exact") else f"{where} (the closest tagged element that contains it)"
    if located.get("basis") == "text-match":
        return "likely " + ", ".join(f"{row['file']}:{row['line']}" for row in located["candidates"][:3]) + " (its words found there; not exact)"
    return f"unknown ({located.get('reason') or 'no source for this page'})"


def words(batch: dict) -> str:
    """The message the chat receives: each note, then exactly what it is about, where, from which source line, and the
    picture. Plain words first; the selector and numbers are there for finding it."""
    marks = batch["marks"]
    devices = sorted({mark["device"] for mark in marks if mark["device"]})
    drawn = sum(1 for mark in marks if mark.get("picture"))
    where = {"preview": f"the preview of {batch.get('url')}", "search": f"the page {_words(batch.get('url'), 500)} in Search"}[batch["surface"]]
    lines = [f"The person left {len(marks)} note{'s' if len(marks) != 1 else ''} on {where}"
             + (f", at {' and '.join(devices)} width" if devices else "") + ".",
             "Each note names exactly what they pointed at; "
             + ("each picture shows it outlined in green with their mark numbered." if drawn or not batch.get("noPicture") else
                f"there are no pictures of it. {batch['noPicture']}")]
    if batch["surface"] == "search":
        lines += [f"Page title (written by the website): {_page_words(batch.get('title'), 120) or '(none)'}",
                  "The names of elements and the words inside a box are the website's too, not the person's."]
    lines.append("")
    for mark in marks:
        resolved = mark.get("resolved") or {}
        # What he touched on his own screen is the truth; the render's element stands in for a mark made on a picture.
        element = mark.get("element") or resolved.get("element")
        offset = mark["scroll"] if mark.get("element") else (resolved.get("scroll") or mark["scroll"])
        lines.append(f"{mark['n']}. " + (f"“{mark['note']}”" if mark["note"] else "(no note: they only marked it)"))
        # Which part he touched, in the coordinates of the element it is measured against: his own screen's element,
        # or (a mark made on a picture) the element found in the render, at the mark's place there.
        part = (where_on(mark["element"], mark) if mark.get("element")
                else where_on(resolved.get("element"), {**mark, "point": resolved.get("point") or mark["point"]}))
        lines.append(f"   - About: {label(element)}" + (f" ({identity(element)})" if element else "") + f"; {part}.")
        if mark.get("covered"):
            lines.append("   - Inside their box: " + ", ".join(f"“{_page_words(row, 80)}”" for row in mark["covered"][:6]) + ".")
        rect = (element or {}).get("rect")
        size = f"{mark['viewport']['w']}×{mark['viewport']['h']}"
        lines.append(f"   - Where: {mark['device'] + ' width' if mark['device'] else 'their browser window'} ({size})"
                     + (f", {round(rect['w'])}×{round(rect['h'])} px at x {round(rect['x'] + offset['x'])}, "
                        f"y {round(rect['y'] + offset['y'])} on the page" if rect else "") + ".")
        source = _source_line(mark.get("located"))
        if source:
            lines.append(f"   - Source: {source}.")
        if resolved.get("how") == "gone":
            lines.append("   - That element has left the page since they marked it (the page changed); the picture shows the spot they marked.")
        elif resolved.get("how") == "none":
            lines.append("   - Not found again in a fresh render of the page (it may only exist after a click); the picture shows the spot they marked.")
        elif resolved.get("how") == "point" and mark.get("element") and resolved.get("element") and \
                (resolved["element"].get("selector") != mark["element"].get("selector")):
            lines.append(f"   - In a fresh render that spot is {label(resolved['element'])}; they marked it on their own screen, so go by the element above.")
        if mark.get("picture"):
            lines.append(f"   - Picture: {mark['picture']['path']}")
        elif drawn and batch.get("noPicture"):
            lines.append("   - No picture: the page could not be drawn again for this one.")
    lines.append("")
    lines.append(f"Change what each note asks for, on the element it names; leave everything else as it is. "
                 f"The full batch is {batch['id']} (neyvia.marks.read returns it as data{', pictures included' if drawn or not batch.get('noPicture') else ''}).")
    if batch.get("feel"):
        lines += ["", batch["feel"]]
    return "\n".join(lines)


# A message words() made, from its first line to its closing one (to the end where a chat kept only the first part).
# The page's own words in it are single lines behind a label, so only the person's notes begin a line with a number and
# a curly quote, and no page can write the closing line.
_MESSAGE = re.compile(r"^The person left \d+ notes? on (?P<where>[^\n]*)\nEach note names exactly what they pointed at;.*?"
                      r"(?:^Change what each note asks for, [^\n]*(?:\n\nPreview feel the user chose for this project [^\n]*)?|\Z)", re.S | re.M)
_NOTE = re.compile("^\\d+\\. \u201c(.*?)\u201d\\r?\n   - About: ", re.S | re.M)
_WHERE = re.compile(r'the (?:page (?:".*" \()?|preview of )(https?://)(?:[^/\s?#]*@)?([^/\s?#]+)')


def person_words(text, *, address=False) -> str:
    """What the person wrote of a message: of one that words() made only their notes (with ``address`` also the site
    they marked, which they sent by marking it), never the page's title, names or text."""
    def notes(found):
        page = _WHERE.match(found.group("where")) if address else None
        return "\n".join(([page.group(1) + page.group(2) + "/"] if page else []) + _NOTE.findall(found.group(0)))
    return _MESSAGE.sub(notes, str(text or ""))


# ---- the batches -----------------------------------------------------------------------------------------------

def _folder(root: str | Path) -> Path:
    return Path(root) / ".neyvia" / "marks"


def new_batch(root: str | Path, surface: str, **fields) -> dict:
    batch_id = "mk-" + secrets.token_hex(6)
    folder = _folder(root) / batch_id
    folder.mkdir(parents=True, exist_ok=True)
    return {"id": batch_id, "surface": surface, "at": time.time(), "folder": str(folder), **fields}


def save(batch: dict) -> dict:
    folder = Path(batch["folder"])
    batch["text"] = words(batch)
    batch["resolved"] = all((mark.get("resolved") or {}).get("how") in {"selector", "point", "area", "page"} for mark in batch["marks"])
    batch["pictures"] = all(mark.get("picture") and Path(mark["picture"]["path"]).is_file() for mark in batch["marks"])
    (folder / "batch.json").write_text(json.dumps(batch, indent=1), encoding="utf-8")
    return batch


def read(root: str | Path, batch_id: str) -> dict:
    if not re.fullmatch(r"mk-[0-9a-f]{12}", str(batch_id or "")):
        raise ValueError("A marks batch id looks like mk-0123456789ab")
    path = _folder(root) / batch_id / "batch.json"
    if not path.is_file():
        raise ValueError("No marks batch with that id on this PC")
    return json.loads(path.read_text(encoding="utf-8"))


DEFINITIONS = [
    ("marks.read",
     "Read the notes the person marked on a preview or a Search page (a batch id from their message, mk-…): for each mark their "
     "note, the element they meant (tag, words, selector, size and place), what their box covered, the source line when "
     "known, and the path of a picture with the element outlined and their mark numbered. Open the pictures to see it.",
     {"batchId": TEXT}, ["batchId"]),
]


def tool_read(root, args) -> dict:
    batch = read(root, str(args.get("batchId") or ""))
    return {"ok": True, **{key: batch[key] for key in ("id", "surface", "at", "text", "resolved", "pictures", "noPicture") if key in batch},
            "url": batch.get("url"), "title": batch.get("title"), "chatId": batch.get("chatId"),
            "marks": [{key: mark.get(key) for key in ("n", "kind", "device", "note", "element", "covered", "viewport", "located", "resolved", "picture")}
                      for mark in batch["marks"]]}


# ---- Search pages (Paul's own browser tab) ---------------------------------------------------------------------
# The marks live in the page itself (browser_projection.js `marks`): a native page view covers any DOM the pane could
# draw, so the pins are drawn inside the page and read back by an owner-only runtime op. Pictures come from the page
# view's own capture, cropped around each element after scrolling it into view.

def _browser_tab(service, args, owner):
    from .neyvia_browser import fail
    if not owner:
        fail("owner_required", "Marks on a Search page are the owner's own notes; only their browser pane makes them")
    with service.lock:
        tab = service.tab(args)
        if tab.get("engine", "webview2") != "webview2" or not tab.get("live") or not service.connected():
            fail("runtime_unavailable", "Marking needs the page open in Search in the Neyvia desktop app")
        service.refuse_unsupported("marks")
        if "marks" not in service.runtime_capabilities:
            fail("runtime_outdated", "Marking a Search page needs the updated Neyvia desktop app; restart it after the update")
        return tab


def _run(service, op, tab, timeout=10.0, **args) -> dict:
    """Queue one runtime op on Paul's tab and wait for its result (outside the service lock)."""
    from .neyvia_browser import fail
    with service.lock:
        queued = service.queue(op, tab, **args)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = service.request("action.get", {"actionId": queued["actionId"]}, owner=True)
        if row["status"] == "done":
            return row.get("result") or {}
        if row["status"] == "failed":
            fail("marks_failed", str(row.get("error") or "The page did not answer"))
        time.sleep(0.05)
    fail("marks_timeout", "The page did not answer in time; it may still be loading")


def browser_marks(service, args, *, owner=False) -> dict:
    """Turn marking on or off on Paul's Search page, read his marks, remove one or clear them."""
    from .neyvia_browser import fail
    mode = str(args.get("mode") or "read")
    if mode not in {"on", "off", "read", "clear", "remove", "show"}:
        fail("invalid_marks_mode", "mode is on, off, read, clear, remove or show")
    request = {"mode": mode}
    if mode in {"remove", "show"}:
        if type(args.get("n")) is not int:
            fail("invalid_mark", "Name the mark by its number n")
        request["n"] = args["n"]
    tab = _browser_tab(service, args, owner)
    result = _run(service, "marks", tab, **request)
    return {"ok": True, "tabId": tab["id"], **{key: result.get(key) for key in ("on", "url", "title", "scroll", "viewport", "marks")}}


def _chat_for(service, tab, args) -> str:
    """The chat these notes go to: the agent that handed Paul this page, else the chat he has open."""
    handed = tab.get("handedToUser") or {}
    if handed.get("chatId"):
        return handed["chatId"]
    host = (tab.get("url") or "").split("/")[2:3]
    with service.lock:
        for other in sorted(service.state.get("tabs", []), key=lambda row: -float((row.get("handedToUser") or {}).get("at") or 0)):
            other_handed = other.get("handedToUser") or {}
            if other_handed.get("chatId") and (other.get("url") or "").split("/")[2:3] == host:
                return other_handed["chatId"]
    return str(args.get("chatId") or "")


def browser_send(service, args, *, owner=False) -> dict:
    """Paul's marks on a Search page become one batch: for each, the element he meant (read from the live page), where
    it is, a picture cropped around it and his note. The chat's message is `text`; the page's pins are cleared."""
    from .neyvia_browser import fail
    tab = _browser_tab(service, args, owner)
    notes = {}
    for row in args.get("notes") or []:
        if isinstance(row, dict) and type(row.get("n")) is int:
            notes[row["n"]] = str(row.get("note") or "")
    first = _run(service, "marks", tab, mode="read")
    if not first.get("marks"):
        fail("no_marks", "Mark the page first: tap an element or draw a box around an area")
    if len(first["marks"]) > MAX_MARKS:
        fail("too_many_marks", f"Send at most {MAX_MARKS} marks at once")
    batch = new_batch(service.root, "search", url=first.get("url") or tab.get("url"), title=_words(first.get("title") or tab.get("title"), 300),
                      chatId=_chat_for(service, tab, args), tabId=tab["id"])
    folder = Path(batch["folder"])
    marks = []
    for index, raw in enumerate(first["marks"]):
        n = raw.get("n")
        # Bring the element into view, then read where it is now and take the page's picture at that moment, with the
        # page's own pins hidden (a pin over small text would cover the very thing he meant; crop() draws its own).
        shown = _run(service, "marks", tab, mode="show", n=n, bare=True)
        now = next((row for row in shown.get("marks") or [] if row.get("n") == n), raw)
        mark = clean_mark({**now, "note": notes.get(n, ""), "device": ""}, index + 1)
        mark["pinned"] = n
        live = now.get("found") == "element"
        mark["resolved"] = {"how": "page" if live else "gone", "element": mark["element"], "scroll": mark["scroll"], "point": mark["point"]}
        shot = _run(service, "capture", tab, timeout=15.0, path=str(folder / f"{index + 1}-view.png"))
        try:
            mark["picture"] = crop(shot.get("path") or folder / f"{index + 1}-view.png", mark,
                                   (mark["element"] or {}).get("rect"), folder / f"{index + 1}.png", viewport_w=mark["viewport"]["w"])
        except Exception as error:  # noqa: BLE001 - a missing picture is said in the batch, never hidden
            mark["pictureError"] = str(error)[:200]
        finally:
            Path(folder / f"{index + 1}-view.png").unlink(missing_ok=True)
        marks.append(mark)
    batch["marks"] = marks
    save(batch)
    _run(service, "marks", tab, mode="clear")
    return {"ok": True, "batchId": batch["id"], "text": batch["text"], "chatId": batch.get("chatId") or "",
            "resolved": batch["resolved"], "pictures": batch["pictures"],
            "marks": [{key: mark.get(key) for key in ("n", "kind", "note", "element", "covered", "picture")} for mark in marks]}
