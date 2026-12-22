"""Shared form definitions, validation and staff context for guided support requests."""
from datetime import datetime
from urllib.parse import urlsplit


# The first type is the card's default. Existing type values also back queue filters.
CATEGORIES = [
    dict(title="Report a Bug", icon="bug", types=["Bug Report"],
         hint="Report an error, crash or broken feature.",
         prompt="What happened, and what were you trying to do?",
         fields=["feature", "steps", "expected", "actual"]),
    dict(title="Request a Feature", icon="lightbulb", types=["Feature Request"],
         hint="Suggest a new feature or improvement.",
         prompt="What would you like to be able to do?",
         fields=["feature", "improvement", "benefit"]),
    dict(title="Recipes & Importing", icon="recipes", types=["Recipe Issue"],
         hint="Get help with recipes, ingredients or imports.",
         prompt="What went wrong with your recipe or import?",
         fields=["recipe", "method", "source_url"]),
    dict(title="Shopping Lists", icon="clipboard-checklist", types=["Shopping List Issue"],
         hint="Report missing items or incorrect quantities.",
         prompt="What changed in your list? Include any incorrect amounts.",
         fields=["list_name", "ingredient"]),
    dict(title="Product Matching", icon="barcode", types=["Product Match Issue"],
         hint="Flag the wrong product, price or match.",
         prompt="Tell us which match or price looks wrong.",
         fields=["store", "expected_product", "actual_product"]),
    dict(title="Stores & Locations", icon="stores", types=["Store Issue", "Store Request"],
         hint="Request a new store or report a location issue.",
         prompt="Which store or location should we check?",
         fields=["store", "city", "state", "zip"]),
    dict(title="Pantry & Inventory", icon="pantry", types=["Pantry Issue"],
         hint="Get help with inventory, receipts or dates.",
         prompt="What were you doing when the pantry issue occurred?",
         fields=["item", "location", "operation"]),
    dict(title="AI & Automation", icon="sparkles", types=["AI Issue"],
         hint="Report unexpected AI results or automation.",
         prompt="What did you ask AI Pantry to do?",
         fields=["ai_feature", "expected", "actual"]),
    dict(title="Account & Billing", icon="billing", types=["Account & Billing"],
         hint="Get help with access, subscriptions or billing.",
         prompt="Describe the issue without passwords, codes or payment details.",
         fields=["account_issue", "subscription"]),
    dict(title="General Support", icon="message", types=["General Feedback"],
         hint="Ask a question or share other feedback.",
         prompt="How can we help?", fields=[]),
]
BY_TYPE = {name: card for card in CATEGORIES for name in card["types"]}
NO_IMPACT = {"Feature Request", "General Feedback", "Store Request"}
FIELDS = {
    "feature": "Affected feature", "steps": "Steps to reproduce",
    "expected": "Expected result", "actual": "Actual result",
    "improvement": "Proposed improvement", "benefit": "Expected benefit",
    "recipe": "Recipe name", "method": "Import method", "source_url": "Source URL",
    "list_name": "List name", "ingredient": "Affected ingredient",
    "store": "Store name", "expected_product": "Expected product",
    "actual_product": "Actual product", "city": "City", "state": "State",
    "zip": "ZIP code", "item": "Item name", "location": "Storage location",
    "operation": "Affected operation", "ai_feature": "AI feature",
    "account_issue": "Issue type", "subscription": "Plan or subscription name",
}
LONG_FIELDS = {"steps", "expected", "actual", "improvement", "benefit"}
EFFECT_PRIORITY = {
    "I cannot use AI Pantry": "High",
    "I cannot complete a specific task": "High",
    "I can continue using a workaround": "Normal",
    "This is a minor inconvenience": "Low",
}
IMPACT = {
    "scope": ("Who is affected?", ["Just me", "My household", "Multiple users", "Unsure"]),
    "effect": ("How does this affect you?", list(EFFECT_PRIORITY)),
    "frequency": ("How often does this happen?", ["Every time", "Frequently", "Occasionally", "Only once", "Unsure"]),
}
DIAGNOSTICS = {
    "browser": ("Browser", ["Edge", "Chrome", "Firefox", "Safari", "Other"]),
    "platform": ("Operating system", ["Windows", "macOS", "Android", "iOS", "Linux", "Other"]),
    "device": ("Device type", ["Phone", "Tablet", "Computer", "Other"]),
    "page": ("Affected page", ["Home", "Recipes", "Menus", "Cookbooks", "Shopping Lists",
                               "Pantry", "Meal Planner", "Stores", "Compare Prices",
                               "Import", "Scan Barcode", "Settings", "Usage & Billing", "Other"]),
}
FORM = dict(categories=CATEGORIES, fields=FIELDS, long_fields=sorted(LONG_FIELDS),
            impact=IMPACT, diagnostics=DIAGNOSTICS, no_impact=sorted(NO_IMPACT))


