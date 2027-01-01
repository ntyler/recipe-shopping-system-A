"""PDFium access and page-relative text positions for document previews."""
from contextlib import closing
from ctypes import c_int
from io import BytesIO
import math
import re
from threading import Lock


# PDFium calls must be serialized, even for unrelated documents.
PDFIUM_LOCK = Lock()


def _position(page, x, y, api):
    # Use the same crop box and orientation as page.render(), including rotated scans.
    left, top = c_int(), c_int()
    if not api.FPDF_PageToDevice(page, 0, 0, 10000, 10000, 0, x, y, left, top):
        raise ValueError("Cannot locate this PDF line.")
    return left.value / 10000, top.value / 10000


def _lines(page, text, api, count):
    # Use PDFium's character indices. Extracted strings can omit unmapped glyphs.
    chars = "".join(chr(api.FPDFText_GetUnicode(text, i)) for i in range(count))
    rows = []
    for match in re.finditer(r"[^\r\n]+", chars):
        label = match[0].strip()
        if not label:
            continue
        i = match.start() + match[0].index(label)
        left, bottom, right, top = text.get_charbox(i)
        x, y = _position(page, left, top, api)
        _, end = _position(page, right, bottom, api)
        if end != y:
            rows.append((min(y, end), max(y, end), x, label))
    # Some receipts draw the code, description and price as separate text runs.
    rows.sort()
    while rows:
        top, bottom, _, _ = rows[0]
        size = 1
        while size < len(rows) and rows[size][0] < (top + bottom) / 2:
            bottom = max(bottom, rows[size][1])
            size += 1
        parts = sorted(rows[:size], key=lambda part: part[2])
        yield dict(text=" ".join(part[3] for part in parts), top=top, bottom=bottom)
        del rows[:size]


def text_layout(content, limit):
    import pypdfium2 as pdfium

    with PDFIUM_LOCK, closing(pdfium.PdfDocument(content)) as pdf:
        if len(pdf) > 50:
            return []
        pages = []
        for index in range(len(pdf)):
            with closing(pdf[index]) as page, closing(page.get_textpage()) as text:
                count = text.count_chars()
                limit -= count
                if limit < 0:
                    return []
                pages.append(list(_lines(page, text, pdfium.raw, count)))
        return pages


def page_png(content, number):
    import pypdfium2 as pdfium

    with PDFIUM_LOCK, closing(pdfium.PdfDocument(content)) as pdf:
        if not 1 <= number <= min(len(pdf), 50):
            raise ValueError("Invalid page")
        with closing(pdf[number - 1]) as page:
            width, height = page.get_size()
            if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                raise ValueError("Invalid page size")
            with closing(page.render(scale=min(1600 / width, 6000 / height, 4))) as bitmap:
                output = BytesIO()
                bitmap.to_pil().save(output, "PNG")
                output.seek(0)
                return output
