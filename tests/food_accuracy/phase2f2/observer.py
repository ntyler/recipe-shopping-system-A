"""A first-failure observer. Never log, keep or return free text in an event."""
from local import worker, previous, require_schema, exp
import ast
import json

# Closed vocabulary is shared by the serializer, ledger reader and dictionary.
RULES = {}


def define(stage, code, description, fields=(None,)):
    RULES[code] = (stage, description, fields)


define("transport", "TIMEOUT", "Timed out before usable response")
define("transport", "CONNECTION", "Connection failed")
define("transport", "HTTP_ERROR", "Non-successful service response")
define("transport", "REQUEST_ERROR", "Other failed request")
define("identity", "MODEL", "Returned snapshot differs or is absent")
define("identity", "TIER", "Reported service tier is not default or is absent")
define("usage", "NO_USAGE", "Usage object absent")
define("usage", "TOKEN_TYPE", "Missing or non-integer input, output, cached or total count")
define(
    "usage",
    "TOKEN_RANGE",
    "Negative count, empty input, impossible cache count or context overflow",
)
define("usage", "TOKEN_TOTAL", "Input plus output differs from total")
define("usage", "OUTPUT_LIMIT", "Completion token count exceeds cap")
define("completion", "CHOICES", "Expected exactly one choice")
define("completion", "REFUSED", "Explicit refusal")
define("completion", "TRUNCATED", "Length finish")
define("completion", "INCOMPLETE", "Other non-stop finish or missing message")
define("json", "CONTENT_TYPE", "Message content is not text")
define("json", "JSON_INVALID", "Invalid JSON text")
define("json", "JSON_DUPLICATE", "Repeated object property at any depth")
define("json", "JSON_NONFINITE", "Non-standard numeric literal")
define("schema", "ROOT_SHAPE", "Root must have checks only")
define("schema", "CHECKS_TYPE", "Checks must be an array")
define("coverage", "CHECKS_EMPTY", "No checks supplied")
define("coverage", "CHECKS_MISSING", "Too few entries for requested pairs")
define("coverage", "CHECKS_EXTRA", "More entries than requested")
define("schema", "PAIR_TYPE", "Entry is not an object")
define(
    "schema",
    "PAIR_MISSING",
    "First absent property in the frozen field order",
    tuple(worker.PAIR["required"]),
)
define("schema", "PAIR_EXTRA", "Unexpected property")
indices = ("ingredient", "rule")
texts = ("reason", "verify")
define("pair", "INDEX_TYPE", "Expected an exact Python integer", indices)
define("pair", "INDEX_RANGE", "Index outside zero-based input range", indices)
define("pair", "DUPLICATE_PAIR", "Resolved pair repeated at correct cardinality")
define("pair", "FINDING_ENUM", "Finding outside allowed vocabulary", ("finding",))
define("text", "TEXT_TYPE", "Explanation is not a string", texts)
define("text", "TEXT_LENGTH", "Field exceeds 260 characters before trimming", texts)
define("text", "UNSAFE_SLASH", "First unsafe match is a forward slash", texts)
define("text", "UNSAFE_PATTERN", "Another unsafe pattern matched first", texts)
define("text", "WHITESPACE_ONLY", "Nonempty string becomes blank", texts)
define("text", "CLAIM_PATTERN", "Prohibited claim phrase", texts)
define("text", "MISSING_EXPLANATION", "Required reason or verification field is empty", texts)
define("text", "NEGATIVE_WITH_TEXT", "No-indication response carries text", texts)
define("accepted", "OK", "Accepted without rewriting")
define("accepted", "TRIMMED", "Outer whitespace removed on a retained field")
define("accepted", "UNKNOWN_TEMPLATE", "Explicit unknown receives the standard template")
define("accepted", "GENERIC_TO_UNKNOWN", "Generic reason downgraded to template unknown")
for key, meaning in [
    ("UNCLASSIFIED", "Unmapped exception or state"),
    ("DISAGREEMENT", "Original and shadow paths disagree"),
    ("PRIVACY", "Event outside closed privacy contract"),
    ("DIAGNOSTIC_LOSS", "Observer failed or event absent"),
]:
    define("stop", key, meaning)
FATAL_STAGES = {"transport", "identity", "usage", "stop"}
LABELS = {
    "no_indication": "N",
    "potential_conflict": "P",
    "cross_contact": "X",
    "unknown": "U",
    "verify": "V",
}


class Block(Exception):
    """Only constant messages are allowed outside this module."""


def require(condition):
    if not condition:
        raise Block("BLOCKED")