def validate_intake(kind, form):
    """Older integrations send the original three fields and no structured data."""
    if "intake_version" not in form:
        return {}, []
    if form.get("intake_version") != "1" or kind not in BY_TYPE:
        return {}, ["Choose a valid ticket category."]

    errors = []
    details = {}
    for key in BY_TYPE[kind]["fields"]:
        value = form.get(key, "").strip()
        if not value:
            continue
        limit = 2000 if key in LONG_FIELDS or key == "source_url" else 160
        if len(value) > limit:
            errors.append(f"{FIELDS[key]} must be {limit} characters or fewer.")
        if key == "source_url":
            try:
                url = urlsplit(value)
                if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
                    raise ValueError
            except ValueError:
                errors.append("Enter a valid HTTP or HTTPS recipe link without login details.")
        details[key] = value

    def choices(options, required=()):
        selected = {}
        for key, (label, values) in options.items():
            value = form.get(key, "")
            if value in values:
                selected[key] = value
            elif value or key in required:
                errors.append(f"Choose an option for “{label}”")
        return selected

    impact, technical = {}, {}
    if kind not in NO_IMPACT:
        impact = choices(IMPACT, ("scope", "effect"))
        if form.get("include_diagnostics") == "yes":
            technical = choices(DIAGNOSTICS, ("browser", "platform", "device"))
            try:
                stamp = datetime.strptime(form.get("captured_at", ""), "%Y-%m-%dT%H:%M:%S.%fZ")
                technical["captured_at"] = stamp.strftime("%Y-%m-%d %H:%M:%S UTC")
            except ValueError:
                errors.append("Refresh the technical information and try again.")

    # A user report alone cannot establish a widespread outage. Staff decide Critical.
    suggestion = "Low" if kind == "Feature Request" else EFFECT_PRIORITY.get(impact.get("effect"), "Normal")
    return dict(details=details, impact=impact, technical=technical, suggested_priority=suggestion), errors


def staff_sections(intake):
    """Project only known, nonempty fields for the authorized staff thread."""
    if not intake:
        return {}
    long_sections = {"steps": "Reproduction Steps", "expected": "Expected Behavior", "actual": "Actual Behavior"}
    details = intake.get("details", {})
    sections = {
        "Reported Issue": {label: details[key] for key, label in FIELDS.items() if key not in long_sections and details.get(key)},
        "Impact & Severity": {label: intake["impact"][key] for key, (label, _) in IMPACT.items() if intake.get("impact", {}).get(key)},
    }
    for key, label in long_sections.items():
        if details.get(key):
            sections[label] = {"": details[key]}
    technical = intake.get("technical", {})
    if technical:
        labels = {key: label for key, (label, _) in DIAGNOSTICS.items()}
        labels["captured_at"] = "Captured"
        sections["Technical Information"] = {label: technical[key] for key, label in labels.items() if technical.get(key)}
    return {title: fields for title, fields in sections.items() if fields}
