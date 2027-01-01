"""Selection tools for the signed-in user's ingredient registry."""
from collections import defaultdict
from contextlib import nullcontext
import json

from . import ingredient_classifications as review
from . import ingredient_duplicate_review_service as duplicates
from . import recipe_master_data_service as master
from .file_lock_service import workspace_write_lock
from .shopping_workspace import Changed, key


def _ids(raw, available):
    if (not isinstance(raw, list) or not raw or any(type(i) is not int for i in raw)
            or len(set(raw)) != len(raw)):
        raise ValueError("Choose each ingredient once.")
    if not set(raw) <= available:
        raise Changed("Some ingredients are unavailable. Refresh your selection.")
    return set(raw)


def _registry(db, owner):
    rows = {r["id"]: dict(r, aliases=[]) for r in db.execute("""
        SELECT id, name, normalized_name, store_section, store_section_user_confirmed,
               store_section_source, store_section_confidence, image_url, image_path
        FROM ingredients WHERE user_id=? ORDER BY normalized_name, id""", (owner,))}
    for alias, uid in db.execute("SELECT normalized_alias, ingredient_id FROM ingredient_aliases WHERE user_id=?", (owner,)):
        if uid in rows:
            rows[uid]["aliases"].append(alias)
    return rows


def _usage(db, owner, rows):
    # Match both sides of the registry's Used In column, including Buy As aliases.
    names = defaultdict(set)
    for uid, row in rows.items():
        for name in [row["normalized_name"], *row["aliases"]]:
            if name:
                names[name].add(uid)
    uses = defaultdict(lambda: defaultdict(set))
    for uid, recipe, buy in db.execute("""
            SELECT ingredient_id, recipe_id, LOWER(TRIM(buy_as)) FROM recipe_ingredients
            WHERE user_id=?""", (owner,)):
        if uid in rows:
            uses[uid][recipe].add("Ingredient")
        for match in names.get(buy, ()):
            uses[match][recipe].add("Buy As")
    return uses


def _recipes(db, owner, rows):
    uses = _usage(db, owner, rows)
    metadata = master.recipe_reference_metadata(owner)
    recipes = defaultdict(list)
    for uid, matches in uses.items():
        for recipe, roles in matches.items():
            recipes[recipe].append(dict(name=rows[uid]["name"], roles=sorted(roles)))
    usage = []
    for recipe, items in recipes.items():
        entry = metadata.get(recipe)
        entry = entry if isinstance(entry, dict) else {}
        usage.append(dict(name=master.recipe_reference_title(recipe, entry),
                          url=master.clean_text(entry.get("url")) or recipe, items=items))
    return dict(usage=sorted(usage, key=lambda r: r["name"].casefold()),
                unused=[r["name"] for uid, r in rows.items() if uid not in uses])


def _pending(db, owner, rows):
    for left, right, reason in db.execute("""
            SELECT left_ingredient_id, right_ingredient_id, reason FROM ingredient_duplicate_reviews
            WHERE user_id=? AND status='pending' ORDER BY id""", (owner,)):
        if left in rows and right in rows:
            yield left, right, reason


def _pairs(db, owner, rows, selected):
    pairs = {(a, b): reason for a, b, reason in _pending(db, owner, rows) if a in selected or b in selected}
    # Preview only. Running the maintenance scan would replace the entire queue and call AI.
    local = len(selected) <= duplicates.MAX_SCAN_RECORDS
    if local:
        excluded = duplicates._manual_decision_pairs(db, owner)
        for pair in duplicates.candidate_ingredient_pairs([r for i, r in rows.items() if i in selected], excluded):
            pairs.setdefault((pair["left"]["id"], pair["right"]["id"]), pair["reason"])
    return dict(pairs=[dict(left=rows[a]["name"], right=rows[b]["name"], reason=reason,
                            left_id=a, right_id=b) for (a, b), reason in pairs.items()],
                local=local, limit=duplicates.MAX_SCAN_RECORDS, top=duplicates.MAX_AI_CANDIDATES)


def _choices(db, owner, rows, catalog, body):
    search, section = body.get("search", ""), body.get("section", "")
    if not isinstance(search, str) or section not in ["", *(s["key"] for s in catalog)]:
        raise ValueError("Invalid ingredient filters.")
    where, params = master.master_record_filters("ingredients", owner, search, store_section=section)
    filtered = [r[0] for r in db.execute("SELECT m.id FROM ingredients m WHERE " + " AND ".join(where), params)]
    if body.get("record"):
        filtered = [i for i in filtered if str(i) == body["record"]]
    used = _usage(db, owner, rows)
    pending = {i for a, b, _ in _pending(db, owner, rows) for i in (a, b)}
    return dict(all=list(rows), filtered=filtered, sections=catalog,
                groups=dict(
                    misc=[i for i, r in rows.items() if r["store_section"] in ("", "MISC", None)],
                    missing=[i for i, r in rows.items() if not (r["image_url"] or r["image_path"])],
                    aliases=[i for i, r in rows.items() if not r["aliases"]],
                    unused=[i for i in rows if i not in used],
                    used=list(used), duplicates=sorted(pending),
                    suspicious=[i for i, r in rows.items() if review._FRAGMENT.fullmatch(r["name"])],
                    unconfirmed=[i for i, r in rows.items() if not review._protected(r)],
                    low=[i for i, r in rows.items() if not review._protected(r)
                         and (r["store_section_confidence"] or 0) < .9]),
                bySection={s["key"]: [i for i, r in rows.items() if r["store_section"] == s["key"]]
                           for s in catalog})


