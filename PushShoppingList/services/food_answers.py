"""Source-bound, user-reviewed disclosures. Never modify a recipe or the master catalog."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
import hashlib
import json
import uuid

from . import ingredient_assessments as knowledge

_scope = ContextVar("food_answer_source", default="")
MAX_AGE_DAYS = 90
FACTS = ("contains", "excludes", "possible", "cross_contact", "preparation", "product", "unknown", "contradiction")
SOURCES = ("staff", "chef", "label", "manufacturer", "author", "other")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_key(recipe, url=""):
    data = recipe or {}
    source = data.get("recipe_record_url") or url or data.get("source_url")
    if not source:
        return ""
    metadata = data.get("source_metadata") if isinstance(data.get("source_metadata"), dict) else {}
    return fingerprint([source, *[data.get(k) or metadata.get(k) or "" for k in (
        "restaurant_id", "restaurant_name", "restaurant_address", "menu_item_id", "menu_item_name",
        "source_menu_url", "source_url")]])


@contextmanager
def using(key):
    token = _scope.set(key)
    try:
        yield
    finally:
        _scope.reset(token)


@contextmanager
def for_url(url):
    from .recipe_edit_service import load_recipe_output_metadata
    from . import rule_analysis
    recipe = load_recipe_output_metadata(url) if isinstance(url, str) and url else None
    with using(source_key(recipe, url) if recipe else ""), rule_analysis.using(rule_analysis.culinary_context(recipe)):
        yield


def identity(item):
    """Ignore serving changes. Different products, preparations or components need fresh evidence."""
    from .ingredient_relationships import child_groups

    def composition(value, depth):
        if isinstance(value, str):
            value = {"ingredient": value}
        if depth >= 24 or not isinstance(value, dict):
            raise ValueError("Check the ingredient composition.")
        return [knowledge.identity(value), knowledge.normalize(str(value.get("preparation") or "")),
                [composition(child, depth + 1) for selected, _, child in child_groups(value) if selected]]
    return fingerprint(composition(item, 0))


def history(item):
    if not _scope.get():
        return []
    records = knowledge.snapshot().get("answers", {})
    if not records:
        return []
    return records.get((_scope.get(), identity(item)), [])


def expired(record):
    age = (date.today() - date.fromisoformat(record["date"])).days
    return age >= MAX_AGE_DAYS or age < 0


def evidence(item, target):
    records = history(item)
    if not records:
        return [], False, ""
    assertions, exclusions = [], set()
    unresolved = ""
    active = False
    for record in records:
        if expired(record):
            continue
        active = True
        if record.get("scan") and not record["complete"]:
            unresolved = "Scanned product label incomplete. Check the full label"
        for fact in record["facts"]:
            kind, food = fact["kind"], knowledge.normalize(fact["value"])
            if kind == "excludes":
                exclusions.add(food)
            elif kind in ("contains", "possible", "cross_contact"):
                source = "Recorded answer"
                if record.get("scan"):
                    label = record["scan"]["products"][fact["product"]]["label"]
                    source = "Scanned product label · " + " ".join(filter(None, [label["brand"], label["name"]]))
                assertions.append(dict(kind=kind, target=food, verified=kind == "contains",
                                       source=source, evidence=record["date"]))
            elif kind in ("unknown", "contradiction"):
                unresolved = "Recorded answer needs clarification"
    if not active:
        unresolved = "Recorded answer expired. Recheck with the source"
    disputed = exclusions.intersection(edge["target"] for edge in assertions)
    if disputed:
        unresolved = "Recorded answers disagree. Recheck with the source"
        for edge in assertions:
            if edge["target"] in disputed and edge["kind"] == "contains":
                edge.update(kind="possible", verified=False)
    # Only exact, explicit exclusions can resolve a generic formulation question.
    # Never suppress positive evidence, cross-contact, or incomplete assessment states.
    return assertions, target in exclusions and not unresolved, unresolved


def text(value, maximum, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValueError("Check the response fields.")
    return value.strip()


def validate_fact(fact, answer):
    if not isinstance(fact, dict) or set(fact) != {"kind", "value", "quote"} or fact["kind"] not in FACTS:
        raise ValueError("Check the disclosed information.")
    quote = text(fact["quote"], 500, True)
    value = text(fact["value"], 100, True)
    if quote not in answer or not knowledge.clean(value):
        raise ValueError("Use an exact excerpt from the original response.")
    return dict(kind=fact["kind"], value=value, quote=quote)


def change(body, item, scope, *, delete=False):
    from . import food_label_scanner
    uid, revision = body.get("id"), body.get("revision")
    name = identity(item)
    if not scope or not knowledge.identity(item) or body.get("confirm") is not True:
        raise ValueError("Confirm the source and reviewed information.")
    if not delete and "products" in body:
        record = food_label_scanner.handle("save", body, item, scope, None)
    elif not delete:
        answer = text(body.get("answer"), 4000, True)
        day = date.fromisoformat(text(body.get("date"), 10, True))
        facts = body.get("facts")
        if (day > date.today() or body.get("source") not in SOURCES or type(body.get("complete")) is not bool
                or not isinstance(facts, list) or len(facts) > 32):
            raise ValueError("Check the source, date and selected facts.")
        analysis = body.get("analysis")
        extracted, provenance = [], None
        if analysis:
            from .food_question_jobs import analysis_for
            extracted, provenance = analysis_for(analysis, answer, scope, name)
        accepted = []
        for fact in facts:
            value = validate_fact(fact, answer)
            if value["kind"] in ("contains", "excludes", "possible", "cross_contact"):
                if knowledge.normalize(value["value"]) == knowledge.identity(item):
                    raise ValueError("A component must differ from the ingredient.")
            accepted.append(dict(value, origin="AI reviewed" if value in extracted else "manual"))
        record = dict(answer=answer, source=body["source"], date=day.isoformat(), complete=body["complete"],
                      business=text(body.get("business"), 150, True), location=text(body.get("location", ""), 200),
                      product=text(body.get("product", ""), 150), notes=text(body.get("notes", ""), 1000),
                      facts=accepted, analysis=provenance, confirmed_at=datetime.now(timezone.utc).isoformat())
    with knowledge.write() as db:
        if uid or delete:
            previous = db.execute("SELECT body FROM food_answers WHERE id=? AND revision=? AND scope=? AND ingredient=?",
                                  (uid, revision, scope, name)).fetchone()
            if not previous:
                raise ValueError("This answer has changed or is unavailable. Reopen the question.")
            old = json.loads(previous[0])
            if delete:
                if old.get("scan"):
                    food_label_scanner.update_links(db, uid, [])
                db.execute("DELETE FROM food_answers WHERE id=?", (uid,))
                return
            if bool(old.get("scan")) != bool(record.get("scan")):
                raise ValueError("Edit the label and staff answer separately.")
            if not record.get("scan"):
                record["original"] = old.get("original", old["answer"])
            if not record.get("scan") and not analysis and answer == old["answer"]:
                record["analysis"] = old.get("analysis")
                for fact in accepted:
                    for prior in old["facts"]:
                        if all(fact[k] == prior[k] for k in ("kind", "quote", "value")):
                            fact["origin"] = prior["origin"]
        uid = uid or uuid.uuid4().hex
        if record.get("scan"):
            food_label_scanner.update_links(db, uid, record["scan"]["products"])
        db.execute("INSERT OR REPLACE INTO food_answers VALUES (?,?,?,?,?)",
                   (uid, scope, name, uuid.uuid4().hex, json.dumps(record)))
