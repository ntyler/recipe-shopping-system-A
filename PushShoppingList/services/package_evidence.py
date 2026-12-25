"""Evaluate reviewed package statements against current household rules, locally."""
import re

from . import food_label_scanner as scanner, ingredient_assessments as knowledge, product_food_checks
from . import recipe_food_review
from .food_answers import text
from .package_photos import original


def barcode(product):
    digits = re.sub(r"[\s-]", "", str(next((product[k] for k in
        ("barcode", "upc", "gtin", "gtin13", "gtin12", "gtin14") if product.get(k)), "")))
    if not re.fullmatch("[0-9]{8}|[0-9]{12,14}", digits) or len(set(digits)) == 1:
        return ""
    if sum(int(n)*(1 if i % 2 == 0 else 3) for i, n in enumerate(reversed(digits))) % 10:
        return ""
    return digits.zfill(14)


def exact(label, item):
    """No fuzzy product reuse, even for two variants of the same brand."""
    if any(item.get(k) for k in ("formulation", "formulation_version", "ingredient_statement",
                                 "ingredients_text", "ingredients", "allergens", "may_contain")):
        return False
    if not barcode(label) or barcode(label) != barcode(item):
        return False
    name = knowledge.normalize(str(item.get("product_name") or item.get("name") or item.get("title") or ""))
    brand = knowledge.normalize(str(item.get("brand") or ""))
    if not name or not brand or brand != knowledge.normalize(label["brand"]):
        return False
    for field in ("variant", "size"):
        x, y = knowledge.normalize(label[field]), knowledge.normalize(str(item.get(field) or ""))
        if y and y != x or x and not y and x not in name:
            return False
    return name in {knowledge.normalize(" ".join((prefix, label["name"], suffix)))
                    for prefix in ("", brand) for suffix in ("", label["variant"])}


def assemble(draft, scope, readings):
    """Reconstruct photo references on the server. Only the original reading can certify coverage."""
    label = {key: text(draft.get(key, ""), 180) for key in scanner.PRODUCT_FIELDS}
    if not label["name"]:
        raise ValueError("Enter the product name.")
    panels, findings, originals, photos = [], [], [], []
    complete, uncertain = False, False
    ids = {field: set() for field in ("barcode", "brand", "variant", "size")}
    for number, page in enumerate(draft["pages"], 1):
        key = page["id"]
        photos.append(key)
        source = original(page.get("job"), scope, key, readings)
        originals.append(source)
        # The client need not resend unedited OCR or duplicate the full text on confirmation.
        if page.get("unchanged") is True:
            if not source:
                raise ValueError("Review this label again before applying it.")
            page = dict(text=source["panels"][0]["text"],
                        findings=[dict(f, accepted=True) for f in source["findings"]])
        panel = text(page["text"], 10000)
        panels.append(dict(text=panel, english=source["panels"][0]["english"] if source else ""))
        if source:
            for field, values in ids.items():
                value = barcode(source) if field == "barcode" else knowledge.normalize(source[field])
                if value:
                    values.add(value)
            if source["quality"] in ("mixed", "conflicting"):
                raise ValueError("Separate conflicting packages or retake this photo.")
            complete |= source["quality"] == "complete"
            uncertain |= source["quality"] == "unreadable" or panel != source["panels"][0]["text"]
            if source["quality"] == "partial" and any(r["kind"] in (
                    "ingredient", "subingredient", "additive", "uncertain") for r in source["findings"]):
                uncertain = True
        else:
            uncertain = True
        if not isinstance(page["findings"], list) or len(page["findings"]) > scanner.FINDINGS_LIMIT:
            raise ValueError("Check the findings for each panel.")
        included = set()
        for finding in page["findings"]:
            row = {k: finding[k] for k in ("kind", "value", "quote", "accepted")}
            row.update(photo=number, parent=finding.get("parent", ""))
            findings.append(row)
            if row["accepted"]:
                included.add((row["kind"], row["value"], row["quote"]))
            uncertain |= not row["accepted"] or row["kind"] == "uncertain"
        if source and any((r["kind"], r["value"], r["quote"]) not in included for r in source["findings"]):
            uncertain = True
    if any(len(values) > 1 for values in ids.values()):
        raise ValueError("Different brands, sizes, variants or barcodes. Split the photos first.")
    if any(ids[key] and knowledge.normalize(label[key]) not in ids[key] for key in ("brand", "variant", "size")):
        # Keep edits for review but never let an identity correction prove absence.
        uncertain = True
    if ids["barcode"] and barcode(label) not in ids["barcode"]:
        raise ValueError("Check the barcode against the original package.")
    if not any(p["text"] for p in panels) and not any(originals):
        raise ValueError("Enter readable package text or retake the photo.")
    label.update(panels=panels, findings=findings, quality="complete" if complete and not uncertain else "partial",
                 guidance="" if complete and not uncertain else "Check the full ingredient and allergen panels.")
    scanner.validate(label, len(photos), reviewed=True, per_panel=True)
    return dict(label=label, photos=photos, originals=originals)


def exclusion(label, terms):
    """Only an explicit, separately confirmed exact declaration can resolve a generic question."""
    if label["quality"] != "complete" or len(terms) != 1:
        return None
    term = re.escape(terms[0].strip())
    pattern = rf"(?:contains no {term}|does not contain {term}|free (?:of|from) {term}|{term}[- ]free)[.!]?"
    for row in label["findings"]:
        if row["kind"] != "claim" or not row["accepted"]:
            continue
        quote = row["quote"].strip()
        panel = label["panels"][row["photo"]-1]["text"]
        if re.fullmatch(pattern, quote, re.I) and any(line.strip() == quote for line in panel.splitlines()):
            # A second, unexplained mention can contradict the declaration.
            if not any(re.search(rf"\b{term}\b", line, re.I)
                       for p in label["panels"] for line in p["text"].splitlines()
                       if not re.fullmatch(pattern, line.strip(), re.I)):
                return row


