"""Compare a pair of saved menus without editing either source or its PDF history."""
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
import unicodedata

from .cookbook_service import recipe_key
from .menu_thumbnail_service import preview_document
from .pdf_rendering import PDFIUM_LOCK, _position


def clean(value):
    return " ".join(str(value if value is not None else "").split())


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum())


def dishes(detail):
    result = []
    for section in detail["sections"]:
        for row in section["items"]:
            name = clean(row.get("item_name"))
            category = clean(section.get("section_name"))
            description = clean(row.get("menu_description"))
            result.append(dict(name=name, category=category, description=description,
                               price=clean(row.get("menu_price")), key=fold(name), group=fold(category),
                               recipe=recipe_key(row.get("recipe_url") or "") or row.get("recipe_id") or "",
                               code=clean(row.get("studio_code")), spicy=bool(row.get("studio_spicy")),
                               estimate=row.get("studio_origin") == "estimate", text=fold(description)))
    return result


def _pairs(left, right):
    """Reserve one-to-one matches first. Never use position or price alone to infer a rename."""
    old, new = set(range(len(left))), set(range(len(right)))
    pairs = {}

    def take(i, j, review=False):
        pairs[i] = (j, review)
        old.remove(i)
        new.remove(j)

    def index(rows, remaining, fields):
        groups = defaultdict(list)
        for i in sorted(remaining):
            key = tuple(rows[i][field] for field in fields)
            if all(key):
                groups[key].append(i)
        return groups

    for fields in (("recipe", "key", "group"), ("recipe", "key"), ("recipe",),
                   ("key", "group", "text", "price"), ("key", "group", "price"),
                   ("key", "group", "text"), ("key", "group"), ("key",),
                   ("code", "group")):
        a, b = index(left, old, fields), index(right, new, fields)
        for key, ids in a.items():
            candidates = b.get(key, [])
            if len(ids) == len(candidates) == 1:
                i, j = ids[0], candidates[0]
                take(i, j, fields[0] == "code" and left[i]["key"] != right[j]["key"])

    # Identical duplicates can cancel out. Remaining ambiguous names and possible
    # renames are explicitly marked for review, not reported as confirmed edits.
    for i in sorted(old):
        a = left[i]
        candidates = []
        for j in sorted(new):
            b = right[j]
            if a["key"] and a["key"] == b["key"]:
                weight = 4 + (a["group"] == b["group"]) + (a["text"] == b["text"])
            elif a["recipe"] and a["recipe"] == b["recipe"]:
                weight = 3
            elif a["group"] != b["group"]:
                continue
            elif len(a["text"]) >= 16 and a["text"] == b["text"]:
                weight = 2
            else:
                x, y = a["key"], b["key"]
                if min(len(x), len(y)) < 5 or x[:2] != y[:2]:
                    continue
                weight = SequenceMatcher(None, x[:100], y[:100]).ratio()
                if weight < .8:
                    continue
            candidates.append((weight, -j))
        if candidates:
            j = -max(candidates)[1]
            take(i, j, a != right[j])
    return pairs, new


_AMOUNT = re.compile(r"([$€£¥]?)\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)")


def _price(before, after):
    a, b = _AMOUNT.fullmatch(before), _AMOUNT.fullmatch(after)
    if not a or not b or (a[1] and b[1] and a[1] != b[1]):
        return "price", None
    old, new = (Decimal(m[2].replace(",", "")) for m in (a, b))
    if old == new:
        return None, None
    percent = f"{(new - old) * 100 / old:+.1f}%" if old else None
    return ("increase" if new > old else "decrease"), percent


def _anchor(positions, i, field):
    if i is None or i >= len(positions) or not positions[i]:
        return None
    pos = positions[i]
    fallback = pos.get("name") if field in ("price", "description", "code", "category") else None
    return dict(page=pos["page"], box=pos.get(field) or fallback or pos["row"])


