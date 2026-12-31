"""Reviewed Personal Profiles changes. The browser never supplies history deltas."""
from copy import deepcopy
from hashlib import sha256
import json

from . import ingredient_assessment_jobs as assessments, workspace_history as journal
from .meal_plan_shopping_service import list_shopping_plans
from .personal_profiles import (EVERYONE, OWNER, Household, ProfileError, _terms, check,
                                family, profiles, workspace_write_lock)

ACTIONS = {"select": "Shopping for", "pin": "Pin to shopping list", "share": "Share rules",
           "copy": "Copy rules", "archive": "Archive profiles", "restore": "Restore profiles"}


def _stamp(h):
    # Check for intervening edits without recording names, rules or health data in history.
    # Ignore generated revisions so consecutive undos and redos can still match.
    docs = {pid: {**doc, "_dietary": {k: v for k, v in doc["_dietary"].items() if k != "revision"}}
            for pid, doc in h.docs.items()}
    roster = {pid: (p["name"], p["archived"]) for pid, p in h.people.items()}
    encoded = json.dumps([{**h.state, "members": docs}, roster], sort_keys=True)
    return sha256(encoded.encode()).hexdigest()


def _commit(h, changes):
    if not changes:
        h.persist()
        return
    before = family.load_meal_plan()
    family.update_meal_plan_members_bulk("archived", changes)
    try:
        h.persist()
    except Exception:
        family.save_meal_plan(before)
        raise


def _describe(h, ids):
    return "Entire Household" if ids == [EVERYONE] else h.names(ids)


def _spread(h, body, targets, result, receipt):
    owner = body.get("owner")
    check(isinstance(owner, str) and owner in h.active, "Choose an active rule owner.")
    ids = profiles.id_list(body.get("rules"))
    rows = [r for r in h.records() if r["owner"] == owner and r["id"] in ids]
    check(rows and len(rows) == len(ids), "Choose saved rules from this person.")
    copying = body["operation"] == "copy"
    receipt["owner"] = owner
    if copying:
        receipt["new_docs"] = [pid for pid in targets if pid not in h.docs]
    else:
        receipt["new_owner"] = owner not in h.state["shares"]
    result.update(source=owner, rules=ids, owner=h.names([owner]))
    result["message"] = ("Independent copies are always active. Later edits stay separate." if copying else
                         "Shared rules follow the owner's edits and active status. Existing recipients stay linked.")
    result["message"] += " Health details and private notes stay with the owner."
    affected = set()
    existing = {(pid, r["category"], _terms(r)) for r in h.records()
                for pid in [r["owner"], *r["recipients"]] if pid in targets}
    for row in rows:
        rid = row["id"]
        added, duplicates = [], []
        for pid in targets:
            key = pid, row["category"], _terms(row)
            if key in existing:
                duplicates.append(pid)
                continue
            if copying:
                receipt["copies"].append([pid, rid, h.append_copy(row, pid)])
            added.append(pid)
            existing.add(key)
        if added and not copying:
            # Assign in the individual editor replaces the entire audience. Here we
            # add recipients independently for every rule, including archived links.
            shares = h.state["shares"].setdefault(owner, {})
            old = shares.get(rid)
            if row["everyone"]:
                new = {"to": [EVERYONE], "except": [p for p in row["excluded"] if p not in added]}
            else:
                new = {"to": row["recipients"] + added}
            receipt["shares"][rid] = [old, new]
            shares[rid] = new
        affected.update(added)
        if duplicates:
            result["skipped"].append(f'{h.names(duplicates)} · Already assigned or matching {row["label"]}')
        if added:
            status = " (inactive)" if not copying and not row["active"] else ""
            result["details"].append(f'{row["label"]}{status} → {h.names(added)}')
    return [pid for pid in targets if pid in affected]


