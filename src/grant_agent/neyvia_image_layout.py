"""Reference renderer for JSON UI layouts (layout format v1.1), used by image.layout_preview.

Draws a layout over a background with mock data, the way a game's UI kit would: anchors, 9-slice panels with nearest
scaling, bars, word-wrapped text, lists with a focused item, buttons with a focus frame and {bindings} into the data
(data.paths.0.name, focus.item.*). Fonts are the closest Windows fonts, never the game's own.

Layout nodes: {type: image|panel|layer|bar|text|list|button, x, y, w, h, anchor: tl|tc|tr|cl|c|cr|bl|bc|br, visible,
tile, slice, scale, alpha, tint, value, max, back, fill, dir, segments, text, font, size, color, outline, maxWidth,
align, items, template, gap, focus, children}.
"""
from __future__ import annotations

import re
from pathlib import Path

ANCH = {"tl": (0, 0), "tc": (.5, 0), "tr": (1, 0), "cl": (0, .5), "c": (.5, .5), "cr": (1, .5), "bl": (0, 1), "bc": (.5, 1), "br": (1, 1)}
FONTS = {"title": ("C:/Windows/Fonts/impact.ttf", "DejaVuSans-Bold.ttf"), "body": ("C:/Windows/Fonts/bahnschrift.ttf", "DejaVuSans.ttf"),
         "small": ("C:/Windows/Fonts/bahnschrift.ttf", "DejaVuSans.ttf")}


