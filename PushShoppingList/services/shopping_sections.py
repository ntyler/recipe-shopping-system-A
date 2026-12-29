"""Shopping-only store placement. Never write ingredient masters or recalculate demand."""
import re

from . import recipe_master_data_service as master
from . import shopping_totals as totals
from .shopping_list_service import is_section_header


def catalog():
    """Use the account's section names, icons and order without initializing its database."""
    definitions = {row["section_key"]: row for row in master.default_ingredient_store_section_details()}
    with master.existing_recipe_master_read_connection() as connection:
        if connection is not None and master.recipe_master_table_exists(connection, "ingredient_store_sections"):
            for row in connection.execute(
                "SELECT section_key, display_name, icon, sort_order FROM ingredient_store_sections WHERE user_id = ?",
                (master.scoped_recipe_user_id(None),),
            ):
                definitions[row["section_key"]] = dict(row)
    return [dict(key=r["section_key"], label=r["display_name"], icon=r["icon"])
            for r in sorted(definitions.values(), key=lambda r: (r["sort_order"], r["display_name"]))]


# A few shopping terms the recipe classifier doesn't cover. Match whole names
# here so "strawberry jam" and "apple cider vinegar" aren't treated as fruit.
_SHOPPING_TERMS = {
    "PRODUCE": ("apple", "apples", "strawberry", "strawberries", "banana", "bananas",
                "orange", "oranges", "blueberries", "raspberries", "eggplant", "fresh thyme"),
    "HOUSEHOLD": ("dish soap", "toilet paper", "paper towel", "paper towels", "laundry detergent",
                  "trash bags", "dishwasher detergent", "tissues"),
    "BEVERAGES": ("soda water", "sparkling water", "bottled water"),
    "MEAT & SEAFOOD": ("steak", "sirloin steak", "squid", "squid rings", "sea bass fillets", "whole red snapper"),
}
_SHOPPING_EXACT = {term: key for key, terms in _SHOPPING_TERMS.items() for term in terms}


def _local(name):
    from .recipe_extract_service import INGREDIENT_STORE_SECTIONS, classify_store_section
    text = totals.key(name)
    result = master.classify_ingredient_store_section_result(text, log_result=False)
    if result["store_section_source"] == "fallback" and totals.identity(text) != text:
        result = master.classify_ingredient_store_section_result(totals.identity(text), log_result=False)
    # The ingredient rules match produce and grains before oils. The final
    # product in "avocado oil" or "rice vinegar" determines its aisle.
    if re.search(r"\b(?:oil|vinegar)s?$", text):
        return dict(section="OILS & VINEGARS", source="deterministic_rule", confidence=0.99,
                    reason="Matched an oil or vinegar.")
    if result["store_section_source"] != "fallback":
        return dict(section=result["store_section"], source=result["store_section_source"],
                    confidence=result["store_section_confidence"], reason=result["store_section_reason"])
    if text in _SHOPPING_EXACT:
        return dict(section=_SHOPPING_EXACT[text], source="deterministic_rule", confidence=0.95,
                    reason="Matched a shopping item.")
    # The legacy sorter can also return substring matches, e.g. oil in foil.
    # Keep only whole-word matches, with review required for bulk moves.
    fallback = classify_store_section(text)
    if fallback != "MISC" and not any(
        key == fallback and re.search(r"\b"+re.escape(word)+r"s?\b", text)
        for word, key in INGREDIENT_STORE_SECTIONS.items()
    ):
        fallback = "MISC"
    return dict(section=fallback, source="fallback", confidence=0,
                reason="Check this section. No exact match was found.")