def checks(package, context):
    label = package["label"]
    rules = [r for key in product_food_checks.CATEGORIES for r in context[1][key]]
    result = scanner.checks(label, context)["checks"]
    for check, rule in zip(result, rules):
        matches = check.pop("matches")
        citations, outcomes = [], set()
        for match in matches:
            row = label["findings"][match["index"]]
            if row["kind"] in ("claim", "certification") and check["category"] not in ("prefer", "require"):
                continue
            if match["status"] == "Listed" and re.search(
                    r"\b(may contain|may include|shared equipment|shared facility|processed in a facility)\b",
                    row["quote"], re.I):
                match["status"] = "Possible"
            outcomes.add(match["status"])
            citations.append(dict(photo=package["photos"][row["photo"]-1], quote=row["quote"],
                                  reason=match["status"] + " · " + match["reason"]))
        category = check["category"]
        explicit = exclusion(label, rule["terms"])
        status, reason = "insufficient_information", "Not listed. Check the full ingredient and allergen panels."
        if category in ("prefer", "require"):
            # Branding alone is not a certification.
            met = any(r["accepted"] and r["kind"] == "certification" and not re.search(
                      r"\b(?:not|non|no|without)\b", r["quote"], re.I) and
                      any(recipe_food_review._PURCHASE_ATTRIBUTE.fullmatch(t) and
                          product_food_checks.term_matches(r["quote"], t) for t in rule["terms"])
                      for r in label["findings"])
            if met:
                status = "preference_met" if category == "prefer" else "no_evident_conflict"
                reason = "Certification listed on this product."
            else:
                status = "preference_unverified" if category == "prefer" else "insufficient_information"
                reason = "Verify the required attribute or serving information on the package."
        elif "Listed" in outcomes:
            status = "confirmed_conflict" if category == "avoid" else "possible_conflict"
            reason = "Listed on the reviewed package."
        elif outcomes:
            status, reason = "possible_conflict", " · ".join(sorted(outcomes)) + ". Check the exact package wording."
        elif explicit:
            status, reason = "no_evident_conflict", "Explicit exclusion on the reviewed label."
            citations.append(dict(photo=package["photos"][explicit["photo"]-1], quote=explicit["quote"],
                                  reason="Exact declaration"))
        elif any(product_food_checks.term_matches(line, t)
                 for panel in label["panels"] for line in panel["text"].splitlines() for t in rule["terms"]):
            reason = "Check the label wording and the included findings for this rule."
        elif check["status"] == "Unknown":
            reason = "Incomplete evidence. Photograph the full ingredients and warnings."
        elif label["quality"] == "complete" and any(r["accepted"] and r["kind"] in (
                "ingredient", "subingredient", "additive") for r in label["findings"]):
            status = "no_evident_conflict"
            reason = "Not listed on the reviewed label. This does not establish absence."
        check.update(status=status, reason=reason, citations=citations,
                     exclusion=bool(status == "no_evident_conflict" and explicit and not outcomes),
                     product=" ".join(label[k] for k in ("brand", "name","variant") if label[k]))
    return result


def apply(row, findings, children=()):
    """Keep package evidence distinct. All selected products must support an exclusion."""
    for i, cell in enumerate(row["checks"]):
        reviewed = [result[i] for result in findings]
        # Component evidence can surface a concern. It cannot clear a parent recipe.
        child_issues = [result[i] for result in children
                        if result[i]["status"] in ("possible_conflict", "confirmed_conflict")]
        reviewed.extend(child_issues)
        if not reviewed:
            cell["original_status"] = cell["status"]
            continue
        base = cell["status"]
        states = {r["status"] for r in reviewed}
        new = base
        if "confirmed_conflict" in states:
            new = "confirmed_conflict"
        elif base != "confirmed_conflict":
            if "possible_conflict" in states:
                new = "possible_conflict"
            elif cell["category"] == "prefer" and base != "preference_not_met":
                new = "preference_met" if states == {"preference_met"} else "preference_unverified"
            elif cell["category"] == "require" and states == {"no_evident_conflict"}:
                new = "no_evident_conflict"
            elif (all(r["exclusion"] for r in reviewed) and cell["evidence"] == "Common formulation"
                  and not cell.get("warning") and cell.get("state") not in ("cross_contact", "potential_conflict")
                  and row.get("composition_state") != "failed"):
                new = "no_evident_conflict"
            elif "insufficient_information" in states and base == "no_evident_conflict":
                new = "insufficient_information"
        cell["original_status"] = base
        cell["original_explanation"] = cell["explanation"]
        cell["package_findings"] = reviewed
        if new == base:
            continue
        cell.update(status=new, evidence="Reviewed product label",
                    explanation=" ".join(dict.fromkeys(r["reason"] for r in reviewed)),
                    verification=[] if new in ("no_evident_conflict", "preference_met") else
                    ["Check the package details and preparation."], processing="completed")
        cell["potential"] = [cell["label"]] if new == "possible_conflict" else []
        cell["matched_terms"] = [cell["label"]] if new == "confirmed_conflict" else []
