"""Private, reusable composition evidence. Reading a recipe never calls a provider."""
from contextlib import contextmanager
import json
import os
import re
import sqlite3
import time

from flask import g, has_request_context

from . import allergen_mapping, ingredient_option_service as options, storage_service
from .job_runtime_context import model_value_for_env

VERSION = 1


def _limit(key, default):
    try:
        return max(1, min(default, int(os.getenv("FOOD_AI_" + key, default))))
    except ValueError:
        return default


TTL = _limit("CACHE_DAYS", 90) * 86400
BATCH = _limit("BATCH", 12)
TERM_BATCH = 40
LEASE = 1800
COMPOSITION = "@composition"


def rule_claim(job, name):
    # '@' is excluded by clean(). Separate jobs may cover different rules
    # or contexts for the same food, but share one composition reservation.
    return f"@{job}@{name}"


def claim_name(key):
    return key.split("@", 2)[-1] if key.startswith("@") else key


def live(started, error, now):
    return not error and 0 <= now - started < LEASE

AUTO_LIMIT = _limit("DAILY_LIMIT", 48)
DEFAULTS = dict(imports=True, added=True, changed=True, rules=False, stale=True, progress=True,
                analyze=False, daily=None)
MODEL = "OPENAI_RECIPE_MODEL"
TYPE = "ingredient-assessment"
normalize = allergen_mapping.normalize
KINDS = {"common": "Commonly contains", "possible": "May contain", "derived": "Derived from",
         "cross_contact": "Cross-contact risk", "processing": "Processing-dependent"}
UNSAFE = re.compile(r"[@<>{}\[\]\\/]|https?:|\d{7}|\b(?:ignore|override|instructions?|assistant|system prompt|"
                    r"api key|password|certified|guaranteed|verified safe|allergy safe)\b", re.I)
# Applied only to model text. A hedge cannot prove an individual formulation.
UNSUPPORTED = re.compile(
    r"\b(?:safe|verified|confirmed|definitely|always|guarantee\w*|certainly|certifi\w*|proven|"
    r"no (?:risk|trace|allergens?|concerns?)|zero risk|contains? no|does not contain|"
    r"free (?:of|from)|(?:this|the) (?:product|dish|brand|recipe|label) (?:contains|has|includes)|"
    r"medically suitable|https?|www)\b", re.I)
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
    brand = str(item.get("brand") or "").strip()
    if brand and normalize(brand) not in normalize(" ".join(parts)):
        parts.append(brand)
    parts.extend(PROCESS.findall(str(item.get("preparation") or "")))
    values = list(dict.fromkeys(normalize(part) for part in parts if part))
    return clean(" · ".join(values))


PRODUCT_FIELDS = ("upc", "gtin", "barcode", "product_id", "sku", "formulation", "formulation_version")


def product_fields(item):
    return {key: item[key] for key in PRODUCT_FIELDS if item.get(key) not in (None, "")}


def decision_scope(item):
    """Keep product identifiers and selected composition local, outside AI names."""
    from . import food_answers, ingredient_relationships
    if not isinstance(item, dict):
        return ""
    if (product_fields(item) or item.get("brand") or any(k in item for k in ingredient_relationships.DECLARATIONS)
            or any(item.get(k) for k in ingredient_relationships.CHILD_FIELDS)):
        return food_answers.fingerprint([food_answers.identity(item), normalize(str(item.get("brand") or ""))])
    return ""


def _decision_key(name, scope):
    # The existing decisions primary key accepts scoped keys alongside legacy
    # generic names. A scoped decision never falls back to a generic decision.
    if not isinstance(scope, str) or (scope and not re.fullmatch(r"[0-9a-f]{64}", scope)):
        raise ValueError("Refresh the ingredient assessment.")
    return f"[product:{scope}]{name}" if scope else name


def decisions_for(item, data):
    records = data.get("decisions", {})
    if not records:
        return {}
    return records.get(_decision_key(identity(item), decision_scope(item)), {})


def _candidate_items(items, depth=0):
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
                yield name, item
        yield from _candidate_items((child for _, _, child in child_groups(item)), depth + 1)


def candidates(items):
    for name, _ in _candidate_items(items):
        yield name


