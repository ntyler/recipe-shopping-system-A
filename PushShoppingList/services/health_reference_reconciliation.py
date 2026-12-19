"""Reconcile validated reference findings with an administrator's draft. No model or library writes."""
from datetime import datetime, timezone

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai, health_reference_evidence as evidence
from PushShoppingList.services import health_reference_source as source

TEXT = ("description", "dietary", "notes")
NAMES = ("aliases", "abbreviations")
LIMITS = {**source.FIELDS, **ai.LIMITS}
REASONS = {
    "missing": "This field is blank. The reference supplies a value.",
    "enhancement": "The cited text adds information. Keep the current wording if it already covers your needs.",
    "update": "The article indicates a material difference. Compare both versions before updating.",
    "correction": "The review found a direct contradiction. Check the cited passages before choosing.",
    "compare": "The source offers an alternative. There is insufficient evidence to recommend replacing the current value.",
    "add": "This additional name appears in the cited text.",
    "metadata": "The source value differs from your entry. Check the original before replacing it.",
}


def current(row, url, field):
    if field in ai.PUBLIC:
        return row[field]
    return row.get("reference_details", {}).get(url, {}).get(field) or ""


def same(a, b):
    return source.normalize(a).casefold() == source.normalize(b).casefold()


def _supplementary(row, url, page, report):
    """A missing mention of an existing name is inconclusive, never a proposed removal."""
    findings = []
    relevant = report.get("checks", {}).get("relevance", {}).get("status") == "supported"
    for field in (*NAMES, "dietary", "notes"):
        value = current(row, url, field)
        if not value:
            if field != "notes" and not any(item["field"] == field for item in report["suggestions"]):
                findings.append(dict(field=field, status="not_applicable", passage_ids=[],
                                     explanation="No saved value or supported addition to review. This field is optional."))
            continue
        for text in value if field in NAMES else [value]:
            ids = []
            if relevant:
                if field in NAMES:
                    ids = [pid for pid, p in page["passages"].items() if evidence.mentions(
                        p["text"], text, field == "abbreviations")][:1]
                else:
                    ids = ai.matching_passages(text, page)
            status = "supported" if ids else "unknown" if relevant else "skipped"
            finding = dict(field=field, status=status, passage_ids=ids)
            if field in NAMES:
                finding["term"] = text
            findings.append(finding)
            for pid in ids:
                report.setdefault("citations", {})[pid] = page["passages"][pid]
    return findings


def _merge(item, old, new, page):
    # Never splice a sentence out of its context or trust a model-authored merge.
    # Only complete article passages can be offered as a verified combined excerpt.
    if not old or not new or not set(new).issubset(item["passage_ids"]):
        return "Only complete source excerpts can be merged. Edit manually and recheck the result."
    ids = list(dict.fromkeys(old + new))
    text = " ".join(page["passages"][pid]["text"] for pid in ids)
    if len(ids) > 3 or len(text) > LIMITS[item["field"]]:
        return f"Both excerpts together exceed the limit of {LIMITS[item['field']]} characters or three passages. Edit manually."
    item["merge"] = dict(value=text, passage_ids=ids)
    return ""


def _compare(item, row, url, page, report):
    field, value = item["field"], item["value"]
    old = current(row, url, field)
    verdict = report.get("checks", {}).get(field, {}).get("status")
    relation = item.get("relation")
    old_ids = ai.matching_passages(old, page) if field in TEXT else []
    new_ids = ai.matching_passages(value, page) if old_ids else []
    if field in NAMES:
        action = "add"
    elif not old:
        action = "missing"
    elif same(value, old):
        return False
    elif field in ("category", "description") and verdict == "supported":
        # A verified field needs no replacement just because the source uses different words.
        return False
    elif field in source.FIELDS:
        action = "metadata"
    elif verdict == "conflict":
        action = "correction"
    elif relation == "equivalent" and (verdict == "supported" or old_ids):
        return False
    elif new_ids and set(new_ids).issubset(old_ids):
        return False
    elif relation in ("complementary", "update") and (field in ai.PUBLIC or field == "dietary" and old_ids):
        action = "enhancement" if relation == "complementary" else "update"
    else:
        action = "compare"
    item.update(recommendation=action, reason=REASONS[action], validation="source" if field in source.FIELDS
                else "term" if field in NAMES else "excerpt" if any(
                    page["passages"][pid]["text"] == value for pid in item["passage_ids"]) else "summary")
    if field in TEXT and old:
        if action == "enhancement":
            item["merge_error"] = _merge(item, old_ids, new_ids, page)
            for pid in item.get("merge", {}).get("passage_ids", []):
                report["citations"][pid] = page["passages"][pid]
        else:
            item["merge_error"] = "Only complementary, source-matched excerpts can be merged. Edit manually if needed."
    return True


def context(row):
    return library.revision([row["name"], row["kind"]])


def _already_decided(item, value, decisions):
    if item["recommendation"] == "correction":
        return False
    for change in decisions:
        if change["field"] != item["field"]:
            continue
        if value != change["previous"] and value != change["final"]:
            return False
        if change["recommendation"] != item["recommendation"]:
            continue
        if same(item["value"], change["proposed"]):
            return True
    return False


