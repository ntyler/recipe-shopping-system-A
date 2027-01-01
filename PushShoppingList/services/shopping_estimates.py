"""Account-scoped shopping display decisions, separate from demand and retail packages."""
import re

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer

from . import meal_plan_shopping_service as plans
from . import shopping_list_service as shopping
from . import shopping_totals as totals
from . import shopping_workspace as workspace
from . import shopping_estimate_ai as ai, shopping_review_rules as rules
from .recipe_quantity_service import format_fraction
from .shopping_yields import YIELDS

UNRESOLVED = ("partial", "review")
STALE = "Quantities changed. Reopen the list and try again."


class InvalidQuantity(ValueError):
    """Identify the affected editor, even if its disclosure is closed."""

    def __init__(self, row, error):
        self.quantity_id = row["quantity_id"]
        super().__init__(f'{row["name"]} — {error}')


def quantity_key(row, list_id):
    return workspace.key(list_id, row["name"], sorted(row.get("ids") or row.get("members") or [row["name"]]))


def decision(row, primary):
    """Keep the strict snapshot for old readers and a stable key for saved approvals."""
    saved = dict(basis=row["_basis"], primary=primary)
    if row.get("_requirements"):
        saved["requirements"] = row["_requirements"]
    return saved


def project(rows, list_id, document, *, editing=False):
    """A saved approval can survive a reorder. A pending edit still needs the exact snapshot."""
    decisions = document.get("quantity_decisions", {}).get(list_id, {})
    for row in rows:
        if not row.get("primary"):
            continue
        item = quantity_key(row, list_id)
        row["quantity_id"] = item
        requirements = row.pop("quantity_requirements", None)
        if list_id != "current":
            requirements = None
        basis = row.pop("quantity_basis", None)
        if not basis:
            # Exact totals can also have a shopper-selected purchase quantity.
            basis = workspace.key(row["name"], row.get("totals"), row["sources"])
        saved = decisions.get(item)
        if saved:
            # Prefer the original inputs over a matching rounded display. Older
            # approvals only carry the exact snapshot and must still match it.
            matches = (saved["requirements"] == requirements if saved.get("requirements")
                       else saved["basis"] == basis)
            if not matches:
                saved = None
        if editing:
            row["_basis"] = basis
            row["_requirements"] = requirements
            row["_original"] = row["primary"]
        version_basis = (basis, requirements) if requirements else basis
        row["quantity_version"] = workspace.key(item, version_basis, saved)
        if row["primary"]["status"] in UNRESOLVED:
            hint = rules.guidance(row, list_id)
            if hint:
                row["review_hint"] = hint
        if saved:
            row["calculated"] = row["primary"]
            row["primary"] = saved["primary"]
            # An accepted whole-onion purchase can now have an exact fractional
            # count after a recipe edit. Keep that approval available to recheck.
            if (list_id == "current" and row["primary"].get("method") == "purchase"
                    and row["primary"]["status"] == "accepted" and row["calculated"]["status"] == "exact"
                    and totals.identity(row["name"]) == "onion"):
                row["calculated"] = dict(row["calculated"], recheck_purchase=True)


def _rows(list_id, document, *, only=None, inputs=None):
    record = next((r for r in document["lists"] if r["id"] == list_id), None)
    if list_id == "current":
        packages = (record or {}).get("packages", {}).values()
        rows = list(workspace.current_rows(shopping.load_items(), list(packages)))
        workspace.include_current_amounts(rows, document=document, editing=True, only=only, inputs=inputs)
    else:
        if not record:
            raise plans.ShoppingPlanError("This shopping list is unavailable.", 404)
        contributions = record.get("contributions", [])
        rows = totals.saved_groups(plans._aggregate(contributions), contributions, inputs=inputs)
        project(rows, list_id, document, editing=True)
    return {row["quantity_id"]: row for row in rows if row.get("quantity_id")}


