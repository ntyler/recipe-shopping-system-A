"""Review and explicitly approve ingredient repairs in the active workspace."""
from collections import defaultdict
from contextlib import nullcontext
import json
import re

from . import history_workspaces as history, workspace_history as journal
from . import recipe_master_data_service as master, shopping_sections as sections
from . import meal_plan_shopping_service as plans, shopping_list_service as shopping
from .file_lock_service import workspace_write_lock
from .shopping_workspace import key, Changed

_FRAGMENT = re.compile(
    r"(?:boneless|skinless|sliced|chopped|minced|diced|shredded|grated|peeled|ground|fresh|"
    r"cups?|tablespoons?|teaspoons?|tbsps?|tsps?|ounces?|oz|pounds?|lbs?|grams?|kg|ml|pieces?)\.?",
    re.I,
)
_TABLES = ("ingredients", "recipe_ingredients", "recipe_ingredient_option_items", "recipe_ingredient_requirements")
norm = master.normalized_master_name


def _candidate(name, originals):
    """All references must independently agree. A descriptor or a unit is never evidence of a food."""
    from .recipe_extract_service import parse_structured_ingredient_line
    if not _FRAGMENT.fullmatch(name) or not originals:
        return ""
    candidates = []
    for text in originals:
        if not text or re.search(r"\b(?:or|and|alternatively)\b|[;|\n]", text, re.I):
            return ""
        proposed = norm(parse_structured_ingredient_line(text)["ingredient"])
        if (not proposed or len(proposed) > 140 or _FRAGMENT.fullmatch(proposed)
                or not re.search(r"\b" + re.escape(norm(name).strip(".")) + r"\b", norm(text))
                or sections._local(proposed)["confidence"] < .9):
            return ""
        candidates.append(proposed)
    # Singular and plural cuts from the same recipe family can share a name.
    keys = {re.sub(r"\b(breast|thigh|clove|onion|potato|tomato)(?:es|s)$", r"\1", v) for v in candidates}
    return min(candidates, key=len) if len(keys) == 1 else ""


def _records():
    records = {r["id"]: r for r in plans.load_shopping_plans()["lists"]}
    records.setdefault("current", dict(id="current", name="Current shopping list", contributions=[]))
    return records


def _lists(records, items):
    for record in records.values():
        groups = sections._groups(record, items, project=True)
        for uid, row, result, found in sections.resolve(groups.values(), record, explain=True):
            yield record, uid, row, result, found


def _references(db, owner):
    refs = defaultdict(list)
    for row in db.execute("SELECT * FROM recipe_ingredients WHERE user_id=? ORDER BY id", (owner,)):
        refs[row["ingredient_id"]].append(("recipe_ingredients", dict(row)))
    for row in db.execute("""
            SELECT i.*, r.recipe_id, o.requirement_id, o.option_type FROM recipe_ingredient_option_items i
            JOIN recipe_ingredient_options o ON o.id=i.option_id
            JOIN recipe_ingredient_requirements r ON r.id=o.requirement_id
            WHERE r.user_id=? ORDER BY i.id""", (owner,)):
        refs[row["ingredient_id"]].append(("recipe_ingredient_option_items", dict(row)))
    return refs


def _protected(row):
    return bool(row.get("store_section_user_confirmed") or row.get("store_section_source") == "recipe_override")


