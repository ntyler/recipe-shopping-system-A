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
    return dict(
        person=workspace.names([workspace.single]),
        revision=meta["revision"],
        profiles=[dict(id=p["id"], name=p["name"], kind=p["kind"], enabled=p["enabled"],
                       rule_ids=p["rule_ids"], sensitive=profiles.is_health(p)) for p in meta["profiles"]],
        rules=[dict(id=row["id"], label=rule["label"], category=key,
                    independent=row["independent"], paused=bool(row.get("paused")))
               for key, rows in meta["rows"].items() for row, rule in zip(rows, rules[key])],
    )


def save(body):
    profiles.check(isinstance(body, dict))
    workspace = Household(profiles.read_document())
    if not workspace.single:
        raise profiles.ProfileError("Choose one person in Rules & Automation before editing.", 409)
    rules, meta = workspace.editor()
    if body.get("revision") != meta["revision"]:
        raise profiles.ProfileError("Your rules or shopping selection changed. Reload before editing.", 409)

    action = body.get("action")
    profiles.check(action in ("create", "update", "remove"))
    proposed = dict(revision=meta["revision"], rows=deepcopy(meta["rows"]), profiles=list(meta["profiles"]))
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

    before = profiles.active_ids(meta)
    linked = {rid for p in items for rid in p["rule_ids"]}
    for rows in proposed["rows"].values():
        for row in rows:
            # Losing the last profile must neither delete a rule nor wake a dormant one.
            if not row["independent"] and row["id"] not in linked:
                row["independent"] = True
                if row["id"] not in before:
                    row["paused"] = True

    after = profiles.active_ids(proposed)
    changed = before ^ after
    if changed and set(profiles.id_list(body.get("confirmed", []))) != changed:
        checks = [dict(id=r["id"], label=r["label"], people=workspace.names(r["recipients"]),
                       action="Activate" if r["id"] in after else "Deactivate")
                  for r in workspace.records() if r["owner"] == workspace.single and r["id"] in changed]
        raise profiles.ProfileError("Confirm the following changes to shopping rules.", 409, checks)
    approvals = dict(eligibility=list(changed), consent=[pid] if body.get("consent") is True else [],
                     shared=list(changed.intersection(workspace.state["shares"].get(workspace.single, {}))))
    # Recheck the revision under the same lock and use the same validation as the rules editor.
    profiles.save_settings(rules, proposed, approvals)