def _manual(row, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 60:
        raise ValueError("Enter a positive total and a supported unit.")
    text = text.strip()
    profile = YIELDS.get(totals.identity(row["name"]))
    if profile and re.fullmatch(r"[1-9]\d{0,5}\s*" + re.escape(profile.purchase) + "s?", text, re.I):
        count = int(re.match(r"\d+", text)[0])
        display = f"{count} {profile.purchase}" + ("s" if count != 1 else "")
    else:
        pair = totals._parse(text, row["name"])
        if not pair or pair[0] > 1000000:
            raise ValueError("Use a positive number and a supported unit, such as 2 each or 1 1/2 cups.")
        number, unit = pair
        if not unit and not totals._countable(row["name"]):
            raise ValueError("Include a unit such as each, cup, g or bottle.")
        if not unit and row["name"].lower().endswith((" clove", " cloves")):
            unit = "clove"
        display = totals._compact(totals._format(unit, number, [unit])) if unit else format_fraction(number)
    return dict(status="manual", display=display, entry=text, explanation="Manual shopping total. Replaces the calculated amount for this list.")


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="shopping-quantity-proposal-v2")


def _decision(change, row, viewer, list_id):
    action = change.get("kind")
    if action == "clear" and row["primary"]["status"] in ("manual", "accepted"):
        return None
    if action == "manual":
        return _manual(row, change.get("entry"))
    if action in ("combine", "separate"):
        if not row.get("combination") or row.get("qualification"):
            raise ValueError("Complete the missing quantities first.")
        if action == "combine" and not row.get("combined_quantity"):
            raise ValueError("These units cannot be combined. Keep them separate or set a total.")
        separate = action == "separate"
        return dict(status="manual", mode=action,
                    display=" + ".join(row["totals"]) if separate else row["combined_quantity"],
                    explanation="Kept separate for this list." if separate else "Combined for this list.")
    if action != "accept" or not isinstance(change.get("proposal"), str):
        raise ValueError("Choose a valid quantity action.")
    try:
        data = _signer().loads(change["proposal"], max_age=1800)
    except BadData:
        raise workspace.Changed("This suggestion expired. Estimate again.") from None
    if data["scope"] != [viewer, list_id, row["quantity_id"], row["quantity_version"]]:
        raise workspace.Changed(STALE)
    return data["primary"]


def _apply(viewer, list_id, changes):
    if not isinstance(changes, list) or not changes:
        raise ValueError("Select at least one quantity.")
    with shopping.SHOPPING_LIST_LOCK, plans.SHOPPING_PLAN_LOCK:
        document = plans.load_shopping_plans()
        rows = _rows(list_id, document)
        decisions = document.setdefault("quantity_decisions", {}).setdefault(list_id, {})
        modified = set()
        inferred, context_versions = {}, {}
        for change in changes:
            if not isinstance(change, dict) or not isinstance(change.get("id"), str):
                raise ValueError("Invalid shopping quantity.")
            item = change["id"]
            row = rows.get(item)
            if (not row or item in modified or not row.get("quantity_version")
                    or row["quantity_version"] != change.get("version")):
                raise workspace.Changed(STALE)
            modified.add(item)
            try:
                primary = _decision(change, row, viewer, list_id)
            except workspace.Changed:
                raise
            except ValueError as error:
                raise InvalidQuantity(row, error) from error
            if primary and primary.get("method") in {"recipe", "rice", "purchase"}:
                inferred[item] = primary
            if primary and "_usage" in primary:
                context_versions[item] = primary.pop("_usage")
            if primary:
                decisions[item] = decision(row, primary)
            else:
                decisions.pop(item, None)
        # Instructions and original ingredient amounts can change independently
        # of the shopping quantities. Revalidate this evidence before saving.
        if inferred or context_versions:
            from .shopping_recipe_analysis import Review
            checked = Review({item: rows[item] for item in inferred.keys() | context_versions.keys()},
                             current=list_id == "current")
            if (checked.offers != inferred or any(checked.version(item) != version
                                                   for item, version in context_versions.items())):
                raise workspace.Changed(STALE)
        plans._save(document)
        # The unmodified requirements are still current under the same locks.
        for item in modified:
            row = rows[item]
            row["primary"] = row["_original"]
            row["quantity_basis"] = row["_basis"]
            row["quantity_requirements"] = row.get("_requirements")
            project([row], list_id, document)
        return dict(rows=[_public(rows[item]) for item in modified])


def _public(row):
    return {k: v for k, v in row.items() if not k.startswith("_")}