def _review(db, owner, catalog, *, selected=None):
    allowed = {s["key"] for s in catalog}
    masters = {r["id"]: dict(r) for r in db.execute(
        """SELECT id, name, normalized_name, canonical_ingredient, sort_order, store_section, store_section_user_confirmed,
           store_section_source, store_section_rule, store_section_confidence, store_section_reason, classifier_version
           FROM ingredients WHERE user_id=? ORDER BY normalized_name""", (owner,))}
    refs = _references(db, owner)
    known = {r["normalized_name"]: r["id"] for r in masters.values()}
    for r in db.execute("SELECT normalized_alias, ingredient_id FROM ingredient_aliases WHERE user_id=?", (owner,)):
        known.setdefault(r[0], r[1])
    lists = defaultdict(list)
    for record, uid, row, result, found in _lists(_records(), shopping.load_items()):
        if found.get("id") in masters:
            lists[found["id"]].append(dict(id=record["id"], name=record["name"], key=uid,
                section=row.get("section", ""), protected=result["source"] in ("list", "recipe", "group")
                or record.get("section_modes", {}).get(uid) == "automatic",
                item=row["name"]))
    counts = dict(scanned=len(masters), sections=0, names=0, mismatches=0, duplicates=0,
                  review=0, protected=0)
    issues = {}
    for uid, row in masters.items():
        if selected is not None and uid not in selected:
            continue
        name, current = row["name"], row["store_section"]
        uses = refs[uid]
        locked = _protected(row)
        if locked:
            counts["protected"] += 1
        originals = sorted({r["original_recipe_text"] for _, r in uses})
        suspicious = bool(_FRAGMENT.fullmatch(name))
        candidate = _candidate(name, originals)
        duplicate = known.get(norm(candidate)) if candidate else None
        rule = sections._local(candidate or name)
        generic = current not in allowed or current == "MISC"
        strong = rule["confidence"] >= .99 and rule["section"] != current
        proposed = current if current in allowed else "MISC"
        if not locked and (generic or strong) and rule["confidence"] >= .9:
            proposed = rule["section"]
        mismatch = current in allowed and current != "MISC" and (
            any(not _protected(r) and r["store_section"] != current for _, r in uses)
            or any(not r["protected"] and r["section"] != current for r in lists[uid]))
        if selected is None and not (suspicious or (not locked and (generic or strong)) or mismatch):
            continue
        reason = []
        if suspicious:
            reason.append("The saved name looks like a descriptor or unit.")
            reason.append("Original recipe lines agree." if candidate else "Check the original recipe before renaming.")
        if duplicate:
            reason.append("A matching ingredient already exists. Review the duplicate before merging.")
        if strong and not generic and not locked:
            reason.append("The product conflicts with an unconfirmed section.")
        if proposed != current:
            reason.append(rule["reason"])
        if mismatch:
            reason.append("A linked recipe or list uses a different section.")
        if locked:
            reason.append("The confirmed master section is protected.")
        high = not suspicious and proposed != current and generic and rule["confidence"] >= .9
        counts["sections"] += int(proposed != current)
        counts["names"] += int(bool(candidate and not duplicate))
        counts["mismatches"] += int(mismatch)
        counts["duplicates"] += int(bool(duplicate))
        counts["review"] += int(not high)
        issues[uid] = dict(id=uid, name=name, current=current, section=proposed,
            proposed_name=candidate, duplicate=duplicate, locked=locked, mismatch=mismatch,
            originals=[v for v in originals if v], recipes=sorted({r["recipe_id"] for _, r in uses}),
            lists=lists[uid], reason=" ".join(reason) or "No reliable section match. Choose a section.",
            high=high, confidence=rule["confidence"] if proposed != current else 0,
            source=rule["source"])
    return dict(issues=list(issues.values()), counts=counts, sections=catalog,
                revision=key(masters, refs, known, lists, catalog)), masters, refs


def _update(db, table, row, updates, changes):
    values = {k: v for k, v in updates.items() if row.get(k) != v}
    if not values:
        return
    # A later relink or confirmation must also invalidate an older receipt,
    # even if the selected section text itself is unchanged.
    guard = {k: row[k] for k in ("ingredient_id", "option_id", "normalized_name", "store_section_user_confirmed",
                                 "store_section", "store_section_source")
             if k in row}
    before = {**guard, **{k: row[k] for k in values}}
    changes.append([table, row["id"], before, {**guard, **values}])
    db.execute(f"UPDATE {table} SET " + ",".join(f"{k}=?" for k in values) + " WHERE id=?",
               (*values.values(), row["id"]))


