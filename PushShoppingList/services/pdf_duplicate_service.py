"""Versioned, per-workspace duplicate review. No document reads during listing."""
import re
import unicodedata
from collections import defaultdict
from urllib.parse import parse_qsl, urlsplit

from PushShoppingList.services import pdf_health_service as health


def normalized(value):
    words = unicodedata.normalize("NFKD", str(value or "").casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in words if not unicodedata.combining(c))))


def profile(pdf, report):
    recipe = health.recipe(pdf)
    title = normalized(pdf["title"])
    base_title = re.sub(r"\s+(?:copy(?: \d+)?|v\d+|version \d+)$", "", title)
    url = urlsplit(pdf["recipe_url"])
    # Preserve menu-item parameters and fragments, discard only tracking parameters.
    source = (url.hostname, url.path.rstrip("/"), sorted(
        (k, v) for k, v in parse_qsl(url.query) if not k.startswith("utm_")
    ), url.fragment)
    restaurant = normalized(recipe.get("restaurant_name"))
    item = str(recipe.get("menu_item_id") or "")
    rid = recipe.get("recipe_uuid") or recipe.get("recipe_id")
    evidence = health.extract._recipe_pdf_expected_evidence(recipe)
    contents = sorted(set(normalized(v) for v in evidence["content"]))
    checks = report.get("checks", {})
    copy = next((checks[k] for k in ("local", "cloud", "public")
                 if checks.get(k, {}).get("sha256")), {})
    # An error page, even with identical bytes, isn't a duplicate recipe.
    invalid = not copy or any(c.get("status") in ("invalid", "corrupted") for c in checks.values())
    readable = copy.get("status") in ("healthy", "unverified")
    return {
        "version": health.version(pdf), "title": base_title, "invalid": invalid, "suffix": title != base_title,
        "source": health.digest(source) if url.hostname else "",
        "recipe": health.digest(rid) if rid else "",
        "menu": health.digest(restaurant, item) if restaurant and item else "",
        "content": health.digest(contents) if len(contents) >= 3 else "",
        "hash": copy.get("sha256") if readable else "",
        "size": copy.get("size", 0), "status": report.get("status"),
        "verified": copy.get("status") == "healthy",
        "complete": bool(recipe.get("ingredients") and recipe.get("instructions")),
        "copies": sum(c["status"] == "healthy" for k, c in checks.items() if k in ("local", "cloud")),
        "shared": bool(pdf.get("active_share") or pdf["r2_public_url"]),
        "kind": health.kind(pdf), "modified": pdf["modified_at"],
        "storage_key": health.digest(health.object_key(pdf)) if health.object_key(pdf) else "",
        "local": pdf["local_available"],
    }


def best(members, profiles):
    def score(key):
        info = profiles[key]
        return (info["complete"], info["copies"], info["shared"], not info.get("suffix"), info["modified"] or "")
    eligible = [k for k in members if profiles[k]["status"] == "healthy" and profiles[k]["verified"]]
    if not eligible or len({profiles[k]["kind"] for k in members}) != 1:
        return "", []
    chosen = max(eligible, key=score)
    item = profiles[chosen]
    reasons = ["PDF content verified" if item["kind"] == health.GENERATED else "Readable original"]
    if item["complete"]:
        reasons.append("Saved ingredients and instructions")
    if item["copies"] > 1:
        reasons.append("Two healthy storage copies")
    if item["shared"]:
        reasons.append("Existing sharing link")
    return chosen, reasons


def groups(profiles, reviews, keepers):
    """Index strong evidence first. Never merge on transitive title matches."""
    buckets = defaultdict(list)
    for key, info in profiles.items():
        if info["invalid"]:
            continue
        for field in ("hash", "recipe", "source", "menu", "content", "title"):
            value = info[field]
            if not value or (field == "title" and (len(value) < 4 or value == "untitled recipe pdf")):
                continue
            if field == "hash":
                value = (value, info["kind"])
            buckets[field, value].append(key)

    labels = {"hash": "Identical file contents (SHA-256)", "source": "Same source URL",
              "recipe": "Same recipe ID", "menu": "Same restaurant and menu item",
              "content": "Matching saved recipe details", "title": "Matching normalized recipe titles"}
    combined = {}
    for (field, _), members in buckets.items():
        if len(members) > 1:
            combined.setdefault(tuple(sorted(members)), []).append(field)

    results = []
    for members, fields in combined.items():
        related = any(k in fields for k in ("source", "recipe", "menu"))
        category = "exact" if "hash" in fields else "related" if related else "possible"
        stamp = health.digest([(k, profiles[k]["version"], profiles[k]["hash"]) for k in members], category)
        chosen = keepers.get(stamp)
        if chosen in members:
            keep, reasons = chosen, ["Chosen by you"]
        elif category == "exact" or (category == "possible" and "content" in fields):
            keep, reasons = best(members, profiles)
        else:
            keep, reasons = "", []
        savings = 0
        safe = []
        if category == "exact" and keep and profiles[keep]["status"] == "healthy":
            objects = {profiles[keep]["storage_key"]}
            for key in members:
                row = profiles[key]
                if key == keep or row["shared"] or row["status"] != "healthy":
                    continue
                if row["local"] or row["storage_key"] and row["storage_key"] not in objects:
                    safe.append(key)
                    savings += row["size"]
                    objects.add(row["storage_key"])
        results.append({
            "id": stamp, "type": category, "ids": members, "review": reviews.get(stamp, ""),
            "why": [labels[f] for f in fields], "keep": keep, "reasons": reasons,
            "savings": savings, "eligible": safe, "protected": chosen in members,
        })
    return sorted(results, key=lambda g: (bool(g["review"]), g["type"]))


def snapshot(user, documents, state, history):
    profiles = {}
    for key, pdf in documents.items():
        info = state.get("profiles", {}).get(key)
        if not info or info["version"] != health.version(pdf):
            continue
        last = health.saved_result(history, user, pdf)
        if not last.get("checks"):
            continue
        copy = next((last["checks"][k] for k in ("local", "cloud", "public")
                     if last["checks"].get(k, {}).get("sha256")), {})
        if info["status"] != last.get("status") or info["hash"] and info["hash"] != copy.get("sha256"):
            continue
        profiles[key] = info
    groups_found = groups(profiles, state.get("reviews", {}), state.get("keepers", {}))
    active = [group for group in groups_found if not group["review"]]
    return {"groups": groups_found, "checked": list(profiles), "last": state.get("scanned"),
            "unchecked": len(documents) - len(profiles),
            "savings": sum(group["savings"] for group in active),
            "counts": {kind: sum(group["type"] == kind for group in active)
                       for kind in ("exact", "possible", "related")}}
