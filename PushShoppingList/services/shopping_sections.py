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


def _masters(entries):
    names, ids = {}, {}
    for start in range(0, len(entries), 300):
        data = master.ingredient_master_records_for_items(entries[start:start+300])
        names.update(data["by_normalized_name"])
        ids.update(data.get("by_id", {}))
    return names, ids


def _suggest(name, row):
    section = row.get("store_section")
    if section and row.get("store_section_user_confirmed"):
        return dict(section=section, source="master", confidence=1,
                    reason="Confirmed in Ingredient Master Data.")
    if section and section != "MISC":
        return dict(section=section, source="master", confidence=0.95,
                    reason="Matched an existing section in Ingredient Master Data.")
    return _local(name)


def classify(names):
    """Resolve exact names and aliases in batches, with no write on lookup."""
    names = list(dict.fromkeys(names))
    found, _ = _masters([dict(name=n) for n in names])
    return {n: _suggest(n, found.get(master.normalized_master_name(n), {})) for n in names}


def _links(record):
    """Only the recipes contributing to this list can override its placement."""
    from collections import defaultdict
    from .recipe_url_service import load_recipe_urls, normalize_recipe_url_key
    links = defaultdict(lambda: (set(), set()))

    def add(name, item):
        ids, overrides = links[totals.key(name)]
        uid = item.get("ingredient_id") or item.get("master_ingredient_id")
        if uid and str(uid).isdigit():
            ids.add(int(uid))
        if item.get("store_section") and (item.get("store_section_user_confirmed")
                                          or item.get("store_section_source") == "recipe_override"):
            overrides.add(item["store_section"])

    for source in record.get("contributions", []):
        for entry in source.get("items", []):
            for component in entry.get("components", []):
                add(entry["name"], component)
    if record.get("id", "current") == "current" and master.recipe_master_db_path().is_file():
        urls = list({normalize_recipe_url_key(url) for url in load_recipe_urls()})
        with master.existing_recipe_master_read_connection() as db:
            if db is not None and master.recipe_master_table_exists(db, "recipe_ingredients"):
                for start in range(0, len(urls), 400):
                    batch = urls[start:start+400]
                    for item in db.execute(f"""
                        SELECT r.ingredient_id, r.store_section, r.store_section_source,
                               r.store_section_user_confirmed, r.buy_as, r.raw_name, m.name
                          FROM recipe_ingredients r JOIN ingredients m
                            ON m.id=r.ingredient_id AND m.user_id=r.user_id
                         WHERE r.user_id=? AND r.recipe_id IN ({','.join('?' for _ in batch)})
                    """, (master.scoped_recipe_user_id(None), *batch)):
                        add(item["buy_as"] or item["raw_name"] or item["name"], dict(item))
    return links


def resolve(rows, record, *, explain=False):
    """Resolve each native row independently. Never coalesce its sources or totals."""
    from .shopping_estimates import quantity_key
    if not rows:
        return
    links = _links(record)
    pending, entries = [], []
    for row in rows:
        if row.get("id") and not row.get("sources"):
            continue
        name = row.get("display_name") or row["name"]
        ids, overrides = links.get(totals.key(row["name"]), (set(), set()))
        uid = next(iter(ids)) if len(ids) == 1 else None
        entries.append(dict(name=name, ingredient_id=uid))
        pending.append((row, name, uid, overrides))
    names, masters = _masters(entries)
    modes = record.get("section_modes", {})
    for row, name, uid, overrides in pending:
        found = masters.get(uid) or names.get(master.normalized_master_name(name), {})
        target = dict(row, ids=[row["id"]]) if row.get("id") else row
        key = quantity_key(target, record.get("id", "current"))
        mode = modes.get(key)
        if row.get("section_confirmed") and not mode:
            result = dict(section=row.get("section") or "MISC", source="list", confidence=1, reason="Set for this shopping list.")
        elif len(overrides) == 1:
            result = dict(section=next(iter(overrides)), source="recipe", confidence=1,
                          reason="Explicit section for this recipe.")
        elif len(overrides) > 1 or len(row.get("members", [])) > 1:
            result = dict(section=row.get("section") or "MISC", source="group", confidence=0,
                          reason="Several sources need review. Check the individual recipes.")
        elif mode == "automatic":
            result = _local(name)
        elif explain or found or mode or (not row.get("section") and record.get("id", "current") != "current"):
            result = _suggest(name, found)
        else:
            continue
        yield key, row, result, found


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