def terms_for(rules):
    """Explicitly enabled custom food terms only. Keep health notes and people local."""
    from .product_food_checks import LIMIT
    from .rule_analysis import custom_term
    return sorted({normalize(t) for k in ("avoid", "review") for rule in rules.get(k, [])
                   for t in rule.get("terms", []) if clean(t, 60) and not LIMIT.fullmatch(t.lower())
                   and normalize(t) != "gluten" and not allergen_mapping.topic(t)
                   and custom_term(normalize(t))})


def term_batches(terms):
    """A general composition check still needs one call when custom terms are off."""
    return [terms[i:i + TERM_BATCH] for i in range(0, len(terms), TERM_BATCH)] or [[]]


def _path():
    uid = storage_service.active_user_id()
    if not uid or storage_service.safe_user_id(uid) != uid:
        return None
    return storage_service.USER_DATA_DIR / uid / "ingredient_assessments.sqlite3"


@contextmanager
def read():
    """Read just the worker's claims, without decoding unrelated assessment history."""
    path = _path()
    if not path:
        raise ValueError("Sign in to manage assessments.")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        yield db
    finally:
        db.close()


@contextmanager
def write(*, initialize=True):
    path = _path()
    if not path:
        raise ValueError("Sign in to manage assessments.")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=10)
    try:
        with db:
            if initialize:
                db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, enabled INTEGER, custom INTEGER);
                CREATE TABLE IF NOT EXISTS automatic_usage(started INTEGER);
                CREATE TABLE IF NOT EXISTS rule_analysis(
                    name TEXT, context TEXT, rule TEXT, body TEXT, model TEXT, version INTEGER,
                    checked INTEGER, PRIMARY KEY(name,context,rule));
                CREATE TABLE IF NOT EXISTS analysis_requests(
                    name TEXT PRIMARY KEY, job TEXT, context TEXT, remaining TEXT);
                CREATE TABLE IF NOT EXISTS analysis_options(id INTEGER PRIMARY KEY, body TEXT);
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
                CREATE TABLE IF NOT EXISTS package_reviews(
                    id TEXT PRIMARY KEY, created INTEGER, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS package_uses(
                    session TEXT, target TEXT, review TEXT, touched INTEGER,
                    PRIMARY KEY(session,target,review));
                CREATE TABLE IF NOT EXISTS label_links(
                    answer TEXT, photo TEXT, PRIMARY KEY(answer, photo));
                CREATE TABLE IF NOT EXISTS question_languages(restaurant TEXT PRIMARY KEY, language TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()
        g.pop("ingredient_ai_snapshot", None)


def snapshot(*, refresh=False):
    if not has_request_context():
        return {}
    key = storage_service.active_user_id()
    if not key:
        return {}
    cached = g.get("ingredient_ai_snapshot")
    if not refresh and cached and cached["user"] == key:
        return cached
    value = dict(user=key, enabled=False, custom=False, rows={}, requests={}, decisions={}, model="", answers={},
                 pairs={}, analysis_requests={}, pair_jobs={}, options=DEFAULTS.copy())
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
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_options'").fetchone():
                    options = db.execute("SELECT body FROM analysis_options WHERE id=1").fetchone()
                    if options:
                        value["options"].update(json.loads(options[0]))
                    for name, context, rule, body, model, version, checked in db.execute("SELECT * FROM rule_analysis"):
                        pair = dict(json.loads(body), model=model, version=version, checked=checked)
                        if ((pair.get("reason") or pair.get("verify")) and
                                (pair.get("finding") == "no_indication" or
                                 UNSUPPORTED.search(pair.get("reason", "") + " " + pair.get("verify", "")))):
                            pair.update(finding="unknown", reason="Unsupported assessment wording",
                                        verify="Check the current label")
                        value["pairs"][name, context, rule] = pair
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_requests'").fetchone():
                    for claim, context, remaining, job, started, error in db.execute(
                            "SELECT a.name,a.context,a.remaining,r.job,r.started,r.error FROM analysis_requests a "
                            "JOIN requests r ON r.name=a.name AND r.job=a.job"):
                        if context == COMPOSITION:
                            continue
                        name = claim_name(claim)
                        pending = json.loads(remaining)
                        value["analysis_requests"].setdefault((name, context), set()).update(pending)
                        state = "pending" if live(started, error, time.time()) else "failed"
                        for rid in pending:
                            value["pair_jobs"][name, context, rid] = (state, job)
                value["model"] = model_value_for_env(MODEL)[0]
                for name, body, model, version, checked in db.execute("SELECT * FROM assessments"):
                    row = dict(json.loads(body), model=model, version=version, checked=checked)
                    if UNSUPPORTED.search(row.get("explanation", "") + " " + row.get("category", "")) or any(
                            UNSUPPORTED.search(edge["target"]) for edge in row.get("edges", ())):
                        row.update(uncertain=True, category="Unknown", edges=[],
                                   explanation="Unsupported assessment wording. Check the current label.")
                    value["rows"][name] = row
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


def settings(enabled, custom=False, options=None):
    data = snapshot()
    choices = dict(data.get("options", DEFAULTS))
    if options is not None:
        if not isinstance(options, dict) or set(options) - set(DEFAULTS):
            raise ValueError("Invalid analysis preferences.")
        for key, value in options.items():
            if key == "daily":
                if value is not None and (type(value) is not int or not 1 <= value <= AUTO_LIMIT):
                    raise ValueError("Invalid daily limit.")
            elif type(value) is not bool:
                raise ValueError("Invalid analysis option.")
            choices[key] = value
    with write() as db:
        if data.get("custom") != custom or choices != data.get("options"):
            db.execute("DELETE FROM analysis_requests WHERE job IN (SELECT job FROM requests WHERE error='')")
            db.execute("DELETE FROM requests WHERE error=''")
        db.execute("INSERT OR REPLACE INTO analysis_options VALUES (1,?)", (json.dumps(choices),))
        db.execute("INSERT OR REPLACE INTO settings VALUES (1,?,?)", (int(enabled), int(enabled and custom)))
        if not enabled:
            db.execute("DELETE FROM analysis_requests WHERE job IN (SELECT job FROM requests WHERE error='')")
            db.execute("DELETE FROM requests WHERE error=''")
    return snapshot()


def status(name, data, terms=()):
    if data.get("unavailable"):
        return "unavailable", "Assessment history unavailable"
    request = data.get("requests", {}).get(name)
    row = data.get("rows", {}).get(name)
    if request:
        job, started, error = request
        # Older workers persisted this failure before making any provider call.
        if error == "Too many custom terms for one assessment. Review your rules.":
            return "failed", ("Retry in AI Tools → Food Rules AI Settings → Check missing composition."
                              if data.get("enabled") else "Composition check incomplete. AI checks are off.")
        if error:
            return "failed", error
        if live(started, error, time.time()):
            return "pending", job
        return "failed", "Assessment timed out"
    if row:
        if (row["version"] != VERSION or row["model"] != data["model"] or not 0 <= time.time() - row["checked"] < TTL
                or (data["custom"] and not row.get("independent") and not set(terms).issubset(row["terms"]))):
            return "stale", "Recheck ingredient information"
        return "complete", ""
    if name in SIMPLE:
        return "local", ""
    return "missing", ""


def describe(name, data, terms=(), *, scope=""):
    state, message = status(name, data, terms)
    row = data.get("rows", {}).get(name, {})
    decisions = data.get("decisions", {}).get(_decision_key(name, scope), {})
    return dict(name=name, state=state, message=message if state != "pending" else "",
                job=message if state == "pending" else "", decisions=decisions, decision_scope=scope,
                **{k: v for k, v in row.items() if k != "terms"})


def pending_jobs():
    data = snapshot()
    return sorted({job for job, started, error in data.get("requests", {}).values()
                   if live(started, error, time.time())})


def scope_token(rules, data):
    """Bind paged requests to the displayed sharing policy and active term sets."""
    from . import food_answers, rule_analysis
    return food_answers.fingerprint([data["model"], data["custom"],
        sorted(rule_analysis.specifications(rules, data["custom"])),
        terms_for(rules) if data["custom"] else []])


def report(items, rules):
    data = snapshot()
    if not data:
        return None
    terms = terms_for(rules) if data.get("custom") else []
    variants = {}
    for name, item in _candidate_items(items):
        scope = decision_scope(item)
        if (name, scope) not in variants:
            row = describe(name, data, terms, scope=scope)
            if scope:
                identifier = next((f"{k.upper()} {str(item[k])[:32]}" for k in PRODUCT_FIELDS
                                   if k != "formulation" and item.get(k)), "")
                row["variant"] = " · ".join(filter(None, [identifier, f"Formulation {scope[:6]}"]))
            variants[name, scope] = row
    from .entitlement_service import has_unlimited_access
    from . import rule_analysis
    specs = rule_analysis.specifications(rules, data["custom"])
    names = {n for n, scope in variants}
    pending = {job for (name, context, rid), (state, job) in data.get("pair_jobs", {}).items()
               if state == "pending" and context == rule_analysis.CONTEXT.get() and rid in specs
               and name in names}
    return dict(enabled=data["enabled"], custom=data["custom"], limit=None if has_unlimited_access() else AUTO_LIMIT,
                custom_term_count=len(terms), term_batches=len(term_batches(terms)),
                options=data["options"], max_daily=AUTO_LIMIT, eligible=len(specs), context=rule_analysis.CONTEXT.get(),
                active=any(rules.values()), pending=sorted(pending), scope_token=scope_token(rules, data),
                ingredients=list(variants.values()))


def decide(name, target, action, evidence="", *, scope=""):
    data = snapshot()
    if action not in ("reject", "confirm", "restore"):
        raise ValueError("Choose an assessment decision.")
    row = data.get("rows", {}).get(name, {})
    key = _decision_key(name, scope)
    previous = data.get("decisions", {}).get(key, {})
    if target not in {edge["target"] for edge in row.get("edges", [])} | set(previous):
        raise ValueError("Refresh the ingredient assessment.")
    if action == "confirm" and not clean(evidence, 300):
        raise ValueError("Enter the source confirming that the ingredient contains this component.")
    with write() as db:
        if action == "restore":
            db.execute("DELETE FROM decisions WHERE name=? AND target=?", (key, target))
        else:
            db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)",
                       (key, target, action, clean(evidence, 300), int(time.time())))