def _preview(db, owner, catalog, body, selected):
    mode = body.get("mode")
    target = body.get("section")
    allowed = {s["key"] for s in catalog}
    if mode not in ("manual", "automatic") or (mode == "manual" and
            (not isinstance(target, str) or target not in allowed)):
        raise ValueError("Select an available store section.")
    data, masters, refs = review._review(db, owner, catalog, selected=selected)
    proposals = {}
    for item in data["issues"]:
        uid = item["id"]
        current = item["current"]
        locked = item["locked"]
        proposed = target if mode == "manual" else item["section"]
        eligible = proposed in allowed and proposed != current and (
            mode == "manual" or (not locked and item["confidence"] >= .9 and proposed != "MISC"))
        if mode == "manual":
            reason = "Replaces a confirmed section." if locked and eligible else ""
        else:
            reason = "Confirmed section protected." if locked else item["reason"]
        if proposed == current and not locked and (mode == "manual" or current != "MISC"):
            reason = "Already in this section."
        links = item["lists"]
        proposals[uid] = dict(
            id=uid, name=item["name"], current=current, section=proposed, eligible=eligible,
            checked=eligible and (not locked if mode == "manual" else item["high"]),
            locked=locked, confidence=item["confidence"], source=item["source"], reason=reason,
            recipes=sorted({r["recipe_id"] for _, r in refs[uid]
                            if not review._protected(r) and r["store_section"] != proposed}),
            lists=sorted({r["id"] for r in links if not r["protected"]}),
            protected=sum(review._protected(r) for _, r in refs[uid])+sum(r["protected"] for r in links))
    revision = key(owner, data["revision"], mode, target, proposals)
    return dict(rows=list(proposals.values()), revision=revision, sections=catalog), masters, refs


def _apply(db, owner, body, data, masters, refs):
    if body.get("revision") != data["revision"]:
        raise Changed("The ingredients, sections or lists changed. Review this selection again.")
    approved = _ids(body.get("approved"), {r["id"] for r in data["rows"] if r["eligible"]})
    chosen = [r for r in data["rows"] if r["id"] in approved]
    if any(r["locked"] for r in chosen) and body.get("replaceConfirmed") is not True:
        raise ValueError("Confirm replacing the selected manual assignments.")
    affected = {section for r in chosen for section in (r["current"], r["section"])}
    before = {s: master._ingredient_section_order(db, owner, s) for s in affected}
    changes = []
    for row in chosen:
        uid = row["id"]
        metadata = None
        if body["mode"] == "automatic":
            metadata = dict(review._metadata(row["section"], True), store_section_user_confirmed=0,
                            store_section_source=row["source"], store_section_confidence=row["confidence"],
                            store_section_rule="classification.local", store_section_reason=row["reason"])
        review._repair(db, owner, masters[uid], refs[uid], row["section"], "", [], changes,
                       classification=metadata)
    after = {s: master._ingredient_section_order(db, owner, s) for s in affected}
    payload = dict(repairs=changes, orders=[before, after])
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(serialized) > 512000 or ";base64," in serialized:
        raise ValueError("Select fewer ingredients so the update can be undone.")
    return dict(count=len(chosen), skipped=len(data["rows"])-len(chosen)), payload


def run(owner, body):
    operation = body.get("operation")
    if body.get("owner") != owner or body.get("scope") != "mine":
        raise ValueError("Select ingredients in your own workspace.")
    if operation not in ("choices", "usage", "duplicates", "review", "apply"):
        raise ValueError("Unknown ingredient action.")
    writing = operation == "apply"
    with (workspace_write_lock("edit-history", timeout_seconds=5) if writing else nullcontext()), (
            review.history.lock("shopping") if operation in ("review", "apply") else nullcontext()):
        connection = (master.existing_recipe_master_connection(user_id=owner, initialize_schema=False)
                      if writing else master.existing_recipe_master_read_connection())
        with connection as db:
            if db is None:
                raise ValueError("No ingredient records available.")
            db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            rows = _registry(db, owner)
            if operation == "choices":
                return _choices(db, owner, rows, review.sections.catalog(), body)
            selected = _ids(body.get("ids"), rows.keys())
            if operation == "usage":
                return _recipes(db, owner, {i: r for i, r in rows.items() if i in selected})
            if operation == "duplicates":
                return _pairs(db, owner, rows, selected)
            data, masters, refs = _preview(db, owner, review.sections.catalog(), body, selected)
            if not writing:
                return data
            result, payload = _apply(db, owner, body, data, masters, refs)
        verb = "Auto-classify" if body["mode"] == "automatic" else "Change store section for"
        count = result["count"]
        review.journal.record("classifications", "ingredients", "Ingredient Master Data",
                              f"{verb} {count} ingredient{'s' if count != 1 else ''}", payload, bulk=True)
        return result