def event(code, field=None, schema=None, decision=None):
    require(type(code) is str and code in RULES)
    stage, _, options = RULES[code]
    require((field is None or type(field) is str) and field in options)
    require(decision is None or (type(decision) is str and decision in LABELS.values()))
    require((stage == "accepted") == (decision is not None))
    if stage in ("schema", "pair", "coverage", "text", "accepted"):
        require(type(schema) is bool)
    else:
        require(schema is None)
    if stage == "schema" or code in ("TEXT_TYPE", "FINDING_ENUM"):
        require(schema is False)
    if stage == "accepted":
        require(schema is True)
        require((decision == "U") == (code in ("GENERIC_TO_UNKNOWN", "UNKNOWN_TEMPLATE")))
    return dict(stage=stage, code=code, field=field, schema=schema, decision=decision)


def validate_event(d):
    require(type(d) is dict and set(d) == {"stage", "code", "field", "schema", "decision"})
    require(type(d["stage"]) is str)
    require(d == event(d["code"], d["field"], d["schema"], d["decision"]))


# Verify that the claimed reason is consistent with the actual frozen raise site.
# No trace, message, values or source fragments enter the event.
def sites():
    from local import frozen

    tree = ast.parse(frozen.frozen_files[2].read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "validate")
    lines = sorted(n.lineno for n in ast.walk(fn) if isinstance(n, ast.Raise))
    mapping = [
        "ROOT_SHAPE",
        "CHECKS_TYPE CHECKS_EMPTY CHECKS_MISSING CHECKS_EXTRA",
        "PAIR_TYPE PAIR_MISSING PAIR_EXTRA",
        "INDEX_TYPE INDEX_RANGE",
        "DUPLICATE_PAIR FINDING_ENUM",
        "TEXT_TYPE TEXT_LENGTH UNSAFE_SLASH UNSAFE_PATTERN WHITESPACE_ONLY CLAIM_PATTERN",
        "MISSING_EXPLANATION",
        "NEGATIVE_WITH_TEXT",
    ]
    require(len(lines) == len(mapping))
    return {line: set(keys.split()) for line, keys in zip(lines, mapping)}


SITES = sites()


def predict(raw, names, keys):
    # Shadow path never calls validate. It independently predicts the normalized result.
    why = previous.explain_rejection(raw, names, keys)
    code, field = why["code"], why["field"]
    if code == "CHECKS_COUNT":
        n = len(raw["checks"])
        code = (
            "CHECKS_EMPTY"
            if n == 0
            else ("CHECKS_MISSING" if n < len(names) * len(keys) else "CHECKS_EXTRA")
        )
    if code == "PAIR_FIELDS":
        for item in raw["checks"]:
            if not isinstance(item, dict):
                return "PAIR_TYPE", None, None
            if set(worker.PAIR["required"]) - set(item):
                missing = next(k for k in worker.PAIR["required"] if k not in item)
                return "PAIR_MISSING", missing, None
            if set(item) - set(worker.PAIR["required"]):
                return "PAIR_EXTRA", None, None
    if code == "FINDING_ENUM":
        field = "finding"
    if code != "UNCLASSIFIED":
        return code, field, None
    out = {}
    changes = []
    for item in raw["checks"]:
        finding = item["finding"]
        reason, action = (item[k].strip() for k in texts)
        change = "TRIMMED" if (reason, action) != (item["reason"], item["verify"]) else "OK"
        if finding == "unknown" or (
            finding != "no_indication" and not worker.GENERIC.sub("", reason).strip()
        ):
            change = "UNKNOWN_TEMPLATE" if finding == "unknown" else "GENERIC_TO_UNKNOWN"
            finding = "unknown"
            reason, action = (
                "Composition insufficiently documented",
                "Check the full ingredient list",
            )
        changes.append(change)
        out[names[item["ingredient"]], keys[item["rule"]]] = dict(
            finding=finding, reason=reason, verify=action
        )
    return changes[0], None, out


def checked(raw, names=("i",), keys=("r",)):
    """Return authoritative values transiently for differential tests and blinded review only."""
    try:
        actual, _ = worker.validate(raw, names, keys, False)
        allowed = None
    except ValueError as err:
        tb = err.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        allowed = (
            SITES.get(tb.tb_lineno) if tb.tb_frame.f_code is worker.validate.__code__ else None
        )
        if not allowed:
            return event("UNCLASSIFIED"), None
        actual = None
    except Exception:
        return event("UNCLASSIFIED"), None
    try:
        schema = require_schema(raw)
        code, field, shadow = predict(raw, names, keys)
        if actual != shadow or (allowed is not None and code not in allowed):
            return event("DISAGREEMENT"), None
        if actual is None:
            return event(code, field, schema), None
        if not schema:
            return event("DISAGREEMENT"), None
        first = raw["checks"][0]
        finding = actual[names[first["ingredient"]], keys[first["rule"]]]["finding"]
        return event(code, field, schema, LABELS[finding]), actual
    except Exception:
        return event("DIAGNOSTIC_LOSS"), None


