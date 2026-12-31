"""One private rule workspace per person. The existing root belongs to My Profile.

All rule documents and assignments share one write lock and revision. The family
roster remains owned by Meal Planner. Only food labels and terms leave this module
for product matching.
"""
from copy import deepcopy
from contextlib import nullcontext
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from PushShoppingList.services import food_profiles_service as profiles, food_rules_service as food
from PushShoppingList.services import meal_plan_service as family
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services.food_profiles_service import ProfileError, check, active_ids, _indexed
from PushShoppingList.services.product_food_checks import CATEGORIES, evaluate_product, conflicting_terms

OWNER = "me"
EVERYONE = "*"


def _empty(revision):
    return {**{k: [] for k in CATEGORIES}, "_dietary": {
        "revision": revision, "rows": {k: [] for k in CATEGORIES}, "profiles": []}}


def _terms(rule):
    return frozenset(" ".join(t.casefold().split()) for t in rule["terms"])


class Household:
    def __init__(self, data, *, include_counts=True):
        rules, meta = profiles.unpack_document(data)
        self.original = data
        self.revision = meta["revision"]
        self.state = deepcopy(data.get("_household", {
            "version": 1, "selection": [OWNER], "members": {}, "details": {},
            "shares": {}, "lists": {}}))
        check(self.state.get("version") == 1, "Unsupported personal profile format.")
        self.docs = {OWNER: {**rules, "_dietary": deepcopy(meta)}, **self.state["members"]}
        self.people = {OWNER: {"id": OWNER, "name": "My Profile", "archived": False}}
        # Food checks only need the roster. Counting every planned meal for
        # every person on each preview is unrelated to profile selection.
        for member in family.list_meal_plan_members(include_archived=True, include_counts=include_counts):
            self.people[member["id"]] = dict(member)
        self.planner_id = self.state.get("owner_member", "")
        if self.planner_id in self.people and self.planner_id != OWNER:
            linked = self.people.pop(self.planner_id)
            self.people[OWNER].update(planner_id=linked["id"], planner_name=linked["name"])
        for pid, person in self.people.items():
            person.update(self.state["details"].get(pid, {}))
        self.active = [pid for pid, person in self.people.items() if not person["archived"]]
        # Family Members can also be edited outside this screen. Invalidate a
        # stale editor before it could save a different person's rules.
        if "_household" in data:
            roster = sorted((pid, self.people[pid]["name"]) for pid in self.active)
            self.revision = uuid5(NAMESPACE_URL, self.revision + repr(roster)).hex
        chosen = self.state["selection"]
        # A known archived member follows the existing archive workflow.
        # A missing roster entry cannot establish whose restrictions to apply.
        if chosen != [EVERYONE] and any(pid not in self.people for pid in chosen):
            raise profiles.RulesUnavailable()
        self.selection = chosen if chosen == [EVERYONE] else [p for p in chosen if p in self.active] or [OWNER]
        self.state["selection"] = self.selection
        self.single = (self.selection[0] if len(self.selection) == 1
                       and self.selection[0] in self.active else None)

    def expand(self, ids):
        return self.active if ids == [EVERYONE] else ids

    def targets(self, ids):
        check(isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids) and
              (ids == [EVERYONE] or (set(ids) <= set(self.active) and len(ids) == len(set(ids)))),
              "Choose active people from your family.")
        return ids

    def names(self, ids):
        return ", ".join(self.people.get(pid, {}).get("name", "Unavailable member") for pid in ids)

    def document(self, pid):
        if pid not in self.docs:
            self.docs[pid] = self.state["members"][pid] = _empty(self.revision)
        return self.docs[pid]

    def records(self):
        for owner, doc in self.docs.items():
            meta = doc["_dietary"]
            enabled = active_ids(meta)
            for rid, (key, rule) in _indexed(doc, meta).items():
                share = self.state["shares"].get(owner, {}).get(rid, {})
                assigned = share.get("to", [owner])
                excluded = share.get("except", [])
                recipients = [pid for pid in self.expand(assigned) if pid not in excluded]
                yield dict(owner=owner, id=rid, category=key, **rule, active=rid in enabled,
                           recipients=recipients, everyone=assigned == [EVERYONE], excluded=excluded)

    def merged(self, people=None, list_id=None, *, by_record=False):
        chosen = self.expand(people or self.state["lists"].get(list_id) or self.selection)
        chosen = [OWNER if p == self.planner_id else p for p in chosen]
        grouped = {}
        for row in self.records():
            matched = [i for i in chosen if i in row["recipients"]]
            if not row["active"] or not matched:
                continue
            # A shared assignment is still one record. Preview needs a distinct
            # column for separately authored records even with identical terms.
            key = (row["owner"], row["id"]) if by_record else (row["category"], _terms(row))
            entry = grouped.setdefault(key, dict(category=row["category"], label=row["label"],
                                                terms=row["terms"], sources=[], people=[]))
            entry["sources"].append({"owner": row["owner"], "id": row["id"], "label": row["label"],
                                     "people": matched})
            entry["people"] = list(dict.fromkeys(entry["people"] + matched))
        return list(grouped.values())

    def effective(self, people=None, list_id=None):
        result = {k: [] for k in CATEGORIES}
        for row in self.merged(people, list_id):
            result[row["category"]].append({"label": row["label"], "terms": row["terms"]})
        return result

    def focus_editor(self, pid):
        """Scope this request's editor without changing who the household shops for."""
        check(isinstance(pid, str) and pid in self.active, "Choose an active person from your family.")
        self.single = pid
        # Bind the draft to both the household version and this person. Two
        # open editors must never be able to exchange their save payloads.
        self.revision = uuid5(NAMESPACE_URL, self.revision + "/profile/" + pid).hex

    def editor(self):
        if self.single:
            rules, meta = profiles.unpack_document(self.document(self.single))
            return rules, {**meta, "revision": self.revision}
        # The combined view has no editable health information or condition links.
        doc = _empty(self.revision)
        for row in self.merged():
            key = row["category"]
            doc[key].append({"label": row["label"], "terms": row["terms"]})
            doc["_dietary"]["rows"][key].append(dict(id=row["sources"][0]["id"],
                                                      independent=True, origin="manual"))
        return profiles.unpack_document(doc)

    def save_editor(self, rules, meta, approvals):
        owner = self.single
        old_rules, old = self.editor()
        before, after = _indexed(old_rules, old), _indexed(rules, meta)
        check(not any(row["owner"] != owner and row["id"] in after for row in self.records()),
              "A rule ID already belongs to another person.")
        shares = self.state["shares"].get(owner, {})
        activation = active_ids(old) ^ active_ids(meta)
        changed = [rid for rid in shares if rid in activation or before.get(rid) != after.get(rid)]
        if changed and set(profiles.id_list(approvals.get("shared", []))) != set(changed):
            impacted = [{"id": row["id"], "label": row["label"], "people": self.names(row["recipients"])}
                        for row in self.records() if row["owner"] == owner and row["id"] in changed]
            raise ProfileError("Review changes to shared rules.", 409, {"shared": impacted})
        for rid in set(shares) - after.keys():
            del shares[rid]
        self.docs[owner].update({**rules, "_dietary": meta})
        self.persist()
        return self.effective()

    def persist(self):
        path = Path(food.FOOD_RULES_FILE)
        if "_household" not in self.original and path.exists():
            backup = path.with_name(path.stem + ".before-personal-profiles.json")
            if not backup.exists():
                atomic_write_json(backup, self.original)
        revision = uuid4().hex
        for doc in self.docs.values():
            doc["_dietary"]["revision"] = revision
        with profiles.saving_rules():
            atomic_write_json(path, {**self.original, **self.docs[OWNER], "_household": self.state})
        self.revision = revision

    def snapshot(self):
        return dict(revision=self.revision, people=list(self.people.values()), selected=self.selection,
                    single=self.single, lists=self.state["lists"], records=list(self.records()),
                    merged=self.merged(), conflicts=conflicting_terms(self.effective()))

    def _copy(self, row, target):
        if any(r["category"] == row["category"] and _terms(r) == _terms(row)
               and (r["owner"] == target or target in r["recipients"]) for r in self.records()):
            return False
        self.append_copy(row, target)
        return True

    def append_copy(self, row, target, *, copy_id=None):
        """Append a duplicate-checked rule without copying the owner's private metadata."""
        doc = self.document(target)
        category = row["category"]
        copy_id = copy_id or uuid4().hex
        doc[category].append({"label": row["label"], "terms": row["terms"]})
        doc["_dietary"]["rows"][category].append(dict(id=copy_id, independent=True, origin="manual"))
        return copy_id

    def distribution(self, action, body):
        owner = body.get("owner")
        check(isinstance(owner, str) and owner in self.people)
        ids = profiles.id_list(body.get("rules"))
        targets = self.targets(body.get("people"))
        rows = [r for r in self.records() if r["owner"] == owner and r["id"] in ids]
        check(rows and len(rows) == len(ids), "Choose saved rules.")
        skipped = 0
        for row in rows:
            shares = self.state["shares"].setdefault(owner, {})
            rid = row["id"]
            if action == "assign":
                check(owner in self.active and owner in self.expand(targets),
                      "Keep the owner selected or copy the rule to another person.")
                if targets == [owner]:
                    shares.pop(rid, None)
                else:
                    shares[rid] = {"to": targets}
            elif action in ("remove", "override"):
                check(targets == [self.single] and self.single != owner and self.single in row["recipients"])
                if row["everyone"]:
                    shares[rid]["except"] = row["excluded"] + targets
                else:
                    shares[rid]["to"] = [i for i in row["recipients"] if i != self.single]
                if action == "override":
                    check(row["active"] and self._copy(row, self.single),
                          "There is already a personal rule for these terms.")
            else:
                for pid in self.expand(targets):
                    if not self._copy(row, pid):
                        skipped += 1
        note = {"assign": "Share the original rules. Future changes affect everyone assigned.",
                "copy": "Create independent, always active copies. Health details stay private.",
                "remove": "Stop applying these shared rules to this person.",
                "override": "Replace the shared rule here with an independent, always active copy."}[action]
        if skipped:
            note += f" Skipping {skipped} existing matches."
        previous = list(dict.fromkeys(pid for r in rows for pid in r["recipients"]))
        return dict(message=note, affected=self.names(self.expand(targets)), labels=[r["label"] for r in rows],
                    previous=self.names(previous) if action == "assign" else "")

    def plan(self, action, body):
        from PushShoppingList.services.meal_plan_shopping_service import list_shopping_plans
        if action in ("assign", "copy", "override", "remove"):
            if action in ("assign", "copy"):
                check(self.single and body.get("owner") == self.single, "Switch to the rule owner first.")
            return self.distribution(action, body)
        if action == "link":
            pid = body.get("id")
            if pid == "":
                self.state.pop("owner_member", None)
                return dict(message="Separate My Profile from the family member. Meals keep their member assignments.")
            check(isinstance(pid, str) and pid in self.active and pid != OWNER and not self.planner_id)
            used = (pid in self.docs or any(self.state["details"].get(pid, {}).values()) or pid in self.selection or
                    any(pid in ids for ids in self.state["lists"].values()) or
                    any(pid in share.get("to", []) or pid in share.get("except", [])
                        for shares in self.state["shares"].values() for share in shares.values()))
            check(not used, "This member already has personal settings or assignments. Keep the profiles separate.")
            self.state["owner_member"] = pid
            return dict(message=f"Use My Profile for {self.names([pid])} in Meal Planner. "
                        "Meal portions and saved rules will stay the same.")
        if action == "list":
            lid = body.get("list")
            name = next((p["name"] for p in list_shopping_plans() if p["id"] == lid), None)
            check(name, "Choose a shopping list.")
            if body.get("people") == []:
                self.state["lists"].pop(lid, None)
                return dict(message=f"{name} will follow Shopping for.")
            ids = self.targets(body.get("people"))
            self.state["lists"][lid] = ids
            return dict(message=f"Pin {name} to these people.", affected=self.names(self.expand(ids)))
        if action in ("create", "edit"):
            pid = body.get("id")
            check(action == "create" or (isinstance(pid, str) and pid in self.active))
            name = profiles._private_text(body.get("name"), 60)
            check(name, "Enter a display name.")
            check(not any((action == "create" or p["id"] != pid) and p["name"].casefold() == name.casefold()
                          for p in self.people.values()), "Use a different display name.")
            details = dict(relationship=profiles._private_text(body.get("relationship", ""), 40),
                           avatar=profiles._private_text(body.get("avatar", ""), 6))
            copies = []
            if action == "create" and "source" in body:
                source = body["source"]
                check(isinstance(source, str) and source in self.active)
                ids = profiles.id_list(body.get("rules"))
                copies = [r for r in self.records() if r["owner"] == source and r["id"] in ids]
                check(len(copies) == len(ids))
            return dict(message=f"{'Create' if action == 'create' else 'Update'} {name} in this account."
                        + (" Copy selected rules without health details. Household rules already apply." if copies else ""),
                        name=name, details=details, labels=[r["label"] for r in copies])
        if action in ("archive", "restore"):
            pid = body.get("id")
            check(isinstance(pid, str) and pid in self.people and pid != OWNER)
            check(self.people[pid]["archived"] == (action == "restore"))
            return dict(message=f"{action.title()} {self.names([pid])} in Family Members and Shopping for. "
                        "Saved rules, shared assignments and meal history are retained.")
        raise ProfileError("Unknown profile action.")

    def apply_member(self, action, body, plan):
        pid = body.get("id")
        if action == "create":
            pid = family.add_meal_plan_member(plan["name"])["id"]
            self.active.append(pid)
            if "source" in body:
                for row in list(self.records()):
                    if row["owner"] == body["source"] and row["id"] in body["rules"]:
                        self._copy(row, pid)
        elif action == "edit":
            if pid == OWNER:
                plan["details"]["name"] = plan["name"]
            else:
                check(family.update_meal_plan_member(pid, name=plan["name"]))
        elif action in ("archive", "restore"):
            check(family.update_meal_plan_member(pid, archived=action == "archive"))
            if action == "archive" and pid in self.selection:
                self.state["selection"] = [p for p in self.selection if p != pid] or [OWNER]
        if action in ("create", "edit"):
            self.state["details"][pid] = plan["details"]
        return pid

    def check_label(self, body):
        from PushShoppingList.services.pantry_service import load_pantry_inventory
        code, label = body.get("barcode", ""), body.get("label", "")
        check(isinstance(code, str) and isinstance(label, str) and len(label) <= 12000
              and (not code or (code.isdigit() and 6 <= len(code) <= 18))
              and (code or label.strip()), "Enter a barcode or paste an ingredient label.")
        item = next((p for p in load_pantry_inventory()["items"] if code and
                     code in [str(p.get(k, "")) for k in ("barcode", "upc", "gtin")]), {}) if code else {}
        product = dict(item)
        if label.strip():
            product["ingredients"] = label.strip()
        return {"name": item.get("product_name") or item.get("ingredient_name") or code,
                "ingredient_name": item.get("ingredient_name", ""),
                "has_label": bool(label.strip() or item.get("ingredients") or item.get("ingredients_text")),
                "checks": [{"person": pid, **evaluate_product(product, self.effective([pid]))}
                           for pid in self.expand(self.selection)]}