class Renderer:
    def __init__(self, atlas: dict, sheet):
        self.atlas = atlas.get("tiles") or {}
        self.sheet = sheet
        self.missing: set[str] = set()
        self._fonts: dict = {}

    def font(self, kind: str, size: int):
        from PIL import ImageFont
        key = (kind, size)
        if key not in self._fonts:
            font = None
            for candidate in FONTS.get(kind, FONTS["body"]):
                try:
                    font = ImageFont.truetype(candidate, size)
                    break
                except OSError:
                    continue
            self._fonts[key] = font or ImageFont.load_default(size)
        return self._fonts[key]

    def lookup(self, name, data):
        cur = data
        for part in str(name).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):  # data.paths.0.name
                cur = cur[int(part)]
            else:
                self.missing.add(str(name))
                return None
        return cur

    def fill(self, text, data):
        return re.sub(r"\{([\w.]+)\}", lambda m: "" if (v := self.lookup(m.group(1), data)) is None else str(v), str(text))

    def tile(self, name, data):
        name = self.fill(name, data)
        rect = self.atlas.get(name)
        if not rect:
            self.missing.add("tile:" + name)
            return None
        x, y, w, h = rect
        return self.sheet.crop((x, y, x + w, y + h))

    @staticmethod
    def nine(t, w, h, sl, scale=2):
        """9-slice with nearest scaling; the borders keep pixel scale `scale`."""
        from PIL import Image
        left, top, right, bottom = sl
        W, H = t.size
        out = Image.new("RGBA", (w, h))
        xs = [(0, left, 0, left * scale), (left, W - right, left * scale, w - right * scale), (W - right, W, w - right * scale, w)]
        ys = [(0, top, 0, top * scale), (top, H - bottom, top * scale, h - bottom * scale), (H - bottom, H, h - bottom * scale, h)]
        for sx0, sx1, dx0, dx1 in xs:
            for sy0, sy1, dy0, dy1 in ys:
                if sx1 > sx0 and sy1 > sy0 and dx1 > dx0 and dy1 > dy0:
                    out.paste(t.crop((sx0, sy0, sx1, sy1)).resize((dx1 - dx0, dy1 - dy0), Image.NEAREST), (dx0, dy0))
        return out

    @staticmethod
    def tint(im, hexcol, alpha=1.0):
        from PIL import Image
        im = im.copy()
        if hexcol:
            c = tuple(int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
            px = Image.new("RGBA", im.size, c + (255,))
            im = Image.composite(Image.blend(im, px, .35), im, im.getchannel("A").point(lambda v: 255 if v else 0))
        if alpha < 1:
            im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
        return im

    def draw(self, canvas, node, ox, oy, data, ctx):
        from PIL import Image, ImageDraw
        if node.get("visible") and not self.lookup(node["visible"], data):
            return
        t, x, y = node["type"], ox + node.get("x", 0), oy + node.get("y", 0)
        w, h, img = node.get("w"), node.get("h"), None
        sc, al = node.get("scale", 1), node.get("alpha", 1)
        if t == "image":
            img = self.tile(node["tile"], data)
            if img is not None:
                w, h = w or round(img.width * sc), h or round(img.height * sc)
                img = img.resize((w, h), Image.NEAREST)
        elif t == "panel":
            src = self.tile(node["tile"], data)
            img = self.nine(src, w, h, node.get("slice", [8, 8, 8, 8])) if src is not None else None
        elif t == "layer":
            src = self.tile(node["tile"], data)
            img = src.resize(canvas.size, Image.NEAREST) if src is not None else None
            x = y = 0
            w, h = canvas.size
        elif t == "bar":
            v, m = self.lookup(node["value"], data) or 0, self.lookup(node["max"], data) or 1
            img = Image.new("RGBA", (w, h))
            if node.get("back") and (b := self.tile(node["back"], data)) is not None:
                img.alpha_composite(b.resize((w, h), Image.NEAREST))
            if (f := self.tile(node["fill"], data)) is not None:
                f = f.resize((w, h), Image.NEAREST)
                frac = max(0, min(1, v / m))
                if node.get("dir", "right") == "up":
                    cut = round(h * (1 - frac))
                    img.alpha_composite(f.crop((0, cut, w, h)), (0, cut))
                else:
                    img.alpha_composite(f.crop((0, 0, round(w * frac), h)))
            for i in range(1, node.get("segments", 0)):
                ImageDraw.Draw(img).line([(w * i // node["segments"], 2), (w * i // node["segments"], h - 3)], fill=(0, 0, 0, 160), width=2)
        elif t == "text":
            font = self.font(node.get("font", "body"), node.get("size", 20))
            s = self.fill(node["text"], data)
            if node.get("maxWidth"):  # word wrap to maxWidth, as the kit must
                out_lines = []
                for para in s.split("\n"):  # explicit line breaks stay
                    lines, cur = [], ""
                    for word in para.split():
                        test = (cur + " " + word).strip()
                        if cur and ImageDraw.Draw(canvas).textlength(test, font=font) > node["maxWidth"]:
                            lines.append(cur)
                            cur = word
                        else:
                            cur = test
                    out_lines += lines + [cur]
                s = "\n".join(out_lines)
            bb = ImageDraw.Draw(canvas).multiline_textbbox((0, 0), s, font=font)
            w, h = bb[2] - bb[0], bb[3] - bb[1] + 6
            img = Image.new("RGBA", (w + 6, h + 6))
            d = ImageDraw.Draw(img)
            col = node.get("color", "#FFFFFF")
            if node.get("outline"):
                d.multiline_text((3, 3 - bb[1]), s, font=font, fill=col, stroke_width=2, stroke_fill=node["outline"], align=node.get("align", "left"))
            else:
                d.multiline_text((3, 3 - bb[1]), s, font=font, fill=col, align=node.get("align", "left"))
            w, h = img.size
        elif t == "list":
            items = self.lookup(node["items"], data) or []
            tw, th = node["template"].get("w", 0), node["template"].get("h", 0)
            gap, row = node.get("gap", 0), node.get("dir", "row") == "row"
            total_w = len(items) * tw + max(0, len(items) - 1) * gap if row else tw
            total_h = th if row else len(items) * th + max(0, len(items) - 1) * gap
            ax, ay = ANCH[node.get("anchor", "tl")]
            bx, by = x - round(total_w * ax), y - round(total_h * ay)
            for i, it in enumerate(items):
                d2 = dict(data, item=it, index=i)
                ix, iy = (bx + i * (tw + gap), by) if row else (bx, by + i * (th + gap))
                focused = ctx["focus"] == ctx["seen"]
                ctx["seen"] += 1
                if focused and node.get("focus", {}).get("scale"):
                    s = node["focus"]["scale"]
                    sub = Image.new("RGBA", canvas.size)
                    self.draw(sub, dict(node["template"], x=0, y=0), 0, 0, d2, ctx)
                    sub = sub.crop((0, 0, tw, th)).resize((round(tw * s), round(th * s)), Image.NEAREST)
                    canvas.alpha_composite(sub, (ix - (sub.width - tw) // 2, iy - (sub.height - th) // 2))
                else:
                    self.draw(canvas, dict(node["template"], x=0, y=0), ix, iy, d2, ctx)
            return
        elif t == "button":
            focused = ctx["focus"] == ctx["seen"]
            ctx["seen"] += 1
            for c in node.get("children", []):
                c2 = dict(c)
                if focused and c.get("type") == "panel" and node.get("focus", {}).get("frame"):
                    c2["tile"] = node["focus"]["frame"]
                self.draw(canvas, c2, x, y, data, ctx)
            return
        if img is not None:
            ax, ay = ANCH[node.get("anchor", "tl")]
            x, y = x - round(img.width * ax), y - round(img.height * ay)
            canvas.alpha_composite(self.tint(img, node.get("tint"), al), (x, y))
        elif w and h:
            ax, ay = ANCH[node.get("anchor", "tl")]
            x, y = x - round(w * ax), y - round(h * ay)
        for c in node.get("children", []):
            self.draw(canvas, c, x, y, data, ctx)

    def focusables(self, nodes, data, out):
        """Focusable things in document order: one per list item, one per button (the order the kit uses)."""
        for n in nodes:
            if n.get("visible") and not n["visible"].startswith("focus.") and not self.lookup(n["visible"], data):
                continue
            if n["type"] == "list":
                out += [{"item": it, "index": i, "list": n.get("id")} for i, it in enumerate(self.lookup(n["items"], data) or [])]
            elif n["type"] == "button":
                out.append({"button": n.get("id")})
            else:
                self.focusables(n.get("children", []), data, out)
        return out


def render(layout: dict, data: dict, atlas: dict, sheet_path: Path, background: Path | None = None, focus: int = 0,
           size: tuple[int, int] = (1920, 1080)):
    """Returns (RGB image, sorted missing bindings and tiles)."""
    from PIL import Image
    if not isinstance(layout, dict) or not isinstance(layout.get("nodes"), list):
        raise ValueError("A layout is {nodes: [...]}")
    with Image.open(sheet_path) as sheet:
        renderer = Renderer(atlas, sheet.convert("RGBA"))
    data = dict(data or {})
    found = renderer.focusables(layout["nodes"], data, [])
    if found:  # focus.* bindings: the focused list item (focus.item.*, focus.index, focus.list) or button (focus.button)
        data["focus"] = found[min(focus, len(found) - 1)]
    if background:
        with Image.open(background) as bg:
            canvas = bg.convert("RGBA").resize(size)
    else:
        canvas = Image.new("RGBA", size, (20, 20, 30, 255))
    ctx = {"focus": focus, "seen": 0}
    for node in layout["nodes"]:
        renderer.draw(canvas, node, 0, 0, data, ctx)
    return canvas.convert("RGB"), sorted(renderer.missing)
