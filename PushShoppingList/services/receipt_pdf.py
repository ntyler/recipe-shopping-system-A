"""Build a private receipt PDF in memory. No temporary PDF, OCR text or source filenames."""
from hashlib import sha256
from io import BytesIO
from threading import Lock

import numpy as np
from PIL import Image, ImageOps
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from . import pantry_receipts, pdf_rendering, receipt_alignment as alignment


# Keep multiple large camera rolls from being decoded concurrently.
_BUILD = Lock()


def _jpeg(data):
    """Normalize EXIF orientation and strip metadata, including GPS and embedded thumbnails."""
    if data[4:8] == b"ftyp":
        import pillow_heif
        pillow_heif.register_heif_opener()
    with Image.open(BytesIO(data)) as source:
        if source.width * source.height > 40_000_000 or getattr(source, "n_frames", 1) != 1:
            raise ValueError("Unsupported receipt frame")
        oriented = ImageOps.exif_transpose(source)
        if "A" in oriented.getbands() or "transparency" in oriented.info:
            rgba = oriented.convert("RGBA")
            pixels = Image.new("RGB", rgba.size, "white")
            pixels.paste(rgba, mask=rgba.getchannel("A"))
        else:
            pixels = oriented.convert("RGB")
        # Reserve space for every permitted section and PDF stream encoding.
        # Keep small scans at full quality, even on later extensions.
        budget = int(.78 * pantry_receipts.BATCH_LIMIT / pantry_receipts.PHOTO_LIMIT)
        for quality in (95, 90, 85):
            output = BytesIO()
            pixels.save(output, format="JPEG", quality=quality, subsampling=0 if quality == 95 else 2)
            if output.tell() <= budget:
                return output.getvalue()
        while output.tell() > budget:
            factor = min(.9, (budget / output.tell()) ** .5)
            pixels.thumbnail((max(1, int(pixels.width * factor)), max(1, int(pixels.height * factor))),
                             Image.Resampling.LANCZOS)
            output = BytesIO()
            pixels.save(output, format="JPEG", quality=85)
            if min(pixels.size) < 2:
                raise ValueError("Unsupported photo dimensions")
        return output.getvalue()


def _preview(data):
    with Image.open(BytesIO(data)) as im:
        im.thumbnail((1024, 1800))
        return np.asarray(im.convert("L"))


def _sections(pdf, count):
    """Only for our previously verified PDFs. Reuse embedded JPEGs without resampling."""
    reader = PdfReader(BytesIO(pdf), strict=True)
    if not 1 <= len(reader.pages) <= count <= pantry_receipts.PHOTO_LIMIT:
        raise ValueError("Unexpected receipt page count")
    frames = []
    for page in reader.pages:
        objects = page["/Resources"]["/XObject"]
        for operands, op in page.get_contents().operations:
            if op == b"Do":
                obj = objects[operands[0]]
                if obj["/Subtype"] != "/Image" or len(frames) >= count:
                    raise ValueError("Unexpected receipt content")
                frames.append(obj.get_data())
    if len(frames) != count:
        raise ValueError("Incomplete receipt")
    return frames, len(reader.pages)


def _page(canvas, page, frames, images):
    bounds = np.vstack([alignment._corners(images[i], matrix) for i, matrix, _, _ in page])
    left, top = bounds.min(axis=0)
    width, height = bounds.max(axis=0) - (left, top)
    scale = min(360 / width, 14000 / height)
    canvas.setPageSize((width * scale, height * scale))
    # Apply the alignment directly as PDF transforms. Each section keeps its full
    # resolution and a later continuation can still use the original bottom edge.
    canvas.transform(scale, 0, 0, -scale, -left * scale, (top + height) * scale)
    for i, matrix, low, high in page:
        canvas.saveState()
        y1 = top if low is None else low
        y2 = top + height if high is None else high
        clip = canvas.beginPath()
        clip.rect(left, y1, width, y2 - y1)
        canvas.clipPath(clip, stroke=0)
        (a, c, x), (b, d, y) = matrix[:2]
        canvas.transform(a, b, c, d, x, y)
        h, w = images[i].shape
        canvas.transform(1, 0, 0, -1, 0, h)
        canvas.drawImage(ImageReader(BytesIO(frames[i])), 0, 0, width=w, height=h)
        canvas.restoreState()
    canvas.showPage()


def _document(frames):
    images = [_preview(frame) for frame in frames]
    pages = alignment.layout(images)
    buffer = BytesIO()
    canvas = Canvas(buffer, invariant=1, pageCompression=1)
    canvas.setTitle("Receipt")
    for page in pages:
        _page(canvas, page, frames, images)
    canvas.save()
    data = buffer.getvalue()
    if len(data) > pantry_receipts.BATCH_LIMIT:
        raise ValueError("Receipt PDF exceeds the combined file limit")
    recovered, count = _sections(data, len(frames))
    if recovered != frames or count != len(pages):
        raise ValueError("Receipt PDF verification failed")
    # Verify with a second PDF engine, independently of the writer and stream checks.
    for number in range(1, count + 1):
        with Image.open(pdf_rendering.page_png(data, number)) as rendered:
            rendered.load()
            if rendered.convert("L").getextrema() == (255, 255) and any(
                    images[i].min() < 210 for i, *_ in pages[number - 1]):
                raise ValueError("Blank receipt page")
    return data, count


def build(files, previous, expected):
    """Expand an earlier PDF in place in the approved order, including prepended sections."""
    with _BUILD:
        sources, frames = [], []
        for data in files:
            digest = sha256(data).hexdigest()
            if previous and digest == previous["digest"]:
                sources.extend(previous["sources"])
                existing, _ = _sections(data, previous["frames"])
                frames.extend(existing)
            else:
                if digest not in expected:
                    raise ValueError("Receipt source changed")
                if digest not in sources:
                    frames.append(_jpeg(data))
                sources.append(digest)
        if sources != expected or not 1 <= len(frames) <= pantry_receipts.PHOTO_LIMIT:
            raise ValueError("Receipt photo order changed")
        data, pages = _document(frames)
        return data, dict(digest=sha256(data).hexdigest(), pages=pages, frames=len(frames), sources=sources)