def handle(body):
    check(isinstance(body, dict))
    action = body.get("action")
    history = workspace_write_lock("edit-history", timeout_seconds=5) if action == "batch" and "confirm" in body else nullcontext()
    with history, workspace_write_lock("food-rules", timeout_seconds=5), family.MEAL_PLAN_LOCK:
        workspace = Household(profiles.read_document())
        if body.get("revision") != workspace.revision:
            raise ProfileError("The rules or selection changed. Reload and try again.", 409)
        if action == "label":
            return workspace.check_label(body)
        if action == "batch":
            from .personal_profile_selection import apply_batch
            return apply_batch(workspace, body)
        if action == "select":
            workspace.state["selection"] = workspace.targets(body.get("people"))
        else:
            preview = workspace.plan(action, body)
            if "confirm" not in body:
                return {"preview": preview}
            if preview != body["confirm"]:
                raise ProfileError("The affected people changed. Preview again.", 409)
            if action in ("create", "edit", "archive", "restore"):
                # Serialize with roster changes and restore the original roster
                # if its companion rule document cannot be committed.
                before = family.load_meal_plan()
                workspace.apply_member(action, body, preview)
                try:
                    workspace.persist()
                except Exception:
                    if action != "edit" or body.get("id") != OWNER:
                        family.save_meal_plan(before)
                    raise
                return {"saved": True}
        workspace.persist()
        return {"saved": True}
