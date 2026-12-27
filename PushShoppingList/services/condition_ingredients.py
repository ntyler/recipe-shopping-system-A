"""Account-scoped ingredient relationships. No ingredient data goes to the AI or public picker."""
import re
from collections import defaultdict
from functools import lru_cache
from PushShoppingList.services import condition_library as library, recipe_master_data_service as master
from PushShoppingList.services import allergen_mapping as allergens, condition_food_terms as terms

EXACT, ALIAS, SUGGESTED, AMBIGUOUS = "Exact match", "Alias match", "Suggested match", "Ambiguous match"
VERIFIED = "Verified relationship"
ADMIN_ONLY = "Admin only · Unverified"
ACTIONS = ("match_scan", "match_add", "match_remove", "match_approve", "match_all", "match_dismiss",
           "match_keep", "match_reopen", "match_refresh")


def index(actor):
    if not actor:
        return {}
    with master.existing_recipe_master_read_connection() as db:
        if db is None:
            return {}
        items = {r["id"]:dict(id=r["id"], name=r["name"], canonical=r["canonical_ingredient"],
                              section=r["store_section"], form=r["form"], aliases=[])
                 for r in db.execute("""SELECT id,name,canonical_ingredient,form,store_section
                     FROM ingredients WHERE user_id=? ORDER BY name COLLATE NOCASE""", (actor,))}
        for r in db.execute("SELECT ingredient_id,alias_name FROM ingredient_aliases WHERE user_id=? ORDER BY id", (actor,)):
            if r["ingredient_id"] in items:
                items[r["ingredient_id"]]["aliases"].append(r["alias_name"])
    return items


def _tokens(text):
    words = re.findall(r"\w+", text.casefold().replace("_", " "))
    return tuple(w[:-3]+"y" if w.endswith("ies") and len(w)>4 else
                 w[:-2] if w.endswith(("shes", "ches", "oes", "xes")) else
                 w[:-1] if len(w)>3 and w.endswith("s") and not w.endswith(("ss","us")) else w for w in words)


def suggest(d, items, derivatives=True, *, key=library.key, tokenize=_tokens):
    name_key = key(d["name"])
    keys = {name_key, *(key(n) for n in d["terms"])}
    tokens = {t for n in [d["name"], *d["terms"]] if (t := tokenize(n))}
    found, direct = [], []
    topic = allergens.topic(d["name"]) if derivatives else None
    for i in items.values():
        names = [i["name"], *i["aliases"]]
        if key(i["name"]) == name_key:
            kind = EXACT
        elif any(key(n) in keys for n in names):
            kind = ALIAS
        elif any(tokenize(n) in tokens or terms.equivalent(n, d["name"]) for n in names):
            kind = SUGGESTED
        elif topic:
            # Do not fall back to a substring or store section after an
            # allergen exception (e.g. almond milk under milk).
            if not any(allergens.match(n, topic) for n in names):
                continue
            kind = SUGGESTED
        elif derivatives and (key(i["canonical"]) in keys or tokenize(i["section"]) in tokens
                              or any(" "+" ".join(t)+" " in " "+" ".join(tokenize(n))+" "
                                     for t in tokens for n in names)):
            kind = SUGGESTED
        else:
            continue
        entry = dict(id=i["id"], kind=kind, version=library.revision(i))
        if kind in (EXACT, ALIAS):
            direct.append(entry)
        else:
            found.append(entry)
    if len(direct) > 1:
        for match in direct:
            match["kind"] = AMBIGUOUS
    return direct + (found if topic else found[:30])


def _key(cid, rid):
    return cid + "/" + rid


def _stamp(d, link):
    return library.revision([d, link["type"], link.get("target"), link.get("proof"), link["updated_at"]])


def scan(food, cid, link, actor, items, derivatives=True):
    rid = link["id"]
    d = food["definitions"][rid]
    stamp = _stamp(d, link)
    matches = food.setdefault("matches", {}).setdefault(actor, {}).setdefault(_key(cid, rid), {})
    for match in suggest(d, items, derivatives):
        key = str(match["id"])
        previous = matches.get(key)
        if (previous and previous["stamp"] == stamp and previous["version"] == match["version"]
                and previous["kind"] == match["kind"]):
            continue
        matches[key] = dict(match, stamp=stamp, state="pending")
    return sum(m["state"] == "pending" for m in matches.values())


def _proof(row, link, item):
    """Expanded or ambiguous matches require an explicit instruction for this specific item."""
    from PushShoppingList.services import condition_dietary_evidence as dietary, condition_restrictions as foods
    proof = link.get("proof", {})
    for block in proof.get("citations", []):
        for sentence in re.split(r"(?<=[.!?])\s+", block["text"]):
            # Plural normalization may ground the shared food, but must not
            # disambiguate a second ingredient record or an expanded match.
            if not re.search(r"(?<!\w)" + re.escape(item["name"]) + r"(?!\w)", sentence, re.I):
                continue
            if dietary.evidence(row, item["name"], link["type"], sentence, link["passage"],
                                proof.get("title", "")) == foods.WAITING:
                return sentence
    return ""


