"""Read-only AI Pantry plan catalog. This module never grants or denies access."""
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    description: str
    imports: int
    scans: int
    highlights: Tuple[str, ...]
    monthly_cents: Optional[int] = None
    annual_cents: Optional[int] = None
    recommended: bool = False


# Lowest tier first. Prices are USD cents for the entire period, None until set.
PLANS = (
    Plan("free", "Free", "Organize your kitchen.", 5, 2,
         ("recipes", "pantry", "rules"), monthly_cents=0, annual_cents=0),
    Plan("plus", "Plus", "Make meal planning easier.", 50, 20,
         ("suggestions", "grocery", "planning"), recommended=True),
    Plan("pro", "Pro", "Unlock advanced kitchen automation.", 200, 80,
         ("bulk", "menus", "automation")),
)


@dataclass(frozen=True)
class Feature:
    id: str
    label: str
    starts_at: str = "free"
    planned: bool = False
    detail: str = ""


# Proposed package contents, independent of the account's current permissions.
FEATURE_GROUPS = {
    "Recipes & Cookbooks": (
        Feature("recipes", "Unlimited saved recipes"),
        Feature("manual", "Manual recipe entry"),
        Feature("automation", "Advanced cookbook automation", "pro", planned=True,
                detail="Organize large collections automatically."),
    ),
    "Pantry & Inventory": (
        Feature("pantry", "Pantry management"),
        Feature("expiration", "Expiration tracking"),
        Feature("scans", "AI pantry scans per month", planned=True,
                detail="Identify pantry items from photos. Receipt uploads are a separate tool."),
    ),
    "Shopping & Grocery Lists": (
        Feature("lists", "Shopping lists"),
        Feature("grocery", "Grocery lists from meal plans", "plus",
                detail="Combine ingredients from planned meals into a shopping list."),
    ),
    "Meal Planning": (
        Feature("calendar", "Meal calendar"),
        Feature("planning", "AI meal planning", "plus", planned=True,
                detail="Let AI assemble a meal schedule from your recipes."),
    ),
    "AI-Powered Features": (
        Feature("suggestions", "AI recipe suggestions", "plus"),
        Feature("tools", "Advanced AI recipe tools", "plus",
                detail="Analyze recipe steps and suggest improvements."),
    ),
    "Food Restrictions & Health": (
        Feature("rules", "Food restrictions and health rules"),
        Feature("profiles", "Household food profiles"),
    ),
    "Imports & Automation": (
        Feature("imports", "Recipe imports per month", detail="Each recipe in a batch counts as one import."),
        Feature("bulk", "Bulk recipe imports", "pro"),
        Feature("menus", "Restaurant menu imports", "pro"),
    ),
    "PDF Management": (
        Feature("pdf", "Bulk PDF management", "pro",
                detail="Select multiple recipe PDFs to check or repair together."),
    ),
}


def membership_for_user(user):
    """Expose only a confirmed membership. Never infer one from role or API billing."""
    record = user.get("membership") if isinstance(user, dict) else None
    if not isinstance(record, dict) or record.get("status") != "active":
        return None
    plan = next((p for p in PLANS if p.id == record.get("plan_id")), None)
    if plan is None:
        return None
    return {
        "plan_id": plan.id, "status": "active", "label": f"{plan.name} Plan",
        "imports": plan.imports, "scans": plan.scans,
        "planned": [feature.id for group in FEATURE_GROUPS.values() for feature in group if feature.planned],
    }


def _price(cents):
    if cents is None:
        return "Pricing coming soon"
    return f"${cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")


def plan_catalog():
    features = {feature.id: feature for group in FEATURE_GROUPS.values() for feature in group}
    ranks = {plan.id: index for index, plan in enumerate(PLANS)}
    cards = []
    for plan in PLANS:
        included = [key for key, feature in features.items() if ranks[feature.starts_at] <= ranks[plan.id]]
        cards.append({
            "plan": plan,
            "included": included,
            "highlights": [features[key] for key in plan.highlights],
            "monthly": _price(plan.monthly_cents),
            "annual": _price(plan.annual_cents),
        })
    return {
        "cards": cards,
        "groups": FEATURE_GROUPS,
        "features": features,
        "show_frequency": all(p.monthly_cents is not None and p.annual_cents is not None for p in PLANS),
    }