def handle(viewer, body):
    list_id = body.get("list")
    if not isinstance(list_id, str) or not list_id:
        raise ValueError("Choose a shopping list.")
    if body.get("action") == "review_sources":
        from .shopping_quantity_review import save
        return save(list_id, body)
    if body.get("action") == "apply":
        return _apply(viewer, list_id, body.get("changes"))
    if body.get("action") in ("unit_review", "unit_apply", "unit_undo"):
        from . import shopping_unit_cleanup
        document = plans.load_shopping_plans()
        if list_id != "current" and not any(row["id"] == list_id for row in document["lists"]):
            raise plans.ShoppingPlanError("This shopping list is unavailable.", 404)
        rows = None if body.get("scope") == "library" else _rows(list_id, document)
        return shopping_unit_cleanup.handle(viewer, body, rows)
    if body.get("action") == "review":
        # Restoring a dock never requests suggestions or modifies the active list.
        from .shopping_quantity_audit import grouped_rows
        rows, _ = grouped_rows(list_id)
        return {"rows": [_public(row) for row in rows.values()]}
    if body.get("action") == "quick_review" or (body.get("action") == "deep_suggest" and body.get("verify") is True):
        from .shopping_quantity_audit import check_batch
        return check_batch(viewer, list_id, body)
    if body.get("action") in ("locate", "correct"):
        from .shopping_recipe_correction import handle_source
        rows = _rows(list_id, plans.load_shopping_plans(), only=str(body.get("id")))
        return handle_source(rows, body)
    deep = body.get("action") == "deep_suggest"
    if not deep and body.get("action") != "suggest":
        raise ValueError("Unknown quantity action.")

    requested = body.get("versions")
    if deep and (not isinstance(requested, dict) or not 1 <= len(requested) <= ai.BATCH):
        raise ValueError(f"Choose up to {ai.BATCH} items for AI review.")
    rows = _rows(list_id, plans.load_shopping_plans())
    if deep and body.get("recheck") is True:
        # Only explicitly requested, previously accepted estimates. Keep the
        # current version (including the saved decision) on the signed preview.
        pending = {i: dict(r, primary=r["calculated"]) for i, r in rows.items()
                   if i in requested and r["primary"]["status"] == "accepted"
                   and (r.get("calculated", {}).get("status") in UNRESOLVED
                        or r.get("calculated", {}).get("method") == "ingredient_weight"
                        or r.get("calculated", {}).get("recheck_purchase"))}
    else:
        pending = {i: r for i, r in rows.items() if r["primary"]["status"] in UNRESOLVED
                   and (not deep or i in requested)}
    versions = {i: r["quantity_version"] for i, r in pending.items()}
    if versions != requested:
        raise workspace.Changed(STALE)
    # Network requests must never hold either the shopping or planner lock.
    from .shopping_recipe_analysis import Review
    review = Review(pending, current=list_id == "current")
    reasons = {i: dict(kind="manual", reason=problem) for i, problem in review.problems.items()}
    if deep:
        from . import shopping_deep_estimates
        suggestions, warning = shopping_deep_estimates.suggest(pending, reasons=reasons, review=review)
    else:
        eligible = {i: r for i, r in pending.items() if not r.get("review_hint") and i not in review.offers
                    and i not in review.conflicts}
        suggestions, warning = ai.suggest(eligible, reasons=reasons) if eligible else ({}, "")
        suggestions.update(review.offers)
    if suggestions or reasons:
        fresh = _rows(list_id, plans.load_shopping_plans())
        if any(fresh.get(i, {}).get("quantity_version") != version for i, version in versions.items()):
            raise workspace.Changed(STALE)
    proposals = {}
    for item, primary in suggestions.items():
        scope = [viewer, list_id, item, versions[item]]
        signed = primary
        if deep and primary.get("method") == "ai" and item in review.context:
            signed = dict(primary, _usage=review.version(item))
        proposals[item] = dict(primary=primary, token=_signer().dumps(dict(scope=scope, primary=signed)))
    if deep:
        return dict(proposals=proposals, warning=warning, reasons=reasons)
    # Only the explicit suggestions action can start a metered follow-up. The
    # client batches these and leaves edited, skipped and resolved rows alone.
    followup = [i for i, row in eligible.items() if i not in proposals and
                (i in review.context or any(s.get("addition") for s in row["sources"]))]
    return dict(rows=[_public(r) for r in pending.values()], proposals=proposals,
                warning=warning, reasons=reasons, followup=followup if not warning else [])

