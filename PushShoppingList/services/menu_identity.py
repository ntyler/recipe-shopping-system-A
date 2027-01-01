"""Validated design data for source-based menus. No remote HTML, CSS or image URLs are rendered."""
import base64
from contextlib import closing
from io import BytesIO
import math
import re
from threading import Lock

from PIL import Image, ImageOps

_PDF_LOCK = Lock()
_IMAGE_PREFIX = "data:image/webp;base64,"
FONT_NAME = re.compile(r"[\w .-]{1,55}", re.UNICODE)


def dimensions(doc):
    try:
        values = [float(doc.get("width", 8.5)), float(doc.get("height", 11))]
        if all(math.isfinite(v) and 3.5 <= v <= 36 for v in values):
            return dict(width=round(values[0], 5), height=round(values[1], 5))
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError("Choose a width and height between 3.5 and 36 inches.")


def choice(value, options):
    return value if type(value) is type(options[0]) and value in options else options[0]


def family(name, default):
    return name if isinstance(name, str) and FONT_NAME.fullmatch(name) else default


def color(value, default):
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default


def number(value, default, low, high):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return round(min(high, max(low, value)))
    return default


def image_data(content, *, banner=False, box=None):
    """Extract raster artwork from an identified image or the first page of a PDF."""
    if not content:
        return ""
    try:
        if content.startswith(b"%PDF-"):
            import pypdfium2 as pdfium
            with _PDF_LOCK:
                with closing(pdfium.PdfDocument(content)) as pdf, closing(pdf[0]) as page:
                    longest = max(page.get_size())
                    if not math.isfinite(longest) or longest <= 0:
                        return ""
                    with closing(page.render(scale=1800 / longest)) as bitmap:
                        image = bitmap.to_pil().copy()
        else:
            with Image.open(BytesIO(content)) as source:
                if source.format not in ("JPEG", "PNG", "WEBP") or source.width * source.height > 32000000:
                    return ""
                image = ImageOps.exif_transpose(source).convert("RGBA")
        if box is not None:
            if not isinstance(box, list) or len(box) != 4 or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in box):
                return ""
            x, y, right, bottom = box
            if right - x < .02 or bottom - y < .015 or (right - x) * (bottom - y) > .48:
                return ""
            image = image.crop((x * image.width, y * image.height, right * image.width, bottom * image.height))
        image.thumbnail((1440, 750) if banner else (660, 440), Image.Resampling.LANCZOS)
        if min(image.size) < 12:
            return ""
        out = BytesIO()
        image.save(out, "WEBP", quality=88)
        if out.tell() > 450000:
            image.thumbnail((900, 500))
            out = BytesIO()
            image.save(out, "WEBP", quality=78)
        return _IMAGE_PREFIX + base64.b64encode(out.getvalue()).decode("ascii")
    except (OSError, ValueError, ImportError, RuntimeError, IndexError, Image.DecompressionBombError):
        return ""


def safe_image(value):
    if not value:
        return ""
    message = "Choose a smaller valid restaurant graphic."
    if not isinstance(value, str) or len(value) > 750000 or not value.startswith(_IMAGE_PREFIX):
        raise ValueError(message)
    try:
        data = base64.b64decode(value[len(_IMAGE_PREFIX):], validate=True)
        with Image.open(BytesIO(data), formats=["WEBP"]) as img:
            if img.width > 1600 or img.height > 1000:
                raise ValueError(message)
            img.verify()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(message) from exc
    return value


def profile(raw):
    if not isinstance(raw, dict) or not raw:
        return {}
    return dict(
        heading=family(raw.get("heading"), "Georgia"), body=family(raw.get("body"), "Arial"),
        fallback=choice(raw.get("fallback"), ("sans-serif", "serif", "cursive", "monospace")),
        alignment=choice(raw.get("alignment"), ("left", "center", "right")),
        section=choice(raw.get("section"), ("plain", "rule", "band", "center")),
        flow=choice(raw.get("flow"), ("rows", "columns")),
        border=choice(raw.get("border"), ("none", "single", "double")),
        price=choice(raw.get("price"), ("right", "inline", "dots")),
        uppercase=raw.get("uppercase") is True, separators=raw.get("separators") is True,
        bold=raw.get("bold") is not False, bannerText=raw.get("bannerText") is True,
        size=number(raw.get("size"), 16, 13, 24), sectionSize=number(raw.get("sectionSize"), 24, 16, 38),
        gap=number(raw.get("gap"), 14, 6, 32),
        paper=color(raw.get("paper"), "#ffffff"), ink=color(raw.get("ink"), "#252525"),
        accent=color(raw.get("accent"), "#8a3c25"), columns=choice(raw.get("columns"), (1, 2, 3)),
        logo=safe_image(raw.get("logo")), banner=safe_image(raw.get("banner")),
        showLogo=raw.get("showLogo") is not False, showBanner=raw.get("showBanner") is not False,
        source=str(raw.get("source") or "Menu reference")[:100],
        summary=str(raw.get("summary") or "")[:280],
    )


def text_profile(brand):
    return {k: v for k, v in brand.items() if k not in ("banner", "logo")}


def apply_profile(doc, identity):
    doc.update(brand=identity, theme="source", ornament=False, compact=False, font="source",
               **{key: identity[key] for key in ("paper", "ink", "accent", "columns")})
    return doc
