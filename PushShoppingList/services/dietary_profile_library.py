"""Manage the selected person's existing dietary profiles without accepting rule edits."""
from copy import deepcopy
from uuid import uuid4

from PushShoppingList.services import food_profiles_service as profiles
from PushShoppingList.services.personal_profiles import Household


def view():
    workspace = Household(profiles.read_document())
    if not workspace.single:
        return {"person": None}
    rules, meta = workspace.editor()
    audience = {}
    for record in workspace.records():
        if record["owner"] == workspace.single:
            recipients = record["recipients"]
            audience[record["id"]] = dict(
                people=workspace.names(recipients),
                lists=sum(bool(set(workspace.expand(ids)).intersection(recipients))
                          for ids in workspace.state["lists"].values()),
            )
    conditions = {}
    for condition in meta.get("conditions", []):
        for link in condition["links"]:
            conditions.setdefault(link["rule_id"], []).append(condition["name"])
    return dict(
        person=workspace.names([workspace.single]),
        revision=meta["revision"],
        profiles=[dict(id=p["id"], name=p["name"], kind=p["kind"], enabled=p["enabled"],
                       rule_ids=p["rule_ids"], sensitive=profiles.is_health(p)) for p in meta["profiles"]],
        rules=[dict(id=row["id"], label=rule["label"], category=key, terms=rule["terms"],
                    conditions=conditions.get(row["id"], []), **audience[row["id"]],
                    independent=row["independent"], paused=bool(row.get("paused")))
               for key, rows in meta["rows"].items() for row, rule in zip(rows, rules[key])],
    )


def _keep_unlinked_rules(proposed, before):
    items = proposed["profiles"]
    retained = set()
    linked = {rid for p in items for rid in p["rule_ids"]}
    for rows in proposed["rows"].values():
        for row in rows:
            # Losing the last profile must neither delete a rule nor wake a dormant one.
            if not row["independent"] and row["id"] not in linked:
                retained.add(row["id"])
                row["independent"] = True
                if row["id"] not in before:
                    row["paused"] = True

    return retained


def _apply_batch(proposed, operations):
    """Replay only profile operations, never arbitrary changes to the person's food rules."""
    profiles.check(isinstance(operations, list) and operations)
    rules = {row["id"] for rows in proposed["rows"].values() for row in rows}
    for op in operations:
        profiles.check(isinstance(op, dict))
        action = op.get("action")
        items = {p["id"]: p for p in proposed["profiles"]}
        ids = profiles.id_list(op.get("ids"))
        profiles.check(ids and set(ids) <= items.keys(), "Choose profiles for the current person.")
        before = profiles.active_ids(proposed)
        if action == "remove":
            profiles.check(op.get("confirm_remove") is True, "Confirm removal of the selected profiles.")
            proposed["profiles"] = [p for pid, p in items.items() if pid not in ids]
        elif action in ("activate", "deactivate"):
            for pid in ids:
                items[pid]["enabled"] = action == "activate"
        else:
            mode = op.get("mode")
            profiles.check(action == "assign" and mode in ("add", "remove", "replace"))
            chosen = profiles.id_list(op.get("rule_ids"))
            preserve = set(profiles.id_list(op.get("preserve", [])))
            profiles.check((set(chosen) | preserve) <= rules, "Choose rules for the current person.")
            profiles.check(not preserve or mode == "replace" and not preserve.intersection(chosen))
            for pid in ids:
                previous = items[pid]["rule_ids"]
                if mode == "remove":
                    updated = [rid for rid in previous if rid not in chosen]
                else:
                    keep = previous if mode == "add" else [rid for rid in previous if rid in preserve or rid in chosen]
                    updated = keep + [rid for rid in chosen if rid not in previous]
                items[pid]["rule_ids"] = updated
        retained = _keep_unlinked_rules(proposed, before)
        profiles.check(retained == set(profiles.id_list(op.get("confirmed_orphans", []))),
                       "Review rules losing their last profile before saving.")


def _apply_single(body, proposed, meta):
    action = body.get("action")
    profiles.check(action in ("create", "update", "remove"))
    items = proposed["profiles"]
    index = len(items)
    if action == "create":
        pid = uuid4().hex
    else:
        pid = profiles.identifier(body.get("id"))
        index = next((i for i, p in enumerate(items) if p["id"] == pid), None)
        profiles.check(index is not None, "Choose an existing dietary profile.")
    if action == "remove":
        profiles.check(body.get("confirm_remove") is True, "Confirm removal of the dietary profile.")
        items.pop(index)
    else:
        previous = items[index]["rule_ids"] if action == "update" else []
        assigned = profiles.id_list(body.get("rule_ids", previous))
        profiles.check(set(assigned) <= {row["id"] for rows in meta["rows"].values() for row in rows},
                       "Choose rules for the current person.")
        items[index:index + 1] = [dict(id=pid, name=body.get("name"), kind=body.get("kind"),
                                       enabled=body.get("enabled"), rule_ids=assigned)]

    _keep_unlinked_rules(proposed, profiles.active_ids(meta))
    return [pid] if body.get("consent") is True else []


def save(body):
    profiles.check(isinstance(body, dict))
    workspace = Household(profiles.read_document())
    if not workspace.single:
        raise profiles.ProfileError("Choose one person in Rules & Automation before editing.", 409)
    rules, meta = workspace.editor()
    if body.get("revision") != meta["revision"]:
        raise profiles.ProfileError("Your rules or shopping selection changed. Reload before editing.", 409)

    proposed = dict(revision=meta["revision"], rows=deepcopy(meta["rows"]), profiles=deepcopy(meta["profiles"]))
    if body.get("action") == "batch":
        _apply_batch(proposed, body.get("operations"))
        consent = profiles.id_list(body.get("consent", []))
    else:
        consent = _apply_single(body, proposed, meta)

    before = profiles.active_ids(meta)
    after = profiles.active_ids(proposed)
    changed = before ^ after
    if changed and set(profiles.id_list(body.get("confirmed", []))) != changed:
        checks = [dict(id=r["id"], label=r["label"], people=workspace.names(r["recipients"]),
                       action="Activate" if r["id"] in after else "Deactivate")
                  for r in workspace.records() if r["owner"] == workspace.single and r["id"] in changed]
        raise profiles.ProfileError("Confirm the following changes to shopping rules.", 409, checks)
    approvals = dict(eligibility=list(changed), consent=consent,
                     shared=list(changed.intersection(workspace.state["shares"].get(workspace.single, {}))))
    # Recheck the revision under the same lock and use the same validation as the rules editor.
    profiles.save_settings(rules, proposed, approvals)