def _metadata(section, primary):
    return dict(store_section=section, store_section_user_confirmed=int(primary),
                store_section_source="manual" if primary else "user_master_data",
                store_section_confidence=1, classifier_version=master.INGREDIENT_STORE_SECTION_CLASSIFIER_VERSION,
                store_section_reason="Confirmed in Ingredient Master Data.", store_section_rule="master.user_exact")


def _repair(db, owner, row, refs, section, new_name, links, changes, *, classification=None):
    previous = {norm(row["name"]), row["normalized_name"]}
    updates = {}
    if section and not (_protected(row) and row["store_section"] == section):
        updates.update(classification or _metadata(section, True))
    if new_name:
        updates.update(name=new_name, normalized_name=norm(new_name), canonical_ingredient=norm(new_name))
    _update(db, "ingredients", row, updates, changes)
    parents = set()
    for table, ref in refs:
        edits = {}
        if section and not _protected(ref) and ref["store_section"] != section:
            edits.update(_metadata(section, False))
            if classification:
                edits.update(store_section_reason="Follows the reviewed ingredient section.",
                             store_section_confidence=classification["store_section_confidence"])
        if new_name:
            if table == "recipe_ingredient_option_items" and ref["option_type"] == "original":
                parents.add(ref["requirement_id"])
            for field in ("raw_name", "normalized_name", "canonical_ingredient", "buy_as", "purchasable_item"):
                if field in ref and (norm(ref[field]) in previous or (not ref[field] and field == "normalized_name")):
                    edits[field] = new_name
            # Drop only the exact suffix misplaced by the old comma parser.
            _, comma, tail = ref["original_recipe_text"].partition(",")
            if comma and norm(tail) == norm(ref["preparation"]) and norm(tail) in norm(new_name):
                edits["preparation"] = ""
        _update(db, table, ref, edits, changes)
    if new_name:
        from .recipe_ingredient_requirement_service import INTERNAL_METADATA_KEY
        for parent in parents:
            req = dict(db.execute("""SELECT id, label, metadata_json FROM recipe_ingredient_requirements
                                    WHERE user_id=? AND id=?""", (owner, parent)).fetchone())
            metadata = json.loads(req["metadata_json"])
            compat = metadata.get(INTERNAL_METADATA_KEY, {})
            if not compat or compat.get("explicit_original_option"):
                continue
            # Once a name changes, legacy readers must use the persisted ID
            # rather than deriving a different requirement ID from the name.
            compat.setdefault("legacy_parent", {}).setdefault("recipe_ingredient_id", None)
            edits = {"metadata_json": json.dumps(metadata, ensure_ascii=False)}
            if norm(req["label"]) in previous:
                edits["label"] = new_name
            _update(db, "recipe_ingredient_requirements", req, edits, changes)
        # Keep native shopping keys stable for checks, purchases, reservations and
        # undo. Never register ambiguous words like "boneless" as global aliases.
        for link in links:
            if norm(link["item"]) in previous:
                _label(db, owner, [link["id"], link["key"], row["id"]], True)
                changes.append(["label", [link["id"], link["key"], row["id"]], {}, {}])


def _label(db, owner, identity, add):
    db.execute("""CREATE TABLE IF NOT EXISTS ingredient_list_labels (
        user_id TEXT NOT NULL, list_id TEXT NOT NULL, item_key TEXT NOT NULL, ingredient_id INTEGER NOT NULL,
        PRIMARY KEY(user_id,list_id,item_key), FOREIGN KEY(ingredient_id) REFERENCES ingredients(id) ON DELETE CASCADE)""")
    if add:
        db.execute("INSERT INTO ingredient_list_labels VALUES(?,?,?,?)", (owner, *identity))
    elif not db.execute("""DELETE FROM ingredient_list_labels
        WHERE user_id=? AND list_id=? AND item_key=? AND ingredient_id=?""", (owner, *identity)).rowcount:
        raise Changed("Shopping item changed since this review.")