def project(food, view, actor, items, rows):
    """Hydrate IDs only for the account that owns them. Never copy names to shared storage."""
    matches = food.get("matches", {}).get(actor, {})
    # Every linked restriction scans the same names. Reuse normalized terms
    # only during this projection, never between accounts or requests.
    key = lru_cache(maxsize=4096)(library.key)
    tokenize = lru_cache(maxsize=4096)(_tokens)
    output = []
    for cid, links in view["links"].items():
        for link in links:
            d = view["definitions"][link["id"]]
            linked = matches.get(_key(cid, d["id"]), {})
            if not linked:
                continue
            current = {m["id"]:m["kind"] for m in suggest(d, items, key=key, tokenize=tokenize)}
            for entry in linked.values():
                item = items.get(entry["id"])
                if entry["state"] == "dismissed":
                    continue
                direct = entry["kind"] in (EXACT, ALIAS)
                stale = (not item or library.revision(item) != entry["version"] or entry["stamp"] != _stamp(d, link)
                         or (direct and current.get(entry["id"]) != entry["kind"]))
                evidence = _proof(rows[cid], link, item) if item and not direct else ""
                active = rows[cid]["active"] and not d.get("archived")
                ready = active and not stale and link["status"] == "Verified" and (direct or bool(evidence))
                # A private match is never evidence. Reopen it when the evidence makes it approvable.
                if stale:
                    status = "Review out of date"
                elif ready and entry["state"] == "approved":
                    status = VERIFIED
                elif not ready and entry["state"] == "admin_only":
                    status = ADMIN_ONLY
                else:
                    status = entry["kind"]
                pending = status not in (VERIFIED, ADMIN_ONLY)
                output.append(dict(condition=cid, restriction=d["id"], ingredient=entry["id"],
                                   name=item["name"] if item else "Removed ingredient", kind=entry["kind"],
                                   status=status, pending=pending, evidence=evidence, eligible=ready and pending,
                                   bulk=ready and direct and pending,
                                   can_keep=active and not stale and not ready and entry["state"] == "pending"
                                            and entry["kind"] != AMBIGUOUS,
                                   can_refresh=active and stale and entry["id"] in current,
                                   ai_reason=entry.get("ai_reason", "") if not pending else ""))
    return output


def decide(food, rows, actor, payload, view):
    from PushShoppingList.services import condition_restrictions as foods
    items = index(actor)
    if payload.get("ingredient_revision") != view["ingredient_revision"] or view["ingredient_revision"] != library.revision(items):
        raise library.StaleLibrary
    action = payload["action"]
    mappings = food.setdefault("matches", {}).setdefault(actor, {})
    if action == "match_all":
        if payload.get("confirmed") is not True:
            raise ValueError("Confirm ingredient matches before approval.")
        selected = [m for m in view["matches"] if m["bulk"] and rows[m["condition"]]["active"]]
        if not selected:
            raise ValueError("No eligible ingredient matches.")
        for m in selected:
            entry = mappings[_key(m["condition"], m["restriction"])][str(m["ingredient"])]
            entry.pop("ai_reason", None)
            entry.update(state="approved", reviewed=foods.now())
        return
    cid, rid, iid = (payload.get(k) for k in ("condition", "restriction", "ingredient"))
    if not isinstance(cid, str) or cid not in rows or not isinstance(rid, str):
        raise ValueError("Select an existing condition and restriction.")
    link = next((l for l in foods.links(food, cid) if l["id"] == rid), None)
    if not link:
        raise ValueError("Save this association first.")
    d = food["definitions"][rid]
    group = mappings.setdefault(_key(cid, rid), {})
    if action == "match_scan":
        scan(food, cid, link, actor, items, payload.get("derivatives", True) is True)
        return
    if type(iid) is not int:
        raise ValueError("Select an ingredient from your workspace.")
    key = str(iid)
    if action == "match_add":
        if iid not in items or (key in group and group[key]["state"] != "dismissed"):
            raise ValueError("Choose an available ingredient that is not already linked.")
        kind = next((m["kind"] for m in suggest(d, items) if m["id"] == iid), SUGGESTED)
        group[key] = dict(id=iid, kind=kind, version=library.revision(items[iid]), stamp=_stamp(d, link), state="pending")
    elif key not in group:
        raise library.StaleLibrary
    elif action == "match_remove":
        del group[key]
    elif action == "match_dismiss":
        group[key]["state"] = "dismissed"
    else:
        match = next((m for m in view["matches"] if (cid, rid, iid) == (
            m["condition"], m["restriction"], m["ingredient"])), None)
        if not match:
            raise library.StaleLibrary
        if action == "match_refresh" and match["can_refresh"]:
            # Refresh just this candidate. No approval or extra derivative suggestions.
            current = next(m for m in suggest(d, items) if m["id"] == iid)
            group[key] = dict(current, stamp=_stamp(d, link), state="pending")
        elif action == "match_keep" and match["can_keep"]:
            group[key].update(state="admin_only", reviewed=foods.now())
        elif action == "match_reopen" and match["status"] == ADMIN_ONLY:
            group[key].update(state="pending")
            group[key].pop("reviewed", None)
            group[key].pop("ai_reason", None)
        elif action == "match_approve":
            if not match["eligible"]:
                raise ValueError("The current evidence does not support this ingredient. Review its source first.")
            group[key].pop("ai_reason", None)
            group[key].update(state="approved", reviewed=foods.now())
        else:
            raise ValueError("This action is unavailable for the current ingredient match.")


def reverse(rows, food, actor, ingredient_ids=None):
    from PushShoppingList.services import condition_restrictions as foods
    result = defaultdict(list)
    # Only approved matches for these rows can yield a link. Still verify
    # against the full workspace index, including possible ambiguous names.
    matches = {
        key: {ident: match for ident, match in entries.items()
              if match["state"] == "approved" and (ingredient_ids is None or match["id"] in ingredient_ids)}
        for key, entries in food.get("matches", {}).get(actor, {}).items()
    }
    if any(matches.values()):
        view = foods.catalog(rows, food, actor, links_only=True)
        for m in project({"matches": {actor: matches}}, view, actor, index(actor), rows):
            cid, rid = m["condition"], m["restriction"]
            if m["status"] == VERIFIED and rows[cid]["active"]:
                result[m["ingredient"]].append(dict(id=cid, name=rows[cid]["name"],
                                                    restriction=view["definitions"][rid]["name"]))
    return result