def classify(names):
    """Resolve one batch, with confirmed exact names/aliases ahead of local rules."""
    names = list(dict.fromkeys(names))
    found = {}
    for start in range(0, len(names), 350):
        batch = [dict(name=name) for name in names[start:start+350]]
        found.update(master.ingredient_master_records_for_items(batch)["by_normalized_name"])
    result = {}
    for name in names:
        row = found.get(master.normalized_master_name(name), {})
        if row.get("store_section_user_confirmed") and row.get("store_section"):
            result[name] = dict(section=row["store_section"], source="master", confidence=1,
                                reason="Confirmed in Ingredient Master Data")
            continue
        result[name] = _local(name)
    return result


def automatic(request):
    """Older clients passed generic placeholders even when no section was chosen."""
    section = str(request.get("section", "")).strip().casefold()
    return (not section or request.get("placement") == "automatic"
            or (request.get("placement") is None and section in {"misc", "added by you"}))


def place(entry, request, suggested):
    """Recheck an automatic suggestion at commit. Explicit list headings can be custom."""
    from .shopping_workspace import Changed
    mode = request.get("placement")
    if mode not in (None, "automatic", "manual"):
        raise ValueError("Choose a valid section assignment.")
    if automatic(request):
        if mode == "automatic" and request.get("section", "").strip() and entry["section"] != suggested["section"]:
            raise Changed("A suggested section changed. Review the item again.")
        entry.update(section=suggested["section"], section_source=suggested["source"])
    else:
        entry["section_source"] = "manual"


def extra_labels(record, names):
    """Recognize generated duplicate keys without renaming arbitrary parentheticals."""
    names = set(names)
    bases = {totals.identity(name) for name in names}
    labels = {}
    for source in record.get("contributions", []):
        if not source.get("added_by_user"):
            continue
        for item in source["items"]:
            if item.get("display_name") and item.get("extra_number"):
                labels[item["name"]] = dict(display_name=item["display_name"], extra_number=item["extra_number"])
                continue
            # The old editor assigned a fresh UUID to both the contribution
            # and its one standalone item. Modern literal names have a section_source.
            if ("section_source" in item or source.get("recipe_name") != "Added by you"
                    or source.get("recipe_url") or len(source["items"]) != 1
                    or item.get("id") != source.get("id") or not re.fullmatch(r"[0-9a-f]{32}", item.get("id") or "")):
                continue
            match = re.fullmatch(r"(.+) \(extra(?: ([2-9]|[1-9]\d+))?\)", item["name"])
            if match and totals.identity(match[1]) in bases:
                labels[item["name"]] = dict(display_name=match[1], extra_number=int(match[2] or 1))
    return labels


def decorate(rows, record):
    """Attach display-only metadata by native identity, including quantity-free list views."""
    from .shopping_estimates import quantity_key
    manual = {}
    for contribution in record.get("contributions", []):
        if contribution.get("added_by_user"):
            for item in contribution["items"]:
                manual.setdefault(totals.key(item["name"]), []).append(item)
    overrides = record.get("section_placements", {})
    labels = extra_labels(record, (r["name"] for r in rows if not r.get("id") or r.get("sources"))) if manual else {}
    for row in rows:
        if row.get("id") and not row.get("sources"):
            continue
        entries = [item for name in row.get("members") or [row["name"]]
                   for item in manual.get(totals.key(name), [])]
        if entries:
            row["manual_added"] = True
            if len(row.get("members", [])) > 1:
                row["manual_members"] = [name for name in row["members"] if totals.key(name) in manual]
            if any(item.get("section_source") == "manual" for item in entries):
                row["section_confirmed"] = True
            if row["name"] in labels:
                row.update(labels[row["name"]])
        if overrides and not row.get("id"):
            placement = overrides.get(quantity_key(row, record["id"]))
            if placement:
                row.update(section=placement, section_confirmed=True)
    if (manual or overrides) and record.get("id") != "current" and any(not r.get("id") for r in rows):
        order = {s["key"].casefold(): i for i, s in enumerate(catalog())}
        # Group saved-list rows too, keeping packages first and retaining the
        # original sequence within each section (including custom headings).
        for row in rows:
            order.setdefault(row.get("section", "").casefold(), len(order))
        rows.sort(key=lambda row: -1 if row.get("id") else order[row.get("section", "").casefold()])


