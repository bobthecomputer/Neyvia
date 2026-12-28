"""Keep screenshots small before they enter a model's history.

A full-size PNG screenshot costs thousands of image tokens on every later turn, because history is replayed.
Every image that is about to become model input goes through ``shrunk_image``: 1024 px long edge, JPEG.
"""
from __future__ import annotations

import base64
import io
from pathlib import Path

LONG_EDGE = 1024
JPEG_QUALITY = 80


def turned(picture) -> int | None:
    """The turn a photo's own mark asks for (a Pillow Transpose value), or None. Phones store a portrait photo lying on its
    side with a mark that says so; every viewer follows the mark, but the pixels themselves are sideways."""
    from PIL import Image
    turn = Image.Transpose
    try:
        mark = picture.getexif().get(274)
    except Exception:  # noqa: BLE001 - a damaged mark asks for nothing
        return None
    return {2: turn.FLIP_LEFT_RIGHT, 3: turn.ROTATE_180, 4: turn.FLIP_TOP_BOTTOM, 5: turn.TRANSPOSE,
            6: turn.ROTATE_270, 7: turn.TRANSVERSE, 8: turn.ROTATE_90}.get(mark)


def upright(picture):
    """The picture as a person sees it, without the mark that has been followed."""
    if turned(picture) is None:
        return picture
    picture.load()  # Pillow turns a TIFF itself while it reads the pixels, and drops the mark: turning it again undid that
    turn = turned(picture)
    if turn is None:
        return picture
    straight = picture.transpose(turn)
    for mark in ("exif", "xmp", "XML:com.adobe.xmp", "Raw profile type exif"):
        straight.info.pop(mark, None)
    return straight


def upright_base64(mime: str, data: str) -> tuple[str, str]:
    """A picture sent with a message, turned upright when its own mark says it is stored turned; any other comes back as it is.
    Models get only the pixels, so a photographed page would otherwise reach them lying on its side."""
    from PIL import Image
    try:
        raw = base64.b64decode(data)
        with Image.open(io.BytesIO(raw)) as picture:
            if turned(picture) is None or picture.width * picture.height > 50_000_000:
                return mime, data
            picture = upright(picture)
            icc = picture.info.get("icc_profile")
            clear = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
            for quality in (90, 80, 70):  # no larger than it came: services limit the size of a picture
                out = io.BytesIO()
                if clear:
                    picture.save(out, format="PNG")
                    break
                (picture if picture.mode in ("L", "RGB") else picture.convert("RGB")).save(
                    out, format="JPEG", quality=quality, optimize=True, icc_profile=icc if picture.mode != "CMYK" else None)
                if out.tell() <= len(raw):
                    break
    except Exception:  # noqa: BLE001 - a picture that cannot be read here is still sent as the person attached it
        return mime, data
    return "image/png" if clear else "image/jpeg", base64.b64encode(out.getvalue()).decode("ascii")


def _eight_bits(picture):
    """A picture with more than 8 bits of grey (scans, depth maps) scaled to 8: a plain conversion cuts it off at white."""
    grey = picture.convert("I") if picture.mode.startswith("I") else picture
    low, high = grey.getextrema()
    if 0 <= low and high <= (1 if grey.mode == "F" else 255):
        scale, start = (255, 0) if grey.mode == "F" else (1, 0)
    elif 0 <= low and high <= (255 if grey.mode == "F" else 65535):
        scale, start = (1, 0) if grey.mode == "F" else (255 / 65535, 0)
    else:
        scale = 255 / ((high - low) or 1)
        start = -low * scale
    return grey.convert("F").point(lambda value: value * scale + start).convert("L")


def shrunk_image(raw: bytes, *, long_edge: int = LONG_EDGE, quality: int = JPEG_QUALITY) -> tuple[str, bytes]:
    """Return ``(mime, bytes)``: the image scaled so its long edge is at most ``long_edge``, as JPEG.

    A photo is turned upright first. A JPEG that is upright and small enough is returned unchanged, so repeated calls are
    stable.
    """
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as picture:
        picture.load()
        fits = max(picture.size) <= long_edge
        if fits and picture.format == "JPEG" and turned(picture) is None:
            return "image/jpeg", raw
        picture = upright(picture)
        if picture.mode[0] in "IF":
            picture = _eight_bits(picture)
        flat = picture
        if picture.mode in ("RGBA", "LA", "P"):
            rgba = picture.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
        elif picture.mode != "RGB":
            flat = picture.convert("RGB")
        if not fits:
            scale = long_edge / max(flat.size)
            flat = flat.resize((max(1, round(flat.width * scale)), max(1, round(flat.height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        flat.save(out, format="JPEG", quality=quality, optimize=True)
        return "image/jpeg", out.getvalue()


def shrunk_data_url(path: Path) -> str:
    mime, data = shrunk_image(Path(path).read_bytes())
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