def apply_batch(h, body):
    op, ids = body.get("operation"), body.get("people")
    check(isinstance(op, str) and op in ACTIONS, "Choose a profile action.")
    check(isinstance(ids, list) and ids and all(isinstance(i, str) and i in h.people for i in ids)
          and len(set(ids)) == len(ids), "Select each profile once from this household.")
    result = dict(operation=op, title=ACTIONS[op], people=ids, selected=h.names(ids),
                  skipped=[], details=[], message="")
    targets = []
    for pid in ids:
        reason = ""
        if op in ("archive", "restore") and pid == OWNER:
            reason = "Protected profile"
        elif h.people[pid]["archived"] != (op == "restore"):
            reason = "Already active" if op == "restore" else "Archived"
        elif op in ("share", "copy") and pid == body.get("owner"):
            reason = "Rule owner"
        if reason:
            result["skipped"].append(f"{h.names([pid])} · {reason}")
        else:
            targets.append(pid)
    check(targets, "No eligible profiles for this action.")
    receipt = dict(before=_stamp(h), operation=op, changes=[], copies=[], shares={})
    if op in ("share", "copy"):
        targets = _spread(h, body, targets, result, receipt)
    elif op == "pin":
        lid = body.get("list")
        name = next((p["name"] for p in list_shopping_plans() if p["id"] == lid), None)
        check(name, "Choose an existing shopping list.")
        result["list"] = lid
        prev = h.state["lists"].get(lid)
        result["message"] = f"{name} will use these profiles independently of Shopping for. Other lists stay unchanged."
        result["details"].append("Previously · " + (_describe(h, prev) if prev else "Follows Shopping for"))
        receipt["pin"] = [lid, prev, targets]
        h.state["lists"][lid] = targets
    elif op == "select":
        result["message"] = "Use these profiles for food checks across the app. Pinned lists keep their own assignments."
        result["details"].append("Previously · " + _describe(h, h.selection))
        rules = h.merged(targets)
        result["details"].append(f"{len(rules)} active rule{'s' if len(rules) != 1 else ''}")
        result["details"].extend(f'{r["category"].title()} · {r["label"]}' for r in rules)
        h.state["selection"] = targets
    else:
        archive = op == "archive"
        result["message"] = ("This also updates Family Members. Saved rules, shared assignments, "
                             "portions and meal history are retained.")
        for pid in targets:
            receipt["changes"].append(dict(id=pid, expected=not archive, value=archive))
            h.people[pid]["archived"] = archive
        if archive:
            h.state["selection"] = [p for p in h.selection if p not in targets] or [OWNER]
        result["details"].append("Shopping for · " + _describe(h, h.selection) + " → " +
                                 _describe(h, h.state["selection"]))
        if h.state["lists"]:
            for plan in list_shopping_plans():
                pin = h.state["lists"].get(plan["id"], [])
                if pin == [EVERYONE] or set(targets).intersection(pin):
                    result["details"].append(f'{plan["name"]} · Stays pinned to {_describe(h, pin)}')
    receipt["after"] = _stamp(h)
    if h.selection != h.state["selection"]:
        receipt["selection"] = [h.selection, h.state["selection"]]
    result.update(affected=h.names(targets), changed=receipt["before"] != receipt["after"],
                  count=len(targets), targets=targets)
    if "confirm" not in body:
        return {"preview": result}
    if body["confirm"] != result:
        raise ProfileError("The affected profiles changed. Preview again.", 409)
    check(result["changed"], "Nothing to change.")
    _commit(h, receipt["changes"])
    count = len(targets)
    label = f"{ACTIONS[op]} · {count} profile{'s' if count != 1 else ''}"
    journal.record("profiles", "", "Personal profiles", label, receipt, bulk=True)
    return dict(saved=True, message=label)


def _restore_rules(h, receipt, undo):
    owner = receipt["owner"]
    if receipt["shares"]:
        shares = h.state["shares"].setdefault(owner, {})
        for rid, pair in receipt["shares"].items():
            value = pair[0 if undo else 1]
            if value is None:
                shares.pop(rid)
            else:
                shares[rid] = value
        if undo and receipt["new_owner"]:
            del h.state["shares"][owner]
    if receipt["copies"]:
        source = {row["id"]: row for row in h.records() if row["owner"] == owner}
        for pid, rid, copy_id in receipt["copies"]:
            row = source[rid]
            if undo:
                doc, key = h.docs[pid], row["category"]
                rows = doc["_dietary"]["rows"][key]
                i = next(i for i, item in enumerate(rows) if item["id"] == copy_id)
                rows.pop(i)
                doc[key].pop(i)
            else:
                h.append_copy(row, pid, copy_id=copy_id)
        if undo:
            for pid in receipt["new_docs"]:
                h.state["members"].pop(pid, None)
                h.docs.pop(pid, None)


def restore_batch(receipt, direction):
    undo = direction == "undo"
    before = assessments.active_keys()
    with workspace_write_lock("food-rules", timeout_seconds=5), family.MEAL_PLAN_LOCK:
        h = Household(profiles.read_document())
        if _stamp(h) != receipt["after" if undo else "before"]:
            raise journal.Conflict("Profiles or rules changed. Review the current settings first.")
        if "selection" in receipt:
            h.state["selection"] = receipt["selection"][0 if undo else 1]
        if "pin" in receipt:
            lid, old, new = receipt["pin"]
            check(any(p["id"] == lid for p in list_shopping_plans()), "List unavailable.")
            if undo and old is None:
                h.state["lists"].pop(lid)
            else:
                h.state["lists"][lid] = old if undo else new
        if "owner" in receipt:
            _restore_rules(h, receipt, undo)
        changes = deepcopy(receipt["changes"])
        for change in changes:
            if undo:
                change["expected"], change["value"] = change["value"], change["expected"]
            h.people[change["id"]]["archived"] = change["value"]
        if _stamp(h) != receipt["before" if undo else "after"]:
            raise journal.Conflict("This change can no longer be safely restored.")
        _commit(h, changes)
    assessments.on_rules_changed(before)
    return {"operation": receipt["operation"]}
