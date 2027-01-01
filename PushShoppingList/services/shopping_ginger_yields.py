"""Fresh root estimates for explicitly grated or sliced ginger. No ground-spice conversions."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from . import shopping_estimate_evidence as evidence
from . import shopping_totals as totals
from . import shopping_weights as weights


GRATED = dict(label="Anna Olson", url="https://annaolson.ca/baking-conversions/")
GRATER = dict(label="America’s Test Kitchen",
              url="https://www.americastestkitchen.com/equipment-reviews/1869-ginger-graters")
TRIM = dict(label="USDA", url="https://www.ars.usda.gov/ARSUserFiles/80400535/Data/SR/SR28/reports/sr28fg11.pdf#page=783")
GRAMS_PER_OUNCE = weights.measure("ounce")[1]
GRATED_G_PER_TBSP = 6
SLICED_G_PER_TBSP = Fraction(57, 4)  # King Arthur, 57 g per ¼ cup
TRIM_YIELD = Fraction(93, 100)  # USDA 11216, 7% scrapings
# ATK's fine etched graters lost 1–3 g of pulp from a 14 g piece.
BEST_GRATER = Fraction(13, 14)
WORST_FINE_GRATER = Fraction(11, 14)


@dataclass(frozen=True)
class RootEstimate:
    grated: Fraction  # tablespoons
    sliced: Fraction

    @property
    def grated_g(self):
        return self.grated * GRATED_G_PER_TBSP

    @property
    def sliced_g(self):
        return self.sliced * SLICED_G_PER_TBSP

    def raw_oz(self, grater_yield):
        # Only grated portions lose pulp. Account for peeling once on the whole root.
        return (self.grated_g / grater_yield + self.sliced_g) / TRIM_YIELD / GRAMS_PER_OUNCE

    @property
    def low(self):
        return self.raw_oz(BEST_GRATER)

    @property
    def high(self):
        return self.raw_oz(WORST_FINE_GRATER)

    @property
    def shopping_limit(self):
        # Allow a 20% shopping buffer, capped at one extra ounce, then round once.
        return ceil(self.high + min(self.high / 5, 1))

    @property
    def explanation(self):
        terms = []
        for form, amount, grams in (("grated", self.grated, self.grated_g),
                                     ("sliced", self.sliced, self.sliced_g)):
            if amount:
                label = totals._compact(totals.format_fraction(amount))
                terms.append(f"{label} tbsp {form} ({weights.number(grams)} g)")
        low, high = weights.number(self.low), weights.number(self.high)
        span = high if low == high else f"{low}–{high}"
        losses = "7% trim and fine-grater losses" if self.grated else "7% trim"
        return " + ".join(terms) + f". Allow {span} oz of root for {losses}."

    def offer(self):
        refs = [GRATED, GRATER] if self.grated else []
        if self.sliced:
            refs.append(weights.BAKING)
        return evidence._offer(ceil(self.high), "ounce", "purchase", self.explanation, [*refs, TRIM])

    def check(self, target_g):
        target_oz = target_g / GRAMS_PER_OUNCE
        fits = self.low <= target_oz <= self.shopping_limit
        reason = self.explanation
        if not fits:
            reason += (" This may fall short." if target_oz < self.low else
                       " This exceeds the usual shopping allowance.")
        elif target_oz > ceil(self.high):
            reason += " Includes a small shopping buffer."
        # These are computed from the original sources, independent of the shopping decision.
        subtotals = {}
        for form, amount, grams in (("grated", self.grated, self.grated_g),
                                     ("sliced", self.sliced, self.sliced_g)):
            if amount:
                subtotals[form] = dict(tbsp=totals.format_fraction(amount), prepared_g=weights.number(grams))
        subtotals.update(root_oz=[weights.number(self.low), weights.number(self.high)],
                         shopping_limit_oz=self.shopping_limit, target_oz=weights.number(target_oz))
        return dict(kind="purchase" if fits else "conversion", confidence="medium" if fits else "low",
                    reason=reason, subtotals=subtotals,
                    rule="Assess the purchase using the supplied preparation subtotals. Grated uses 6 g/tbsp "
                         "with 11–13 g retained per 14 g on a fine grater. Sliced uses 14.25 g/tbsp. "
                         "Both allow 7% trim. From the low root estimate through the shopping limit is reasonable.")


def estimate(parts):
    grated = sliced = Fraction()
    for source, amount, unit in parts:
        family, scale = totals._UNITS.get(unit, (None, None))
        if (family != 0 or amount <= 0 or any(source.get(k) for k in (
                "optional", "variant", "size", "package_size", "missing", "note", "purchase"))):
            return None
        prep = totals.key(source.get("preparation"))
        if prep in {"grated, fresh", "fresh, grated", "grated", "finely grated"}:
            grated += amount * Fraction(scale, 3)
        elif prep in {"thinly sliced, fresh", "fresh, thinly sliced", "thinly sliced", "sliced"}:
            sliced += amount * Fraction(scale, 3)
        else:
            return None
    return RootEstimate(grated, sliced) if grated or sliced else None
