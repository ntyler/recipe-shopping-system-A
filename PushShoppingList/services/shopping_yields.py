"""Documented raw-food yields for read-only shopping suggestions."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from .recipe_quantity_service import format_fraction


@dataclass(frozen=True)
class PurchaseYield:
    purchase: str
    part: str
    parts_per_purchase: int
    # (base measure, measured preparation) -> amount per part and display unit
    measures: dict
    references: tuple = ()


# Typical yields vary. Use only for the stated forms, never as exact equivalents.
_RAW_GARLIC = PurchaseYield("bulb", "clove", 10, {
    ("gram", ""): (3, "g"),
    ("teaspoon", "minced"): (Fraction(1, 2), "tsp minced"),
    ("teaspoon", "chopped"): (1, "tsp chopped"),
}, references=(
    ("bulb", "Clemson Extension", "https://hgic.clemson.edu/factsheet/onion-leek-shallot-garlic/"),
    ("gram", "Health Canada", "https://food-nutrition.canada.ca/cnf-fce/serving-portion?id=2394"),
    ("teaspoon", "Wyoming Extension",
     "https://uwyoextension.org/uwnutrition/wp-content/uploads/2023/04/4-13-23-Cooking-With-Garlic-podcast-transcript.pdf"),
))
YIELDS = {name: _RAW_GARLIC for name in ("garlic", "fresh garlic", "garlic clove")}


def same_product(first, second):
    """Permit only explicitly documented aliases when checking purchase mappings."""
    return first == second or (first in YIELDS and YIELDS[first] is YIELDS.get(second))


def estimate(product, requirements):
    """Return a suggestion only when every subtotal has a documented basis."""
    profile = YIELDS.get(product)
    if not profile:
        return None
    parts = Fraction()
    basis = []
    used = {profile.purchase}
    for unit, preparation, amount in requirements:
        if unit == profile.part and not preparation:
            parts += amount
            continue
        measure = profile.measures.get((unit, preparation))
        if not measure:
            return None
        factor, label = measure
        used.add(unit)
        parts += amount / factor
        basis.append(f"{format_fraction(factor)} {label} per {profile.part}")
    count = ceil(parts / profile.parts_per_purchase)
    purchase = profile.purchase
    parts_label = profile.part if parts == 1 else profile.part + "s"
    basis.append(f"about {profile.parts_per_purchase} {profile.part}s per {purchase}")
    return {
        "status": "estimated",
        "references": [dict(label=label, url=url) for unit, label, url in profile.references if unit in used],
        "display": f"≈ {count} {purchase if count == 1 else purchase + 's'}",
        "explanation": ("Estimated using " + ", ".join(basis) + ". "
                        f"Total of {format_fraction(parts)} {parts_label} rounded up to whole {purchase}s."),
    }

