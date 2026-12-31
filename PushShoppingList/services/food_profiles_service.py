"""Private settings metadata. Product checks only receive effective_rules()."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
from uuid import NAMESPACE_URL, uuid4, uuid5

from PushShoppingList.services.dietary_preferences import (
    HEALTH, KINDS, classify, guidance, HASHIMOTO, DIABETES, ALLERGY, SODIUM,
)
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services import condition_library, condition_restrictions
from PushShoppingList.services.product_food_checks import CATEGORIES
from PushShoppingList.services.storage_service import active_user_id

ORIGINS = {"manual": "Manually Added", "ai": "AI Suggested",
           "guidance": "Built-in Guidance", "legacy": "Previously Saved"}
SOURCES = {HASHIMOTO: "NIDDK", DIABETES: "NIDDK", ALLERGY: "FDA", SODIUM: "FDA"}
HARD = ("require", "avoid")
# Links are private context only. Store keys, never user- or model-supplied URLs.
HEALTH_REFERENCES = {"thyroid", "diabetes", "celiac", "allergy", "sodium"}


class ProfileError(ValueError):
    def __init__(self, message="Invalid dietary profile settings.", status=400, checks=None):
        super().__init__(message)
        self.status = status
        self.checks = checks


def check(valid, message="Invalid dietary profile settings."):
    if not valid:
        raise ProfileError(message)


def identifier(value):
    check(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value))
    return value


def id_list(values):
    check(isinstance(values, list))
    identifiers = [identifier(value) for value in values]
    check(len(identifiers) == len(set(identifiers)))
    return identifiers


def is_health(profile):
    return profile["kind"] in HEALTH or classify(profile["name"]) in HEALTH


def active_ids(meta):
    active = {row["id"] for rows in meta["rows"].values() for row in rows if row["independent"]}
    for profile in meta["profiles"]:
        if profile["enabled"]:
            active.update(profile["rule_ids"])
    # A manual pause overrides both independent and profile-based activation.
    active.difference_update(row["id"] for rows in meta["rows"].values() for row in rows if row.get("paused"))
    return active


def effective_rules(rules, meta):
    active = active_ids(meta)
    return {key: [rule for rule, row in zip(rules[key], meta["rows"][key]) if row["id"] in active]
            for key in CATEGORIES}


class RulesUnavailable(ProfileError):
    def __init__(self):
        super().__init__("Food rules unavailable. Retry or restore your saved Food Rules & Health settings.", 503)


def _validate_saved_rules(doc):
    """Reject damaged records before normalization can silently discard restrictions."""
    check(isinstance(doc, dict))
    keys = (*CATEGORIES, "required", "must_have", "avoids", "avoid_rules")
    check(not doc or any(key in doc for key in keys))
    for key in keys:
        rows = doc.get(key, [])
        check(isinstance(rows, list))
        for row in rows:
            check(isinstance(row, dict) and isinstance(row.get("label"), str) and row["label"].strip())
            terms = row.get("terms")
            check(isinstance(terms, (str, list)) and food.normalize_rule_terms(terms))
            if isinstance(terms, list):
                check(all(isinstance(t, str) and t.strip() for t in terms))
    if "_dietary" in doc:
        _, meta = unpack_document(doc)
        check(isinstance(meta["revision"], str) and isinstance(meta["profiles"], list))
        ids = set()
        for key in CATEGORIES:
            check(isinstance(meta["rows"][key], list))
            for row in meta["rows"][key]:
                check(isinstance(row["id"], str) and row["id"] and row["id"] not in ids)
                check(type(row["independent"]) is bool and type(row.get("paused", False)) is bool)
                ids.add(row["id"])
        for profile in meta["profiles"]:
            check(type(profile["enabled"]) is bool and isinstance(profile["rule_ids"], list))
            check(set(profile["rule_ids"]) <= ids)


def _validate_saved_household(state):
    check(state["version"] == 1)
    for key in ("members", "details", "shares", "lists"):
        check(isinstance(state[key], dict))
    check(not {"me", "*"}.intersection(state["members"]))
    for member in state["members"].values():
        check("_dietary" in member)
        _validate_saved_rules(member)
    for ids in [state["selection"], *state["lists"].values()]:
        check(isinstance(ids, list) and ids and all(isinstance(i, str) and i for i in ids))
        check(len(set(ids)) == len(ids) and ("*" not in ids or ids == ["*"]))
    for details in state["details"].values():
        check(isinstance(details, dict))
    for shares in state["shares"].values():
        for share in shares.values():
            for ids in (share["to"], share.get("except", [])):
                check(isinstance(ids, list) and all(isinstance(i, str) for i in ids))


@contextmanager
def saving_rules():
    """Track a prior save without storing personal information in the marker."""
    path = food.FOOD_RULES_FILE.with_name("food_rules.initialized")
    created = not path.exists()
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)
    try:
        yield
    except Exception:
        # Under the food-rules write lock, roll back only our own first-save marker.
        if created and not food.FOOD_RULES_FILE.exists():
            path.unlink(missing_ok=True)
        raise


def read_document():
    try:
        try:
            data = json.loads(food.FOOD_RULES_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            # Account initialization seeds the two settings files together.
            if any(food.FOOD_RULES_FILE.with_name(name).exists() for name in
                   ("food_rules.before-personal-profiles.json", "rules_display.json", "food_rules.initialized")):
                raise RulesUnavailable()
            return food.deepcopy_rules(food.DEFAULT_FOOD_RULES)
        _validate_saved_rules(data)
        if "_household" in data:
            _validate_saved_household(data["_household"])
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise RulesUnavailable() from None


def unpack_document(data):
    rules = food.normalize_food_rules(data)
    if "_dietary" in data:
        meta = data["_dietary"]
        check(all(len(meta["rows"][key]) == len(rules[key]) for key in CATEGORIES))
        return rules, meta
    # Stable for every read of the same legacy version. Do not rewrite on GET.
    revision = uuid5(NAMESPACE_URL, str(food.FOOD_RULES_FILE) + json.dumps(rules, sort_keys=True))
    rows = {key: [{"id": uuid5(revision, f"{key}/{i}").hex, "independent": True, "origin": "legacy"}
                  for i in range(len(rules[key]))] for key in CATEGORIES}
    return rules, {"revision": revision.hex, "profiles": [], "rows": rows}


def _read():
    data = read_document()
    if "_household" in data:
        from PushShoppingList.services.personal_profiles import Household
        return Household(data).editor()
    return unpack_document(data)


def editor_context(*, with_people=False, edit_person=None):
    household = None
    if with_people or edit_person is not None:
        from PushShoppingList.services.personal_profiles import Household
        household = Household(read_document())
        if edit_person is not None:
            household.focus_editor(edit_person)
        rules, meta = household.editor()
    else:
        rules, meta = _read()
    _, guide_kinds = condition_library.records_with_guide_kinds()
    # The guide speaks in built-in roles. Prefer the original type's current label.
    defaults = {}
    for label, role in guide_kinds.items():
        defaults.setdefault(role, label)
    # Resolve guidance from the consented name only. Never accept source URLs,
    # free-form medical notes or private intake answers from the client.
    guidance_by_id = {}
    for profile in meta["profiles"]:
        note, url = guidance(profile["name"], profile["kind"])
        guidance_by_id[profile["id"]] = {"note": note, "url": url if url in SOURCES else "",
                                         "publisher": SOURCES.get(url, "")}
    # The personal editor needs recipients for impact previews, never other people's rules.
    audience = {}
    if edit_person is not None:
        audience = {r["id"]: household.names(r["recipients"]) for r in household.records()
                    if r["owner"] == edit_person and (r["everyone"] or r["recipients"] != [edit_person])}
    return {"food_rules": rules, "dietary": meta, "active_rules": active_ids(meta),
            **({"shared_with": audience, "edit_person_name": household.names([edit_person])}
               if edit_person is not None else {}),
            **({"personal": household.snapshot()} if with_people else {}),
            "profile_guidance": guidance_by_id, "rule_origins": ORIGINS,
            "condition_kinds": list(guide_kinds), "condition_kind_defaults": defaults}


def _indexed(rules, meta):
    return {row["id"]: (key, rule) for key in CATEGORIES
            for rule, row in zip(rules[key], meta["rows"][key])}


def _private_text(value, limit):
    check(isinstance(value, str))
    text = " ".join(value.split())
    check(len(text) <= limit and not re.search(r"https?://|@|www\.", text, re.I),
          "Keep private names and reasons short, without contact details or links.")
    return text


def _conditions(incoming, old, approvals, seen, now):
    # Older editors omit this entire field. Preserve associations by stable ID,
    # including when a row moves to a different rule type.
    saved = {c["id"]: c for c in old.get("conditions", [])}
    values = incoming.get("conditions", list(saved.values()))
    check(isinstance(values, list) and len(values) <= 100)
    approved = set(id_list(approvals.get("conditions", [])))
    catalog, guide_kinds, food_data = condition_library.records_with_guide_kinds(with_food=True) if values else ({}, {}, {})
    recommendations = auto_catalog = None

    def current(master):
        nonlocal recommendations
        if recommendations is None:
            recommendations = condition_restrictions.recommendations(catalog, food_data)
        return recommendations.get(master, [])
    aliases = {word: rid for rid, row in catalog.items() for word in condition_library.names(row)}
    identities = {}
    result, names, ids = [], set(), set()
    for value in values:
        check(isinstance(value, dict))
        cid = identifier(value.get("id"))
        check(cid not in ids)
        ids.add(cid)
        before = saved.get(cid, {})
        name = _private_text(value.get("name"), 80)
        key = name.casefold().replace("’", "'")
        check(name and key not in names, "Use a distinct name for each health condition.")
        names.add(key)
        # Library changes must not silently rewrite a saved private selection.
        check(isinstance(value.get("kind"), str) and type(value.get("archived")) is bool)
        check(value["kind"] in guide_kinds or value["kind"] == before.get("kind"))
        clean = dict(id=cid, name=name, kind=value["kind"], archived=value["archived"],
                     description=_private_text(value.get("description", ""), 240))
        master = value.get("master_id", before.get("master_id", ""))
        check(isinstance(master, str))
        if master:
            check(master == before.get("master_id") or catalog.get(master, {}).get("active"),
                  "Choose an active health condition or enter a custom name.")
            clean["master_id"] = master
        # Detect equivalent spellings without inferring a link on a legacy record.
        normalized = condition_library.key(name) or key
        match = aliases.get(normalized)
        changed = name != before.get("name") or master != before.get("master_id", "")
        check(not changed or not match or not master or master == match,
              "That nickname matches a different library condition.")
        for identity in {("name", normalized), ("master", master or match)}:
            if identity[1]:
                check(identity not in identities or not (changed or identities[identity]),
                      "This health condition already exists. Use the existing condition.")
                identities[identity] = changed
        previous = {link["rule_id"]: link for link in before.get("links", [])}
        needs_consent = changed or any(clean[k] != before.get(k) for k in ("kind", "description"))
        same_master = master and master == before.get("master_id")
        if master and "library_version" in value:
            version = value["library_version"]
            if not same_master or version != before.get("library_version"):
                check(version == condition_library.revision(current(master)),
                      "The library changed. Review the selected conditions again before saving.")
                needs_consent = True
            clean["library_version"] = version
        links, assigned = [], set()
        check(isinstance(value.get("links"), list))
        for item in value["links"]:
            check(isinstance(item, dict))
            rid = identifier(item.get("rule_id"))
            if rid not in seen and "conditions" not in incoming:
                continue
            check(rid in seen and rid not in assigned, "Choose a valid rule once per health condition.")
            assigned.add(rid)
            reference = item.get("reference", "")
            check(isinstance(reference, str) and (not reference or reference in HEALTH_REFERENCES))
            check(item.get("source") in ("manual", "ai", "guidance", "library") and item.get("confirmed") is True,
                  "Confirm each health condition link before saving.")
            link = dict(rule_id=rid, reason=_private_text(item.get("reason", ""), 240),
                        source=item["source"], reference=reference, confirmed=True)
            prior = previous.get(rid, {})
            if item["source"] == "library" or "match" in item:
                check(master and isinstance(item.get("match"), dict), "Choose a current library match.")
                if (same_master and item.get("match") == prior.get("match") and item["source"] == prior["source"]
                        and item.get("library") == prior.get("library")):
                    link.update(match=prior["match"], reviewed_at=prior["reviewed_at"])
                else:
                    from PushShoppingList.services.condition_auto_links import Catalog
                    if auto_catalog is None:
                        auto_catalog = Catalog(active_user_id(), catalog, food_data)
                        recommendations = auto_catalog.published
                    category, rule = seen[rid]
                    check(not clean["archived"] and auto_catalog.validate(rid, dict(rule, key=category), master, item),
                          "The rule or its evidence changed. Find matching conditions again before saving.")
                    link.update(match=item["match"], reviewed_at=now)
            # Preserve previously accepted context even if a publisher withdraws it.
            # New or changed citations can only come from the current public projection.
            if master and "library" in item:
                snapshot = item["library"]
                if same_master and "library" in previous.get(rid, {}) and previous[rid]["library"] == snapshot:
                    link["library"] = previous[rid]["library"]
                else:
                    accepted = next((rec for rec in current(master) if rec == snapshot), None)
                    check(accepted is not None, "This recommendation changed. Review the library again.")
                    link["library"] = accepted
            if previous.get(rid) != link:
                needs_consent = True
            links.append(link)
        check(not needs_consent or cid in approved, "Confirm storage of each private condition and its links.")
        clean.update(links=links, created_at=before.get("created_at", now))
        clean["updated_at"] = now if changed or any(before.get(k) != v for k, v in clean.items()) else before["updated_at"]
        result.append(clean)
    return result, guide_kinds


def _condition_rules(meta):
    return {link["rule_id"] for c in meta.get("conditions", []) for link in c["links"]}


def _validate(rules, incoming, old_rules, old, approvals):
    check(isinstance(incoming, dict) and isinstance(approvals, dict))
    if incoming.get("revision") != old["revision"]:
        raise ProfileError("Rules have changed. Reload before editing again.", 409)
    check(isinstance(incoming.get("profiles"), list) and isinstance(incoming.get("rows"), dict))
    profiles = []
    saved = {p["id"]: p for p in old["profiles"]}
    names = set()
    consent = set(id_list(approvals.get("consent", [])))
    now = datetime.now(timezone.utc).isoformat()
    for p in incoming["profiles"]:
        check(isinstance(p, dict) and isinstance(p.get("name"), str))
        name = " ".join(p["name"].split())
        check(0 < len(name) <= 80 and not re.search(r"https?://|@|www\.", name, re.I),
              "Use a short dietary profile name without contact details or links.")
        check(name.casefold() not in names, "Use a distinct name for each dietary profile.")
        names.add(name.casefold())
        check(isinstance(p.get("kind"), str) and p["kind"] in KINDS and type(p.get("enabled")) is bool)
        pid = identifier(p.get("id"))
        before = saved.get(pid, {})
        clean = dict(id=pid, name=name, kind=p["kind"], enabled=p["enabled"],
                     rule_ids=id_list(p.get("rule_ids")))
        if is_health(clean) and (name != before.get("name") or p["kind"] != before.get("kind")
                                 or set(clean["rule_ids"]) - set(before.get("rule_ids", []))):
            check(pid in consent, "Confirm storage of this dietary profile and its rule assignments.")
        clean["created_at"] = before.get("created_at", now)
        clean["updated_at"] = now if any(before.get(k) != v for k, v in clean.items()) else before["updated_at"]
        profiles.append(clean)
    check(len({p["id"] for p in profiles}) == len(profiles))
    rows, seen = {}, set()
    linked = {rid for p in profiles for rid in p["rule_ids"]}
    prior = _indexed(old_rules, old)
    paused_ids = {row["id"] for values in old["rows"].values() for row in values if row.get("paused")}
    diagnoses = {p["name"].casefold() for p in profiles if p["kind"] == "Medical condition"}
    for key in CATEGORIES:
        values = incoming["rows"].get(key)
        check(isinstance(values, list) and len(values) == len(rules[key]))
        rows[key] = []
        for row, rule in zip(values, rules[key]):
            check(isinstance(row, dict) and type(row.get("independent")) is bool)
            rid = identifier(row.get("id"))
            check(rid not in seen and (row["independent"] or rid in linked))
            seen.add(rid)
            origin = row.get("origin")
            check(isinstance(origin, str) and origin in ORIGINS)
            if prior.get(rid) != (key, rule):
                check(all(classify(text) not in HEALTH and text.casefold() not in diagnoses
                          for text in [rule["label"], *rule["terms"]]),
                      "Keep health information in a private dietary profile. Use only product labels and terms in rules.")
            rows[key].append(dict(id=rid, independent=row["independent"], origin=origin))
            # Older clients may edit a rule without sending an activation choice.
            paused = row.get("paused", rid in paused_ids)
            check(type(paused) is bool, "Invalid rule activation.")
            if paused:
                rows[key][-1]["paused"] = True
    check(linked <= seen)
    current = _indexed(rules, {"rows": rows})
    conditions, guide_kinds = _conditions(incoming, old, approvals, current, now)
    meta = {"rows": rows, "profiles": profiles, "conditions": conditions}
    # Keep private explanations separate from product terms, shared rules and evidence.
    prior_notes = {rid: text for rid, text in old.get("rule_notes", {}).items() if rid in current}
    notes = incoming.get("rule_notes", prior_notes)
    check(isinstance(notes, dict) and notes.keys() <= current.keys(), "Choose a saved rule for each reason.")
    notes = {rid: _private_text(text, 240) for rid, text in notes.items()}
    notes = {rid: text for rid, text in notes.items() if text}
    if notes != prior_notes:
        check(approvals.get("rule_notes") is True, "Confirm changes to your private rule reasons.")
    if notes:
        meta["rule_notes"] = notes
    decisions = incoming.get("link_decisions", old.get("link_decisions", {}))
    check(isinstance(decisions, dict))
    kept = {}
    for rid, decision in decisions.items():
        if rid not in current:
            continue
        check(isinstance(decision, dict) and decision.get("action") in ("preference", "dismiss")
              and isinstance(decision.get("version"), str) and re.fullmatch("[a-f0-9]{64}", decision["version"]))
        kept[rid] = dict(action=decision["action"], version=decision["version"])
    if kept != {k:v for k,v in old.get("link_decisions", {}).items() if k in current}:
        check(approvals.get("link_decisions") is True, "Confirm changes to your private suggestion preferences.")
    if kept:
        meta["link_decisions"] = kept
    medical_names = {c["name"].casefold() for c in conditions
                     if guide_kinds.get(c["kind"], "Medical condition") == "Medical condition"}
    for rid, pair in current.items():
        if prior.get(rid) != pair:
            check(all(text.casefold() not in medical_names for text in [pair[1]["label"], *pair[1]["terms"]]),
                  "Keep private condition names out of grocery labels and matching terms.")
    for profile in profiles:
        if any(prior.get(rid) != current[rid] for rid in profile["rule_ids"]):
            profile["updated_at"] = now

    # Check changes to existing restrictions as well as newly linked hard rules.
    old_active, new_active = active_ids(old), active_ids(meta)
    protected = {rid for p in old["profiles"] + profiles if is_health(p) for rid in p["rule_ids"]}
    protected.update(_condition_rules(old) | _condition_rules(meta))
    confirmed = set(id_list(approvals.get("eligibility", [])))
    checks = []
    for rid in sorted(protected - confirmed):
        before = prior.get(rid) if rid in old_active else None
        after = current.get(rid) if rid in new_active else None
        if before == after or not any(pair and pair[0] in HARD for pair in (before, after)):
            continue
        key, rule = after or before
        checks.append({"id": rid, "label": rule["label"], "category": key,
                       "action": "Deactivate" if not after else "Change" if before else "Activate"})
    if checks:
        raise ProfileError("Confirm each change to product eligibility.", 409, checks)
    return meta


def _legacy_update(incoming, rules, meta):
    # Old clients see only active rules. Never let a partial payload drop a
    # disabled rule or silently detach a rule from its profile.
    active = active_ids(meta)
    linked = {rid for p in meta["profiles"] for rid in p["rule_ids"]}
    linked.update(_condition_rules(meta))
    linked.update(meta.get("rule_notes", {}))
    for key, proposed in food.normalize_food_rules(incoming).items():
        if key not in incoming:
            continue
        pairs = list(zip(rules[key], meta["rows"][key]))
        hidden = [(rule, row) for rule, row in pairs if row["id"] not in active]
        visible = [(rule, row) for rule, row in pairs if row["id"] in active]
        result = []
        for rule in proposed:
            match = next((pair for pair in visible if pair[0] == rule), None)
            if match:
                visible.remove(match)
                result.append(match)
            else:
                if any(rule == old for old, _ in hidden):
                    raise ProfileError("Use Rules & Automation to reactivate a disabled dietary profile rule.", 409)
                check(all(classify(value) not in HEALTH for value in [rule["label"], *rule["terms"]]),
                      "Use food labels and terms without health information.")
                result.append((rule, {"id": uuid4().hex, "independent": True, "origin": "manual"}))
        if any(row["id"] in linked for _, row in visible):
            raise ProfileError("Edit dietary profile rules in Rules & Automation to preserve their assignments.", 409)
        rules[key] = [rule for rule, row in result + hidden]
        meta["rows"][key] = [row for rule, row in result + hidden]
    if "link_decisions" in meta:
        current = _indexed(rules, meta)
        meta["link_decisions"] = {k:v for k,v in meta["link_decisions"].items() if k in current}
    return rules, meta


def save_settings(incoming, metadata=None, approvals=None, *, edit_person=None):
    if metadata is not None and not active_user_id():
        raise ProfileError("Sign in to save dietary profiles.", 403)
    with workspace_write_lock("food-rules", timeout_seconds=5):
        data = read_document()
        household = None
        if "_household" in data or edit_person is not None:
            from PushShoppingList.services.personal_profiles import Household
            household = Household(data)
            if edit_person is not None:
                household.focus_editor(edit_person)
            if not household.single or metadata is None:
                raise ProfileError("Choose one person in Rules & Automation before editing.", 409)
            old_rules, old = household.editor()
        else:
            old_rules, old = unpack_document(data)
        if metadata is None:
            rules, meta = _legacy_update(incoming, old_rules, old)
        else:
            check(all(key in incoming for key in CATEGORIES))
            rules = food.normalize_food_rules(incoming)
            meta = _validate(rules, metadata, old_rules, old, approvals if approvals is not None else {})
        if household:
            return household.save_editor(rules, meta, approvals or {})
        meta["revision"] = uuid4().hex
        with saving_rules():
            atomic_write_json(food.FOOD_RULES_FILE, {**rules, "_dietary": meta})
    return effective_rules(rules, meta)