def restore(payload, direction):
    owner = master.scoped_recipe_user_id(None)
    undo = direction == "undo"
    with master.existing_recipe_master_connection(user_id=owner, initialize_schema=False) as db:
        if db is None:
            raise Changed("The ingredient database is unavailable.")
        db.execute("BEGIN IMMEDIATE")
        # Section moves append to the destination via SQLite triggers. Restore
        # the reviewed order only if nobody has since reordered either group.
        expected_order, restored_order = payload.get("orders", [{}, {}])
        if undo:
            expected_order, restored_order = restored_order, expected_order
        for section, ids in expected_order.items():
            if master._ingredient_section_order(db, owner, section) != ids:
                raise Changed("Ingredient order changed after this review.")
        for table, uid, old, new in (reversed(payload["repairs"]) if undo else payload["repairs"]):
            if table == "label":
                _label(db, owner, uid, not undo)
                continue
            if table not in _TABLES:
                raise Changed("Unknown record type.")
            expected, replacement = (new, old) if undo else (old, new)
            scope = "user_id=?" if table != "recipe_ingredient_option_items" else """option_id IN (
                SELECT o.id FROM recipe_ingredient_options o JOIN recipe_ingredient_requirements r
                ON r.id=o.requirement_id WHERE r.user_id=?)"""
            current = db.execute(f"SELECT * FROM {table} WHERE id=? AND {scope}", (uid, owner)).fetchone()
            if not current or any(current[k] != v for k, v in expected.items()):
                raise Changed("Ingredient data changed after the review. Refresh before retrying.")
            _update(db, table, dict(current), replacement, [])
        for section, ids in restored_order.items():
            db.executemany("UPDATE ingredients SET sort_order=? WHERE id=? AND user_id=? AND store_section=?",
                           ((pos, uid, owner, section) for pos, uid in enumerate(ids)))
    return {}


def _apply(db, owner, catalog, body, changes):
    review, masters, refs = _review(db, owner, catalog)
    if review["revision"] != body.get("revision"):
        raise Changed("Ingredients or lists changed. Review the current suggestions again.")
    approved = body.get("changes")
    if not isinstance(approved, list) or not approved:
        raise ValueError("Select at least one correction.")
    available = {r["id"]: r for r in review["issues"]}
    names = set()
    for entry in approved:
        if not isinstance(entry, dict) or type(entry.get("id")) is not int:
            raise ValueError("Invalid correction.")
        issue = available.pop(entry["id"], None)
        if not issue or type(entry.get("rename", False)) is not bool:
            raise ValueError("Review each correction once.")
        section = entry.get("section")
        if section not in [s["key"] for s in catalog] or (issue["locked"] and section != issue["current"]):
            raise ValueError("Choose an available section and preserve confirmed assignments.")
        new_name = issue["proposed_name"] if entry.get("rename") else ""
        if entry.get("rename") and (not new_name or issue["duplicate"] or new_name in names):
            raise ValueError("Review the original text or merge the duplicate separately.")
        if new_name:
            names.add(new_name)
        if section == issue["current"] and not issue["mismatch"]:
            section = None
        if not section and not new_name:
            raise ValueError("Choose a new section or explicitly approve a name repair.")
        uid = issue["id"]
        _repair(db, owner, masters[uid], refs[uid], section, new_name, issue["lists"], changes)
    return dict(count=len(approved))