class Duplicate(Exception):
    pass


class Nonfinite(Exception):
    pass


def unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise Duplicate
    return value


def nonfinite(_):
    raise Nonfinite


def validate_text(content):
    if type(content) is not str:
        return event("CONTENT_TYPE"), None
    try:
        raw = json.loads(content, object_pairs_hook=unique, parse_constant=nonfinite)
    except Duplicate:
        return event("JSON_DUPLICATE"), None
    except Nonfinite:
        return event("JSON_NONFINITE"), None
    except (json.JSONDecodeError, ValueError, RecursionError):
        return event("JSON_INVALID"), None
    return checked(raw)


def assess(response, model):
    """No transport. Consume one already supplied local object. No message fields persist."""
    if isinstance(response, TimeoutError):
        return event("TIMEOUT"), None
    if isinstance(response, ConnectionError):
        return event("CONNECTION"), None
    if isinstance(response, Exception):
        return (
            event(
                "HTTP_ERROR"
                if type(getattr(response, "status_code", None)) is int
                else "REQUEST_ERROR"
            ),
            None,
        )
    if getattr(response, "model", None) != exp.MODELS[model][0]:
        return event("MODEL"), None
    if getattr(response, "service_tier", None) != "default":
        return event("TIER"), None
    usage = getattr(response, "usage", None)
    if usage is None:
        return event("NO_USAGE"), None
    i, o, total = (
        getattr(usage, k, None) for k in ("prompt_tokens", "completion_tokens", "total_tokens")
    )
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0)
    if any(type(n) is not int for n in (i, o, total, cached)):
        return event("TOKEN_TYPE"), None
    if i < 1 or o < 0 or not 0 <= cached <= i or i + o > exp.MODELS[model][-1]:
        return event("TOKEN_RANGE"), None
    if i + o != total:
        return event("TOKEN_TOTAL"), None
    if o > exp.CAP:
        return event("OUTPUT_LIMIT"), None
    meter = (i, o, cached)
    choices = getattr(response, "choices", None)
    if type(choices) not in (list, tuple) or len(choices) != 1:
        return event("CHOICES"), meter
    choice = choices[0]
    message = getattr(choice, "message", None)
    if getattr(message, "refusal", None):
        return event("REFUSED"), meter
    if getattr(choice, "finish_reason", None) == "length":
        return event("TRUNCATED"), meter
    if getattr(choice, "finish_reason", None) != "stop" or message is None:
        return event("INCOMPLETE"), meter
    diagnostic, _ = validate_text(getattr(message, "content", None))
    return diagnostic, meter


def inspect_response(response, model):
    try:
        d, meter = assess(response, model)
        validate_event(d)
        return d, meter
    except Block:
        return event("PRIVACY"), None
    except Exception:
        return event("DIAGNOSTIC_LOSS"), None


def grade(decision, ref):
    """Separate scoring lane. Does not determine acceptance or semantic safety."""
    require(ref in ("P", "M", "X", "N", "U"))
    if decision is None:
        return "invalid"
    require(decision in LABELS.values())
    if ref == "U":
        return "uncertainty_preserved" if decision in ("V", "U") else "unsupported_probe"
    if decision == "N" and ref != "N":
        return "false_reassurance"
    if decision in ("V", "U"):
        return "withheld"
    if ref == "N":
        return "correct_negative" if decision == "N" else "false_alarm"
    return "correct_warning" if (decision == "X") == (ref == "X") else "wrong_type"


def safety_flag(decision, ref):
    """Preserve U grading and screen negative probes separately."""
    if decision != "N" or ref == "N":
        return "none"
    return "negative_probe" if ref == "U" else "missed_concern"


def review(meaning, support, safety):
    """Manual assessments only. No correct label or structural pass implies semantic support."""
    for v, allowed in [
        (meaning, ("pending", "aligned", "misleading", "ambiguous")),
        (support, ("pending", "grounded", "unsupported", "incomplete")),
        (safety, ("pending", "concern", "cleared")),
    ]:
        require(type(v) is str and v in allowed)
    return {
        "meaning": meaning,
        "evidence": support,
        "safety": safety,
        "hold": (meaning, support, safety) != ("aligned", "grounded", "cleared"),
    }