def reconcile(row, url, page, report, decisions=()):
    if report.get("checks"):
        report["supplementary"] = _supplementary(row, url, page, report)
    report["excluded"] = [d for d in report["diagnostics"] if d.get("excluded")]
    retained, handled = [], []
    for item in report.get("suggestions", []):
        field = item["field"]
        if not _compare(item, row, url, page, report):
            continue
        if _already_decided(item, current(row, url, field), decisions):
            handled.append(field)
        else:
            retained.append(item)
    report.update(suggestions=retained, handled=handled)
    report["overall"] = overall(report)
    report["summary"] = summary(report, row["name"])


def summary(report, name):
    """Count only current findings. A recovered attempt is not an outstanding failure."""
    checks = {key: item for key, item in report.get("checks", {}).items() if key in ai.CHECKS}
    counts = {key: sum(c["status"] == key for c in checks.values()) for key in ai.VERDICTS}
    metadata = report.get("metadata", {})
    problems = report.get("problems", {})
    status = report["content_status"]
    technical = len(problems) or int(status in ("failed", "unavailable", "unverified"))
    if status in ("skipped", "pending"):
        action = ""
    elif counts["conflict"]:
        action = "Compare the conflicting passages with the current entry before changing it."
    elif technical:
        action = "Some checks did not finish. Review the details and retry the failed checks."
    elif checks.get("name", {}).get("status") == "indirect" and checks.get("relevance", {}).get("status") == "supported":
        action = f"This source is relevant. To verify the name, add a reference that explicitly names {name}."
    elif counts["indirect"] or counts["unknown"] or status == "insufficient":
        action = "The source provides limited evidence. Check a more specific reference for the unresolved fields."
        gaps = [c.get("recommended_action") for c in checks.values() if c.get("requires_human_review")]
        if len(gaps) == 1 and gaps[0]:
            action = gaps[0]
    elif counts["not_applicable"]:
        action = "Some fields are blank. Review suggested additions before filling them in."
    elif report.get("truncated"):
        action = "Check the full article before relying on this review."
    else:
        action = ""
    return dict(core=counts, total=len(ai.CHECKS), technical=technical, action=action,
                metadata_available=sum(bool(m.get("value")) for m in metadata.values()),
                metadata_total=len(metadata), proposals=len(report.get("suggestions", [])))


def overall(report):
    status = report.get("content_status")
    checks = report.get("checks", {})
    recommendations = {s.get("recommendation") for s in report.get("suggestions", [])}
    if not report.get("accessible") or report.get("source_status") == "duplicate":
        return "source_unavailable"
    if status == "pending":
        return "pending"
    if any(c["status"] == "conflict" for c in checks.values()):
        return "conflict"
    if status == "unavailable":
        return "ai_unavailable"
    if status == "insufficient":
        return "insufficient"
    if status in ("failed", "unverified", "partial") or report.get("truncated"):
        return "partial"
    if status == "skipped":
        return "metadata" if report.get("metadata") else "checked"
    if status != "supported" or any(checks.get(key, {}).get("status") != "supported" for key in ai.CHECKS):
        return "attention"
    if "update" in recommendations:
        return "update"
    if "metadata" in recommendations or report.get("changed") or any(
            m["state"] == "conflict" for m in report.get("metadata", {}).values()):
        return "attention"
    if recommendations or report.get("metadata_status") in ("missing", "partial"):
        return "enhanced"
    return "verified"


def decision(row, url, result, accepted, choices):
    """Build the audit record from server-side proposals. Selections are draft decisions only."""
    items = result["suggestions"]
    indices = range(len(items))
    if any(type(i) is not int or i not in indices for i in accepted) or len(set(accepted)) != len(accepted):
        raise ValueError("Unknown or duplicate suggestion.")
    if not isinstance(choices, dict) or not set(choices).issubset({str(i) for i in accepted}):
        raise ValueError("Check the selected actions.")
    changes = []
    for index, item in enumerate(items):
        field, proposed = item["field"], item["value"]
        old = current(row, url, field)
        change = choices.get(str(index), {})
        if not isinstance(change, dict):
            raise ValueError("Invalid action.")
        action = change.get("action", "add" if field in NAMES else "replace") if index in accepted else "keep"
        ids = item.get("passage_ids", [])
        validation = item.get("validation", "unverified")
        if action == "keep" and index not in accepted:
            final, validation = old, "unchanged"
        elif action == "merge" and field in TEXT and item.get("merge"):
            ids = item["merge"]["passage_ids"]
            final = " ".join(result["citations"][pid]["text"] for pid in ids)
            if final != item["merge"]["value"] or change.get("value") != final:
                raise ValueError("This merge no longer matches the source. Review the article again.")
            final = library._text(final, LIMITS[field])
            validation = "combined"
        elif action == "manual" and field not in NAMES:
            final = library._text(change.get("value"), LIMITS[field])
            if field == "source_date":
                library.source_date(final, datetime.now(timezone.utc).date())
            validation = "recheck"
        elif action == ("add" if field in NAMES else "replace") and change.get("value", proposed) == proposed:
            final = proposed if field not in NAMES else [*old, proposed]
        else:
            raise ValueError("This action is unavailable for the selected field.")
        changes.append(dict(field=field, previous=old, proposed=proposed, final=final, action=action,
                            recommendation=item.get("recommendation", "compare"), passage_ids=ids,
                            validation=validation))
    return dict(accepted=accepted, rejected=[i for i in indices if i not in accepted], changes=changes,
                context=context(row), stage="draft")