def _item(body, catalog, owner, changes):
    """Resolve by server-owned native list ID. Never accept a master ID from the client."""
    records = _records()
    record = records.get(body.get("list")) if isinstance(body.get("list"), str) else None
    if not record:
        raise ValueError("Choose a shopping list.")
    rows = sections._groups(record, shopping.load_items(), project=True)
    uid = body.get("item")
    if not isinstance(uid, str) or uid not in rows:
        raise Changed("This item changed. Reopen the list.")
    _, row, result, found = next(sections.resolve([rows[uid]], record, explain=True))
    revision = key(record, row, found, result)
    if body["action"] == "item":
        return dict(revision=revision, sections=catalog, name=row.get("display_name") or row["name"],
                    current=row.get("section", ""), result=result, master=found.get("store_section"),
                    automatic=sections._local(row.get("display_name") or row["name"]),
                    mode=record.get("section_modes", {}).get(uid) or ("override" if result["source"] == "list" else "master"))
    if revision != body.get("revision"):
        raise Changed("This item changed. Reopen the list.")
    mode, section = body.get("mode"), body.get("section")
    if mode not in ("master", "automatic", "override", "update"):
        raise ValueError("Select a section source.")
    if mode in ("override", "update") and section not in [s["key"] for s in catalog]:
        raise ValueError("Select an available section.")
    if mode == "update":
        if not found.get("id"):
            raise ValueError("This item is not linked to an ingredient.")
        with master.existing_recipe_master_connection(user_id=owner, initialize_schema=False) as db:
            if db is None:
                raise Changed("The ingredient database is unavailable.")
            db.execute("BEGIN IMMEDIATE")
            ref = db.execute("SELECT * FROM ingredients WHERE user_id=? AND id=?", (owner, found["id"])).fetchone()
            if not ref or any(ref[k] != found[k] for k in ("normalized_name", "store_section", "store_section_user_confirmed")):
                raise Changed("Ingredient changed. Reopen the list.")
            _repair(db, owner, dict(ref), _references(db, owner)[found["id"]], section, "", [], changes)
            if len(json.dumps(changes)) > 507000:
                raise ValueError("This ingredient has too many linked rows for a reversible update.")
        return dict(count=1)
    before = history.read("shopping")
    doc = plans.load_shopping_plans()
    if record["id"] == "current" and not any(r["id"] == "current" for r in doc["lists"]):
        record["checked"] = {}
        doc["lists"].append(record)
    else:
        record = next(r for r in doc["lists"] if r["id"] == record["id"])
    record.setdefault("section_placements", {}).pop(uid, None)
    record.setdefault("section_modes", {}).pop(uid, None)
    if mode == "override":
        record["section_placements"][uid] = section
    else:
        record["section_modes"][uid] = mode
    plans._save(doc)
    history.capture("shopping", "Change store section", before, history.read("shopping"), {})
    return dict(count=1)


def run(body):
    action = body.get("action")
    owner = master.scoped_recipe_user_id(None)
    if action == "selection":
        from . import ingredient_selection
        return ingredient_selection.run(owner, body)
    if action not in ("preview", "apply", "item", "place"):
        raise ValueError("Invalid classification action.")
    changes = []
    writing = action in ("apply", "place")
    with (workspace_write_lock("edit-history", timeout_seconds=5) if writing else nullcontext()), history.lock("shopping"):
        catalog = sections.catalog()
        if action in ("item", "place"):
            result = _item(body, catalog, owner, changes)
        else:
            connection = (master.existing_recipe_master_connection(user_id=owner, initialize_schema=False)
                          if writing else master.existing_recipe_master_read_connection())
            with connection as db:
                if db is None:
                    raise ValueError("No ingredient records to review yet.")
                if not writing:
                    return _review(db, owner, catalog)[0]
                db.execute("BEGIN IMMEDIATE")
                result = _apply(db, owner, catalog, body, changes)
                if len(json.dumps(changes)) > 507000:
                    raise ValueError("Select fewer corrections so the batch can be undone.")
        if changes:
            journal.record("classifications", "ingredients", "Ingredient Master Data",
                           "Review ingredient classifications" if action == "apply" else "Update ingredient section",
                           {"repairs": changes}, bulk=action == "apply")
        return result
