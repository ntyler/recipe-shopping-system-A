"""Administrator-selected limits for health reference reviews."""
import json

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai
from PushShoppingList.services import openai_model_health as health, openai_model_service as models


DEFAULTS = dict(secondary="", escalate=False, automatic=False, attempts=2, searches=3)


def choices(primary):
    """Use the same cached account catalog and quality order as AI Model Management."""
    catalog = models.openai_model_list(cache_only=True)
    family = health.BASE_MODELS.get(primary, primary)
    if family not in health.QUALITY or health.assess(primary, "structured", catalog)["status"] != "Supported":
        return []
    higher = health.QUALITY[:health.QUALITY.index(family)]
    return sorted(name for name in catalog["models"]
                  if health.BASE_MODELS.get(name, name) in higher
                  and health.assess(name, "structured", catalog)["status"] == "Supported")


def _read(db):
    # The monitoring table stores singleton configuration documents. Row 1 is the scheduler.
    row = db.execute("SELECT settings FROM monitoring WHERE id=2").fetchone()
    return {**DEFAULTS, **(json.loads(row[0]) if row else {})}


def active(db, primary):
    values = _read(db)
    if not values["escalate"] or values["secondary"] not in choices(primary):
        values.update(secondary="", escalate=False)
    return values


def preview(values, primary, count):
    calls = values["attempts"]
    fallback = values["secondary"] if values["escalate"] else ""
    prices = [ai.estimate(primary)]
    if calls > 1:
        prices.append(ai.estimate(fallback or primary))
    return dict(max_calls=count * calls, secondary=fallback,
                estimated_with_retry=round(count * sum(prices), 5) if None not in prices else None)


def configure(db, payload):
    primary = ai.model()
    options = choices(primary)
    if "settings" in payload:
        db.execute("BEGIN IMMEDIATE")
    saved = _read(db)
    if "settings" in payload:
        values = payload["settings"]
        if payload.get("revision") != library.revision([saved, primary]):
            raise library.StaleLibrary
        if (not isinstance(values, dict) or values.keys() != DEFAULTS.keys()
                or any(type(values[k]) is not type(v) for k, v in DEFAULTS.items())
                or values["attempts"] not in (1, 2) or values["searches"] not in (1, 2, 3)):
            raise ValueError("Choose one or two attempts and up to three candidate articles.")
        if values["secondary"] and values["secondary"] not in options:
            raise ValueError("Refresh AI Model Management and select a supported, higher-capability model.")
        if values["escalate"] and (values["attempts"] < 2 or not values["secondary"]):
            raise ValueError("Escalation requires a secondary model and two attempts.")
        db.execute("INSERT OR REPLACE INTO monitoring(id,settings) VALUES(2,?)", (json.dumps(values),))
        saved = values
    return dict(settings=saved, revision=library.revision([saved, primary]), primary=primary,
                models=options, prices={name: ai.estimate(name) for name in [primary, *options]})