def content_changes(left, right, old_positions, new_positions):
    pairs, additions = _pairs(left, right)
    changes = []

    def add(kind, i, j, before, after, field="row", percent=None):
        name = left[i]["name"] if i is not None else right[j]["name"]
        changes.append(dict(kind=kind, name=name, before=before, after=after, percent=percent,
                            rows=[i, j], categories=[left[i]["category"] if i is not None else "",
                                                    right[j]["category"] if j is not None else ""],
                            reversePercent=_price(after, before)[1] if kind in ("increase", "decrease") else None,
                            left=_anchor(old_positions, i, field), right=_anchor(new_positions, j, field)))

    for i, a in enumerate(left):
        if i not in pairs:
            add("removed", i, None, a["price"] or a["category"], "")
            continue
        j, review = pairs[i]
        b = right[j]
        if review:
            def label(row):
                return " · ".join(filter(None, (row["name"], row["category"], row["price"], row["description"])))
            add("review", i, j, label(a), label(b))
            continue
        if a["price"] != b["price"]:
            kind, percent = _price(a["price"], b["price"])
            if kind:
                add(kind, i, j, a["price"], b["price"], "price", percent)
        for field, kind in (("name", "renamed"), ("category", "category"), ("description", "description"),
                            ("code", "code"), ("spicy", "spicy"), ("estimate", "estimate")):
            if a[field] == b[field]:
                continue
            if field == "estimate" and not (a["price"] and b["price"]):
                continue
            if field in ("spicy", "estimate"):
                add(kind, i, j, "Yes" if a[field] else "No", "Yes" if b[field] else "No", "name")
            else:
                add(kind, i, j, a[field], b[field], field)
    for j in sorted(additions):
        b = right[j]
        add("added", None, j, "", b["price"] or b["category"])
    return changes


STYLE_FIELDS = {
    "Theme": "theme", "Font": "font", "Columns": "columns", "Compact spacing": "compact",
    "Show prices": "prices", "Show descriptions": "descriptions", "Ornament": "ornament",
    "Paper color": "paper", "Text color": "ink", "Accent color": "accent",
}
BRAND_FIELDS = {
    "Heading font": "heading", "Body font": "body", "Text size": "size",
    "Section size": "sectionSize", "Spacing": "gap", "Alignment": "alignment",
    "Section style": "section", "Column flow": "flow", "Border": "border",
    "Price alignment": "price", "Uppercase": "uppercase", "Dividers": "separators",
    "Bold type": "bold", "Banner title": "bannerText",
}


def _style(doc):
    brand = (doc.get("brand") or {}) if doc.get("theme") == "source" else {}
    result = {label: doc.get(key, True if key in ("prices", "descriptions") else None)
              for label, key in STYLE_FIELDS.items()}
    result["Theme"] = {"forest":"Botanical", "parchment":"Classic", "midnight":"Midnight",
                       "wine":"Garnet", "source":"Original design"}.get(doc.get("theme"), doc.get("theme"))
    result["Page size"] = f"{doc.get('width', 8.5)} × {doc.get('height', 11)} in"
    for label, key in BRAND_FIELDS.items():
        if key in ("heading", "body") and doc.get("font") != "source":
            continue
        if key in brand:
            result[label] = brand[key]
    return {key: "Default" if value in (None, "") else value for key, value in result.items()}


def metadata_changes(old, new, section_positions=None):
    if not old or not new:
        return []
    changes = []
    header = dict(page=1, box=[.04, .02, .92, .20])
    page = dict(page=1, box=[.012, .012, .976, .976])

    def add(kind, label, a, b, area, section=None):
        if a == b:
            return
        def text(value):
            if isinstance(value, bool):
                return "On" if value else "Off"
            return clean(value)
        changes.append(dict(kind=kind, name=label, before=text(a), after=text(b), left=area, right=area,
                            categories=[section, section] if section else []))

    for key in ("restaurant", "title", "address", "phone", "cuisine"):
        add("details", key.capitalize(), old.get(key, ""), new.get(key, ""), header)

    a, b = _style(old), _style(new)
    for key in dict.fromkeys([*a, *b]):
        add("design", key, a.get(key, "Default"), b.get(key, "Default"), page)

    def artwork(doc, key):
        brand = doc.get("brand") or {}
        if doc.get("theme") == "source" and brand.get("show" + key.title(), True):
            return brand.get(key) or ""
        return ""

    for key in ("logo", "banner"):
        first, second = artwork(old, key), artwork(new, key)
        if first != second:
            add("design", key.title(), "Previous image" if first else "None",
                "New image" if second else "None", header)
    sections = [{s["name"]: s for s in doc.get("sectionDetails", [])} for doc in (old, new)]
    for name in dict.fromkeys([*sections[0], *sections[1]]):
        first, second = (items.get(name, {}) for items in sections)
        start = len(changes)
        add("details", name + " · Section note", first.get("note", ""), second.get("note", ""), None, name)
        if first.get("image", "") != second.get("image", ""):
            add("design", name + " · Section photo", "Previous image" if first.get("image") else "None",
                "New image" if second.get("image") else "None", None, name)
        if section_positions:
            for change in changes[start:]:
                change["left"], change["right"] = (side.get(name) for side in section_positions)
    return changes