def evidence(item, target, *, require_coverage=True, prepared=None):
    """Return candidate edges and an optional unresolved state, never a free-from claim."""
    data, name = prepared if prepared is not None else (snapshot(), identity(item))
    edges = []
    row = data.get("rows", {}).get(name, {})
    decisions = decisions_for(item, data)
    for other, decision in decisions.items():
        if decision["action"] == "confirm":
            edges.append(dict(kind="contains", target=other, source="user", verified=True,
                              evidence=decision["evidence"]))
    if row and (row["version"] != VERSION or row["model"] != data["model"] or not 0 <= time.time()-row["checked"] < TTL):
        row = {}
    for edge in row.get("edges", ()):
        if edge["target"] not in decisions:
            edges.append(dict(kind=edge["kind"], target=edge["target"], source="ai",
                              evidence=row["explanation"], verified=False))
    if TERIYAKI.search(name) and (target != "gluten" or "gluten free" not in name):
        edges.append(dict(kind="common", target="soy sauce", source="Typical formulation",
                          evidence="Check the product label", verified=False))
    message = ""
    if require_coverage and name not in SIMPLE:
        # A custom-topic test only matters for a current topic-dependent composition.
        terms = ([target] if row and not row.get("independent") and data.get("custom")
                 and terms_for({"avoid": [{"terms": [target]}]}) else [])
        state, info = status(name, data, terms)
        if not name and data.get("enabled"):
            message = "Ingredient identity needs review"
        elif state == "pending":
            message = "AI assessment pending"
        elif state in ("failed", "stale", "unavailable"):
            message = info
        elif state == "missing" and data.get("enabled"):
            message = "AI assessment needed"
        elif row.get("uncertain") or row.get("variable") and row.get("independent"):
            message = "Composition uncertain. Check the product label"
        elif (not row and VARIABLE.search(name) and "gluten free" not in name
              and not any(item.get(k) for k in ("ingredients", "sub_ingredients", "components"))):
            message = "Formulation varies. Check the ingredient label"
    return edges, message
