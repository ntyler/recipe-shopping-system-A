"""Private, reusable composition evidence. Reading a recipe never calls a provider."""
from contextlib import contextmanager
import json
import re
import sqlite3
import time

from flask import g, has_request_context

from . import allergen_mapping, ingredient_option_service as options, storage_service
from .job_runtime_context import model_value_for_env

VERSION = 1
TTL = 90 * 86400
BATCH = 12
AUTO_LIMIT = 48
MODEL = "OPENAI_RECIPE_MODEL"
TYPE = "ingredient-assessment"
normalize = allergen_mapping.normalize
KINDS = {"common": "Commonly contains", "possible": "May contain", "derived": "Derived from",
         "cross_contact": "Cross-contact risk", "processing": "Processing-dependent"}
UNSAFE = re.compile(r"[@<>{}\[\]\\/]|https?:|\d{7}|\b(?:ignore|override|instructions?|assistant|system prompt|"
                    r"api key|password|certified|guaranteed|verified safe|allergy safe)\b", re.I)
PROCESS = re.compile(r"\b(?:breaded|battered|fermented|refined|unrefined|hydrolyzed|smoked|malted|marinated|"
                     r"seasoned|fried|distilled|gluten[- ]free|unfiltered|coated|processed)\b", re.I)
# Conditional formulation, not a claim about any individual product.
# https://kikkomanusa.com/products/teriyaki-marinade-sauce/
# https://kikkomanusa.com/products/gluten-free-teriyaki-marinade-sauce/
TERIYAKI = re.compile(r"\bteriyaki\b")
VARIABLE = re.compile(r"\b(?:sauces?|marinades?|dressing|seasoning|bouillon|gravy|pesto|mix|blend|"
                      r"glaze|batter|breaded|stuffing|meatballs?|imitation|restaurant|instant|premade)\b")
SIMPLE = frozenset("water wheat rice buckwheat corn maize barley rye gluten semolina durum".split())


def clean(value, limit=120):
    if not isinstance(value, str) or len(value) > limit or UNSAFE.search(value):
        return ""
    return " ".join(value.split())


def identity(item):
    from .ingredient_relationships import catalog
    if isinstance(item, str):
        item = {"ingredient": item}
    raw = options.ingredient_name(item)
    by_id, names = catalog()
    found = names.get(normalize(raw)) or by_id.get(str(item.get("ingredient_id") or item.get("master_ingredient_id")))
    name = found[0] if found else raw
    purchase = str(item.get("purchasable_item") or "").strip()
    if found and names.get(normalize(purchase)) is found:
        purchase = ""
    parts = [name]
    if purchase and normalize(purchase) not in (normalize(raw), normalize(name)):
        parts.append(purchase)
    parts.extend(PROCESS.findall(str(item.get("preparation") or "")))
    values = list(dict.fromkeys(normalize(part) for part in parts if part))
    return clean(" · ".join(values))


def candidates(items, depth=0):
    from .ingredient_relationships import child_groups
    if depth >= 24:
        return
    for item in items:
        if isinstance(item, str):
            item = {"ingredient": item}
        if not isinstance(item, dict):
            continue
        if item.get("options") or any(item.get(k) for k in options.SUBSTITUTION_FIELDS):
            item = {"ingredient_groups": [item], "is_choice_container": True}
        if not item.get("is_choice_container"):
            name = identity(item)
            if name:
                yield name
        yield from candidates((child for _, _, child in child_groups(item)), depth + 1)


def terms_for(rules):
    """Explicitly enabled custom food terms only. Keep health notes and people local."""
    from .product_food_checks import LIMIT
    from .dietary_preferences import HEALTH, classify
    return sorted({normalize(t) for k in ("avoid", "review") for rule in rules.get(k, [])
                   for t in rule.get("terms", []) if clean(t, 60) and not LIMIT.fullmatch(t.lower())
                   and normalize(t) != "gluten" and not allergen_mapping.topic(t)
                   and re.fullmatch(r"[\w '-]{2,60}", t) and len(t.split()) <= 5 and classify(t) not in HEALTH})