def _groups(record, items):
    from . import shopping_workspace as workspace
    from .shopping_estimates import quantity_key
    if record["id"] == "current":
        rows = list(workspace.current_rows(items, list(record.get("packages", {}).values())))
    else:
        sources = record["contributions"]
        rows = totals.saved_groups(workspace.plans._aggregate(sources), sources, include_amounts=False)
    decorate(rows, record)
    return {quantity_key(row, record["id"]): row for row in rows if not row.get("id")}


def review(record, items):
    rows = _groups(record, items)
    sections = catalog()
    labels = {s["key"].casefold(): s["key"] for s in sections}
    labels.update({s["label"].casefold(): s["key"] for s in sections})
    suggestions = classify(r.get("display_name", r["name"]) for r in rows.values() if not r.get("section_confirmed"))
    moves = []
    skipped = len(record.get("packages", {}))
    confirmed = 0
    for uid, row in rows.items():
        if row.get("section_confirmed"):
            confirmed += 1
            continue
        name = row.get("display_name", row["name"])
        result = suggestions[name]
        old = row.get("section") or ""
        destination = result["section"]
        if destination == "MISC" and result["source"] == "fallback":
            continue
        if labels.get(old.casefold(), old) == destination:
            continue
        if len(row.get("members", [])) > 1 or len(row.get("ids", [])) > 1:
            skipped += 1
            continue
        moves.append(dict(id=uid, name=name, current=old, manual_added=row.get("manual_added", False),
                          selected=result["confidence"] >= 0.9 and destination != "MISC", **result))
    return dict(moves=moves, sections=sections, skipped=skipped, confirmed=confirmed,
                total=len(rows)+len(record.get("packages", {})))


def apply(record, items, requested):
    """Validate every move before changing anything. Keep contribution snapshots intact."""
    if not isinstance(requested, list) or not requested:
        raise ValueError("Select items to move.")
    plan = review(record, items)
    allowed = {s["key"] for s in plan["sections"]}
    pending = {m["id"]: m for m in plan["moves"]}
    targets = {}
    for change in requested:
        if not isinstance(change, dict) or not isinstance(change.get("id"), str):
            raise ValueError("Invalid section move.")
        move = pending.pop(change["id"], None)
        dest = change.get("section")
        if (not move or not isinstance(dest, str) or dest not in allowed
                or dest.casefold() == move["current"].casefold()
                or change.get("suggested") != move["section"]):
            raise ValueError("Review the suggested sections again.")
        targets[move["id"]] = dest
    if record["id"] == "current":
        groups = _groups(record, items)
        by_name = {totals.key(groups[uid]["name"]): dest for uid, dest in targets.items()}
        # Move only selected native lines. Avoid sorting unrelated sections,
        # merging duplicate names or moving package labels under a new heading.
        from .shopping_workspace import package_line
        packages = {package_line(p) for p in record.get("packages", {}).values()}
        rank = {s["key"].casefold(): i for i, s in enumerate(plan["sections"])}
        blocks, additions = [("", [])], {}
        for line in items:
            if is_section_header(line):
                blocks.append((line, []))
            elif line not in packages and (dest := by_name.get(totals.key(line))):
                additions.setdefault(dest, []).append(line)
            else:
                blocks[-1][1].append(line)
        for dest, lines in additions.items():
            key = dest.casefold()
            for header, members in blocks:
                if header.strip("= ").casefold() == key:
                    members.extend(lines)
                    break
            else:
                index = next((i for i, (header, _) in enumerate(blocks)
                              if rank.get(header.strip("= ").casefold(), -1) > rank[key]), len(blocks))
                blocks.insert(index, (f"=== {dest} ===", lines))
        items[:] = [line for header, lines in blocks if lines for line in [header, *lines] if line]
    record.setdefault("section_placements", {}).update(targets)