def _pdf_positions(content, rows):
    """Locate saved dishes in existing text PDFs. Avoid guessing positions for image-only pages."""
    import pypdfium2 as pdfium

    result = [None] * len(rows)
    names = defaultdict(list)
    for index, row in enumerate(rows):
        if row["key"]:
            names[row["key"]].append(index)
    if not names:
        return result

    def box(start, length):
        first, last = offsets[start], offsets[start + length - 1]
        points = []
        for i in range(text.count_rects(first, last - first + 1)):
            left, bottom, right, top = text.get_rect(i)
            points.extend((_position(page, left, top, pdfium.raw), _position(page, right, bottom, pdfium.raw)))
        if not points:
            return None
        xs, ys = zip(*points)
        return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]

    limit = 500_000
    with PDFIUM_LOCK, closing(pdfium.PdfDocument(content)) as pdf:
        for p in range(min(len(pdf), 150)):
            with closing(pdf[p]) as page, closing(page.get_textpage()) as text:
                count = text.count_chars()
                limit -= count
                if limit < 0:
                    break
                raw = "".join(chr(pdfium.raw.FPDFText_GetUnicode(text, i)) for i in range(count))
                offsets, letters = [], []
                for i, ch in enumerate(raw):
                    for c in fold(ch):
                        letters.append(c)
                        offsets.append(i)
                full = "".join(letters)
                occupied = set()
                for name in sorted(names, key=len, reverse=True):
                    start = full.find(name)
                    while start >= 0 and names[name]:
                        end = start + len(name)
                        first, last = offsets[start], offsets[end-1]
                        if (start not in occupied and not (first and raw[first-1].isalnum())
                                and not raw[last+1:last+2].isalpha()):
                            row_index = names[name][0]
                            row = rows[row_index]
                            price = fold(row["price"])
                            desc = row["text"]
                            priced = price and full.startswith(price, end)
                            line = raw[max(0, first-40):first].split("\n")[-1].strip()
                            if not line or priced or (row["code"] and line.endswith(row["code"])) or (
                                    desc and full.startswith(desc, end)):
                                label = box(start, len(name))
                                if label:
                                    pos = dict(page=p+1, row=label, name=label)
                                    if priced:
                                        pos["price"] = box(end, len(price))
                                        end += len(price)
                                    if desc and full.startswith(desc, end):
                                        pos["description"] = box(end, len(desc))
                                    result[row_index] = pos
                                    names[name].pop(0)
                                    occupied.update(range(start, end))
                        start = full.find(name, start + 1)
    return result


def _positions(detail, version, document):
    content, positions = preview_document(detail, version, document)
    return _pdf_positions(content, dishes(detail)) if positions is None else positions


def snapshot(left, right):
    """Bind selections to the original rows, order, labels and Studio revisions."""
    data = [(d["menu"], d["sections"]) for d in (left, right)]
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def change_set(left, right, a=(), b=()):
    old, new = dishes(left), dishes(right)
    changes = content_changes(old, new, a, b)
    styles = [detail["menu"].get("studio") for detail in (left, right)]
    sections = []
    for rows, positions in ((old, a), (new, b)):
        anchors = {}
        for row, pos in zip(rows, positions):
            if pos and pos.get("section"):
                anchors.setdefault(row["category"], dict(page=pos["page"], box=pos["section"]))
        sections.append(anchors)
    changes.extend(metadata_changes(*styles, section_positions=sections))
    # IDs remain stable when the viewer sorts by print position or swaps merge direction.
    for index, change in enumerate(changes):
        change["id"] = index
    return changes


def compare(left, right, versions, documents):
    a = _positions(left, versions[0], documents[0])
    b = _positions(right, versions[1], documents[1])
    changes = change_set(left, right, a, b)

    def order(change):
        return min(((pos["page"], pos["box"][1], pos["box"][0])
                    for pos in (change["left"], change["right"]) if pos), default=(float("inf"),))

    changes.sort(key=order)
    editable = [bool(d["menu"].get("studio")) for d in (left, right)]
    return dict(changes=changes, designAvailable=all(editable), pdfFallback=any(documents),
                snapshot=snapshot(left, right), editable=editable)