def approved_labels(list_id):
    """Old list identity -> confirmed master ID and current display name, for this list only."""
    with master.existing_recipe_master_read_connection() as db:
        if db is None or not master.recipe_master_table_exists(db, "ingredient_list_labels"):
            return {}
        return {r[0]: (str(r[1]), r[2]) for r in db.execute("""
            SELECT l.item_key, m.id, m.name FROM ingredient_list_labels l JOIN ingredients m
            ON l.ingredient_id=m.id AND m.user_id=l.user_id WHERE l.user_id=? AND l.list_id=?""",
            (master.scoped_recipe_user_id(None), list_id))}


def decorate(rows, record, *, project=True):
    """Attach display-only metadata by native identity, including quantity-free list views."""
    from .shopping_estimates import quantity_key
    manual = {}
    for contribution in record.get("contributions", []):
        if contribution.get("added_by_user"):
            for item in contribution["items"]:
                manual.setdefault(totals.key(item["name"]), []).append(item)
    overrides = record.get("section_placements", {})
    list_id = record.get("id", "current")
    approved = approved_labels(list_id)
    if record.get("preferred_stores"):
        from .store_settings_service import load_store_settings
        stores = load_store_settings(include_credentials=False)["stores"]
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
        if overrides or record.get("section_modes") or approved or record.get("preferred_stores"):
            target = dict(row, ids=[row["id"]]) if row.get("id") else row
            key = quantity_key(target, list_id)
            if key in record.get("preferred_stores", {}):
                row["store"] = record["preferred_stores"][key]
                row["preferred_store_label"] = stores.get(row["store"], {}).get("label") or row["store"]
            if key in approved:
                row["display_name"] = approved[key][1]
                row["master_ids"] = [approved[key][0]]
            placement = overrides.get(key)
            if placement:
                row.update(section=placement, section_confirmed=True)
            elif record.get("section_modes", {}).get(key):
                row.pop("section_confirmed", None)
    regroup = False
    if project:
        for key, row, result, found in resolve(rows, record):
            if result["source"] in ("list", "group"):
                continue
            # An unconfirmed legacy conflict requires review. Keep a specific
            # saved heading until the user confirms the correction.
            if (result["source"] == "recipe" or record.get("section_modes", {}).get(key)
                    or not row.get("section") and result["confidence"] >= .9
                    or result["source"] == "master" and (found.get("store_section_user_confirmed")
                        or (row.get("section") or "").upper() in ("", "MISC", "ADDED BY YOU"))):
                if row.get("section") != result["section"]:
                    row["section"] = result["section"]
                    regroup = True
    if regroup or overrides or (manual and record.get("id") != "current" and any(not r.get("id") for r in rows)):
        order = {s["key"].casefold(): i for i, s in enumerate(catalog())}
        # Group saved-list rows too, keeping packages first and retaining the
        # original sequence within each section (including custom headings).
        for row in rows:
            order.setdefault(row.get("section", "").casefold(), len(order))
        rows.sort(key=lambda row: -1 if row.get("id") and not row.get("sources") else order[row.get("section", "").casefold()])


def _groups(record, items, *, project=False):
    from . import shopping_workspace as workspace
    from .shopping_estimates import quantity_key
    if record["id"] == "current":
        rows = list(workspace.current_rows(items, list(record.get("packages", {}).values())))
    else:
        sources = record["contributions"]
        rows = totals.saved_groups(workspace.plans._aggregate(sources), sources, include_amounts=False)
    decorate(rows, record, project=project)
    return {quantity_key(row, record["id"]): row for row in rows if not row.get("id")}


def review(record, items):
    rows = _groups(record, items)
    sections = catalog()
    labels = {s["key"].casefold(): s["key"] for s in sections}
    labels.update({s["label"].casefold(): s["key"] for s in sections})
    moves = []
    skipped = len(record.get("packages", {}))
    confirmed = 0
    for uid, row, result, found in resolve(rows.values(), record, explain=True):
        if result["source"] in ("list", "recipe"):
            confirmed += 1
            continue
        name = row.get("display_name", row["name"])
        if result["source"] == "master" and not found.get("store_section_user_confirmed"):
            rule = _local(name)
            if rule["confidence"] >= .99 and result["section"] != rule["section"]:
                result = dict(rule, confidence=.75, reason=rule["reason"] + " Conflicts with unconfirmed master data.")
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
    place_groups(record, items, targets, plan["sections"])


def place_groups(record, items, targets, sections):
    if record["id"] == "current":
        groups = _groups(record, items)
        by_name = {totals.key(name): dest for uid, dest in targets.items()
                   for name in groups[uid].get("members", [groups[uid]["name"]])}
        # Move only selected native lines. Avoid sorting unrelated sections,
        # merging duplicate names or moving package labels under a new heading.
        from .shopping_workspace import package_line
        packages = {package_line(p) for p in record.get("packages", {}).values()}
        rank = {s["key"].casefold(): i for i, s in enumerate(sections)}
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
    for uid in targets:
        record.get("section_modes", {}).pop(uid, None)

