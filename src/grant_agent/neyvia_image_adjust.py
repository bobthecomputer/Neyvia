"""Explicit CPU pixel adjustments shared by Image Studio tools."""
import math
from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageStat

NUMBER = {"type": "number", "minimum": 0, "maximum": 4}
DEFINITIONS = [
    ("image.adjust", "Adjust brightness, contrast, saturation, quarter-turn rotation or flips into a new PNG. Preserves source and alpha.",
     {"brightness": NUMBER, "contrast": NUMBER, "saturation": NUMBER,
      "rotate": {"type": "integer", "enum": [0, 90, 180, 270]}, "flipHorizontal": {"type": "boolean"}, "flipVertical": {"type": "boolean"}}, []),
    ("image.history", "Read persistent image revision lineage and current undo/redo position.", {}, []),
    ("image.undo", "Reopen the preceding image revision without deleting or rewriting pixels.", {}, []),
    ("image.redo", "Reopen the next image revision; a new edit starts a new branch.", {}, []),
    ("image.compare", "Measure pixel error against an explicit same-size reference for hill climbing. This is not a semantic or beauty score.",
     {"reference": {"type": "string"}, "candidate": {"type": "string"}}, ["reference", "candidate"]),
]


def adjust(source, output, args):
    factors = {}
    for key in ("brightness", "contrast", "saturation"):
        value = args.get(key, 1)
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 4:
            raise ValueError("Image adjustment factors must be finite numbers from 0 to 4")
        factors[key] = value
    angle = args.get("rotate", 0)
    if type(angle) is not int or angle not in (0, 90, 180, 270):
        raise ValueError("Rotation must be 0, 90, 180 or 270 degrees")
    for key in ("flipHorizontal", "flipVertical"):
        if key in args and type(args[key]) is not bool:
            raise ValueError("Image flips must be booleans")
    with Image.open(source) as original:
        rgba = original.convert("RGBA")
        pixels = rgba.convert("RGB")
        for key, enhancer in (("brightness", ImageEnhance.Brightness), ("contrast", ImageEnhance.Contrast), ("saturation", ImageEnhance.Color)):
            if factors[key] != 1:
                pixels = enhancer(pixels).enhance(factors[key])
        pixels.putalpha(rgba.getchannel("A"))
        if angle:
            pixels = pixels.rotate(-angle, expand=True)
        if args.get("flipHorizontal"):
            pixels = ImageOps.mirror(pixels)
        if args.get("flipVertical"):
            pixels = ImageOps.flip(pixels)
        output.parent.mkdir(parents=True, exist_ok=True)
        pixels.save(output, "PNG")


def compare(reference, candidate):
    with Image.open(reference) as ref, Image.open(candidate) as image:
        if ref.size != image.size:
            raise ValueError("Pixel comparison needs equal-size images; no implicit rescaling")
        difference = ImageChops.difference(ref.convert("RGBA"), image.convert("RGBA"))
        channels = difference.split()
        maximum = channels[0]
        for channel in channels[1:]:
            maximum = ImageChops.lighter(maximum, channel)
        count = ref.width * ref.height
        return {"meanAbsoluteError": sum(ImageStat.Stat(difference).mean) / 4,
                "changedPixelFraction": (count - maximum.histogram()[0]) / count,
                "dimensions": {"width": ref.width, "height": ref.height},
                "scope": "RGBA pixel agreement only; not semantic quality"}
