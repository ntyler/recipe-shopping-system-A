"""Evaluation-only observer. Only enums and booleans can leave the diagnostic path."""
from enum import Enum
from math import isfinite
from isolated import SCHEMA, worker, knowledge


class Code(str, Enum):
    OK = "OK"
    UNKNOWN_TEMPLATE = "UNKNOWN_TEMPLATE"
    DOWNGRADED = "GENERIC_TO_UNKNOWN"
    ROOT = "ROOT_SHAPE"
    LIST = "CHECKS_TYPE"
    COUNT = "CHECKS_COUNT"
    FIELDS = "PAIR_FIELDS"
    INDEX_TYPE = "INDEX_TYPE"
    INDEX_RANGE = "INDEX_RANGE"
    DUPLICATE = "DUPLICATE_PAIR"
    FINDING = "FINDING_ENUM"
    TEXT = "TEXT_TYPE"
    LENGTH = "TEXT_LENGTH"
    UNSAFE = "UNSAFE_PATTERN"
    SLASH = "UNSAFE_SLASH"
    CLAIM = "CLAIM_PATTERN"
    BLANK = "WHITESPACE_ONLY"
    EMPTY = "MISSING_EXPLANATION"
    NEGATIVE = "NEGATIVE_WITH_TEXT"
    UNCLASSIFIED = "UNCLASSIFIED"


def conforms(x, schema=SCHEMA):
    """Narrow check of the exact subset used in pair-v1, not a general JSON Schema engine."""
    kind = schema["type"]
    if kind == "object":
        return (
            isinstance(x, dict)
            and set(x) == set(schema["required"])
            and all(conforms(x[k], s) for k, s in schema["properties"].items())
        )
    if kind == "array":
        return isinstance(x, list) and all(conforms(a, schema["items"]) for a in x)
    if kind == "integer":
        return type(x) is int or (type(x) is float and isfinite(x) and x.is_integer())
    assert kind == "string"
    return isinstance(x, str) and ("enum" not in schema or x in schema["enum"])


def event(code, field=None):
    if not isinstance(code, Code) or field not in (None, "ingredient", "rule", "reason", "verify"):
        raise ValueError("Unknown diagnostic value")
    return {"code": code.value, "field": field}


def explain_rejection(result, names, keys):
    """First failed condition, in the original validator's order. No message parsing."""
    if not isinstance(result, dict) or set(result) != {"checks"}:
        return event(Code.ROOT)
    checks = result["checks"]
    if not isinstance(checks, list):
        return event(Code.LIST)
    if len(checks) != len(names) * len(keys):
        return event(Code.COUNT)
    seen = set()
    for item in checks:
        if not isinstance(item, dict) or set(item) != set(worker.PAIR["required"]):
            return event(Code.FIELDS)
        for field in ("ingredient", "rule"):
            if type(item[field]) is not int:
                return event(Code.INDEX_TYPE, field)
        for field, values in (("ingredient", names), ("rule", keys)):
            if not 0 <= item[field] < len(values):
                return event(Code.INDEX_RANGE, field)
        pair = names[item["ingredient"]], keys[item["rule"]]
        if pair in seen:
            return event(Code.DUPLICATE)
        seen.add(pair)
        finding = item["finding"]
        if finding not in worker.FINDINGS:
            return event(Code.FINDING)
        for field in ("reason", "verify"):
            value = item[field]
            if not isinstance(value, str):
                return event(Code.TEXT, field)
            if len(value) > 260:
                return event(Code.LENGTH, field)
            match = knowledge.UNSAFE.search(value)
            if match:
                if match.group(0) == "/":
                    return event(Code.SLASH, field)
                return event(Code.UNSAFE, field)
            if value and not value.strip():
                return event(Code.BLANK, field)
            if worker.CLAIM.search(value):
                return event(Code.CLAIM, field)
            if finding in ("potential_conflict", "cross_contact", "verify") and not value.strip():
                return event(Code.EMPTY, field)
        if finding == "no_indication" and (item["reason"].strip() or item["verify"].strip()):
            return event(Code.NEGATIVE, "reason" if item["reason"].strip() else "verify")
    return event(Code.UNCLASSIFIED)


def observe(raw, names=("synthetic",), keys=("r",)):
    """Shadow only. Preserve the frozen validator's decision even if classification fails."""
    try:
        normalized, _ = worker.validate(raw, names, keys, False)
    except ValueError:
        try:
            diagnostic = explain_rejection(raw, names, keys)
        except Exception:
            diagnostic = event(Code.UNCLASSIFIED)
        return dict(accepted=False, **diagnostic)
    except Exception:
        return dict(accepted=False, **event(Code.UNCLASSIFIED))
    code = Code.OK
    for item in raw["checks"]:
        key = names[item["ingredient"]], keys[item["rule"]]
        if normalized[key]["finding"] == "unknown":
            if item["finding"] != "unknown":
                code = Code.DOWNGRADED
                break
            code = Code.UNKNOWN_TEMPLATE
    return dict(accepted=True, **event(code))