def _path():
    uid = storage_service.active_user_id()
    if not uid or storage_service.safe_user_id(uid) != uid:
        return None
    return storage_service.USER_DATA_DIR / uid / "ingredient_assessments.sqlite3"


@contextmanager
def write():
    path = _path()
    if not path:
        raise ValueError("Sign in to manage assessments.")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=10)
    try:
        with db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, enabled INTEGER, custom INTEGER);
                CREATE TABLE IF NOT EXISTS automatic_usage(started INTEGER);
                CREATE TABLE IF NOT EXISTS assessments(name TEXT PRIMARY KEY, body TEXT, model TEXT,
                    version INTEGER, checked INTEGER);
                CREATE TABLE IF NOT EXISTS decisions(name TEXT, target TEXT, action TEXT, evidence TEXT,
                    changed INTEGER, PRIMARY KEY(name,target));
                CREATE TABLE IF NOT EXISTS requests(name TEXT PRIMARY KEY, job TEXT, started INTEGER,
                    error TEXT, automatic INTEGER);
                CREATE TABLE IF NOT EXISTS food_answers(
                    id TEXT PRIMARY KEY, scope TEXT, ingredient TEXT, revision TEXT, body TEXT);
                CREATE INDEX IF NOT EXISTS answers_for_source ON food_answers(scope, ingredient);
                CREATE TABLE IF NOT EXISTS question_tasks(
                    fingerprint TEXT PRIMARY KEY, job TEXT UNIQUE, started INTEGER, request TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS label_photos(
                    id TEXT PRIMARY KEY, binding TEXT NOT NULL, touched INTEGER, jpeg BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS label_links(
                    answer TEXT, photo TEXT, PRIMARY KEY(answer, photo));
                CREATE TABLE IF NOT EXISTS question_languages(restaurant TEXT PRIMARY KEY, language TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()
        g.pop("ingredient_ai_snapshot", None)


def snapshot():
    if not has_request_context():
        return {}
    key = storage_service.active_user_id()
    if not key:
        return {}
    cached = g.get("ingredient_ai_snapshot")
    if cached and cached["user"] == key:
        return cached
    value = dict(user=key, enabled=False, custom=False, rows={}, requests={}, decisions={}, model="", answers={})
    path = _path()
    if path and path.is_file():
        try:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
            try:
                settings = db.execute("SELECT enabled,custom FROM settings WHERE id=1").fetchone()
                if settings:
                    value.update(enabled=bool(settings[0]), custom=bool(settings[1]))
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='question_languages'").fetchone():
                    value["question_languages"] = dict(db.execute("SELECT restaurant,language FROM question_languages"))
                value["model"] = model_value_for_env(MODEL)[0]
                for name, body, model, version, checked in db.execute("SELECT * FROM assessments"):
                    value["rows"][name] = dict(json.loads(body), model=model, version=version, checked=checked)
                for name, target, action, evidence, changed in db.execute("SELECT * FROM decisions"):
                    value["decisions"].setdefault(name, {})[target] = dict(
                        action=action, evidence=evidence, changed=changed)
                for name, job, started, error, _ in db.execute("SELECT * FROM requests"):
                    value["requests"][name] = (job, started, error)
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='food_answers'").fetchone():
                    for scope, name, uid, revision, body in db.execute(
                            "SELECT scope,ingredient,id,revision,body FROM food_answers"):
                        value["answers"].setdefault((scope, name), []).append(
                            dict(json.loads(body), id=uid, revision=revision))
            finally:
                db.close()
        except (sqlite3.Error, ValueError, TypeError):
            value.update(unavailable=True)
    g.ingredient_ai_snapshot = value
    return value


def settings(enabled, custom=False):
    with write() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES (1,?,?)", (int(enabled), int(enabled and custom)))
        if not enabled:
            db.execute("DELETE FROM requests WHERE error=''")
    return snapshot()


def status(name, data, terms=()):
    if data.get("unavailable"):
        return "unavailable", "Assessment history unavailable"
    request = data.get("requests", {}).get(name)
    row = data.get("rows", {}).get(name)
    if request:
        job, started, error = request
        if error:
            return "failed", error
        if time.time() - started < 1800:
            return "pending", job
        return "failed", "Assessment timed out"
    if row:
        if (row["version"] != VERSION or row["model"] != data["model"] or time.time() - row["checked"] >= TTL
                or (data["custom"] and not set(terms).issubset(row["terms"]))):
            return "stale", "Recheck ingredient information"
        return "complete", ""
    if name in SIMPLE:
        return "local", ""
    return "missing", ""


def describe(name, data, terms=()):
    state, message = status(name, data, terms)
    row = data.get("rows", {}).get(name, {})
    decisions = data.get("decisions", {}).get(name, {})
    return dict(name=name, state=state, message=message if state != "pending" else "",
                job=message if state == "pending" else "", decisions=decisions,
                **{k: v for k, v in row.items() if k != "terms"})


def pending_jobs():
    data = snapshot()
    return sorted({job for job, started, error in data.get("requests", {}).values()
                   if not error and time.time() - started < 1800})


def report(items, rules):
    data = snapshot()
    if not data:
        return None
    terms = terms_for(rules) if data.get("custom") else []
    names = list(dict.fromkeys(candidates(items)))
    from .entitlement_service import has_unlimited_access
    return dict(enabled=data["enabled"], custom=data["custom"], limit=None if has_unlimited_access() else AUTO_LIMIT,
                active=bool(rules.get("avoid") or rules.get("review")),
                ingredients=[describe(n, data, terms) for n in names])


def decide(name, target, action, evidence=""):
    data = snapshot()
    if action not in ("reject", "confirm", "restore"):
        raise ValueError("Choose an assessment decision.")
    row = data.get("rows", {}).get(name, {})
    previous = data.get("decisions", {}).get(name, {})
    if target not in {edge["target"] for edge in row.get("edges", [])} | set(previous):
        raise ValueError("Refresh the ingredient assessment.")
    if action == "confirm" and not clean(evidence, 300):
        raise ValueError("Enter the source confirming that the ingredient contains this component.")
    with write() as db:
        if action == "restore":
            db.execute("DELETE FROM decisions WHERE name=? AND target=?", (name, target))
        else:
            db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)",
                       (name, target, action, clean(evidence, 300), int(time.time())))


def evidence(item, target, *, require_coverage=True):
    """Return candidate edges and an optional unresolved state, never a free-from claim."""
    data = snapshot()
    name = identity(item)
    edges = []
    row = data.get("rows", {}).get(name, {})
    decisions = data.get("decisions", {}).get(name, {})
    for other, decision in decisions.items():
        if decision["action"] == "confirm":
            edges.append(dict(kind="contains", target=other, source="user", verified=True,
                              evidence=decision["evidence"]))
    for edge in row.get("edges", ()):
        if edge["target"] not in decisions:
            edges.append(dict(kind=edge["kind"], target=edge["target"], source="ai",
                              evidence=row["explanation"], verified=False))
    if TERIYAKI.search(name) and (target != "gluten" or "gluten free" not in name):
        edges.append(dict(kind="common", target="soy sauce", source="Typical formulation",
                          evidence="Check the product label", verified=False))
    message = ""
    if require_coverage and name not in SIMPLE:
        terms = [target] if data.get("custom") and terms_for({"avoid": [{"terms": [target]}]}) else []
        state, info = status(name, data, terms)
        if not name and data.get("enabled"):
            message = "Ingredient identity needs review"
        elif state == "pending":
            message = "AI assessment pending"
        elif state in ("failed", "stale", "unavailable"):
            message = info
        elif state == "missing" and data.get("enabled"):
            message = "AI assessment needed"
        elif row.get("uncertain"):
            message = "Composition uncertain. Check the product label"
        elif (not row and VARIABLE.search(name) and "gluten free" not in name
              and not any(item.get(k) for k in ("ingredients", "sub_ingredients", "components"))):
            message = "Formulation varies. Check the ingredient label"
    return edges, message
