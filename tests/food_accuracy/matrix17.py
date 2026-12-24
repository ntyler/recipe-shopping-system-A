"""17-rule occurrence accounting and overlapping ingredient stress test."""
from collections import Counter
import json
from pathlib import Path
import sys
import time
import tracemalloc
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import classify, explanation, sandbox, HERE
from cases import tree

# Declared text/identity positives by default rule number, plus targeted warnings.
# Other cells are evaluated, not assumed known negatives for variable products.
ITEMS = [
    ("Organic potatoes", "F16"), ("Soy sauce", "P15 M14"), ("Wheat flour", "P14"),
    ("Citric acid", "P0"), ("Bouillon cubes", "U0"),
    ("Chicken broth", ""), ("Crema de huancaina sauce", "U14"), ("Teriyaki sauce", "M14 M15"),
    ("Malt extract", "M14"), ("Modified food starch", ""),
    ("Cured meat (sodium nitrite)", "P2"), ("Sodium nitrate", "P1"), ("Corn syrup", "P5"),
    ("Allura red", "P6"), ("Monosodium glutamate", "P7"), ("Sucralose", "P8"),
    ("Partially hydrogenated oil", "P9"), ("Potassium bromate", "P10"), ("Propyl paraben", "P11"),
    ("Titanium dioxide", "P12"), ("Chocolate liquor", "P13"), ("BHA", "P3"), ("BHT", "P4"),
    ("Oats", "X14"), ("Organic potatoes", "F16"),
    ("Rice", ""), ("Salt", ""), ("Edamame", "P15"), ("Spelt", "P14"), ("Soy lecithin", "P15"),
    ("May contain soy", "M15"), ("E330", "P0"), ("E621", "P7"), ("Barley malt", "P14"),
    ("Corn", ""), ("Rye bread", "P14"), ("E321", "P4"), ("Buckwheat", ""),
    ("Worcestershire sauce", "U0"), ("May contain wheat", "M14"), ("Organic carrots", "F16"),
    ("Potato starch", ""), ("Milk", ""), ("Sodium citrate", ""), ("Ascorbic acid", ""),
    ("Water", ""), ("Soy sauce", "P15 M14"), ("Lime", ""), ("Garlic", ""), ("Okara", "P15"),
]


def measure():
    from PushShoppingList.services import food_rules_service as food, personal_profiles as profiles
    from PushShoppingList.services import ingredient_assessments as ai, rule_analysis as analysis
    rule = lambda term: dict(label=term, terms=[term])
    avoid = [*food.DEFAULT_FOOD_RULES["avoid"], rule("gluten"), rule("soy")]
    with patch.object(profiles.family, "list_meal_plan_members", return_value=[
            dict(id="guest", name="Alex", archived=False)]):
        h = profiles.Household({"avoid": avoid[:14]})
        h = profiles.Household(dict(avoid=avoid[:14], _household=dict(
            h.state, selection=[profiles.OWNER, "guest"],
            members={"guest": profiles.Household(dict(avoid=avoid[14:], prefer=[rule("organic")])).docs[profiles.OWNER]})))
        rows = h.merged()
    rules = {cat: [r for r in rows if r["category"] == cat] for cat in ("avoid", "prefer")}
    ordered = rules["avoid"] + rules["prefer"]
    assert [r["terms"] for r in ordered] == [r["terms"] for r in avoid] + [["organic"]]
    data = dict(enabled=False, custom=True, pairs={}, model="mock", rows={})
    saved = dict(model="mock", checked=time.time(), version=analysis.VERSION,
                 finding="no_indication", reason="", verify="")
    for r in ordered:
        data["pairs"]["organic potatoes", "", analysis.key(r["category"], r)] = saved
    groups = []
    for name, _ in ITEMS:
        groups.append(dict(options=[dict(id="a", items=[tree(name)])]))
    metrics = []
    for count in (5, 10, 25, 50, 0):
        sample = groups[:count] if count else [dict(options=[dict(id="a", items=[tree(
            f"Plate {i}>Dressing {i}>Seasoning {i}>Soy sauce with wheat and citric acid")])]) for i in range(25)]
        with patch.object(ai, "snapshot", new=lambda: data):
            tracemalloc.start()
            start = time.perf_counter()
            report = analysis.matrix(sample, rules, h, {})
            elapsed = round((time.perf_counter()-start)*1000)
            peak = round(tracemalloc.get_traced_memory()[1] / 1048576, 3)
            tracemalloc.stop()
        cells = [c for row in report["rows"] for c in row["checks"]]
        assert len(cells) == report["total"] == (count or 100) * 17
        missing = wrong = audited = 0
        for row, (_, markers) in zip(report["rows"], ITEMS[:count] if count else [("", "P0 P14 P15")]*100):
            for marker in markers.split():
                audited += 1
                observed = classify(row["checks"][int(marker[1:])])
                if observed != marker[0]:
                    if observed == "N":
                        missing += 1
                    else:
                        wrong += 1
        results = Counter(map(classify, cells))
        matched = [c for c in cells if classify(c) in "PMXF"]
        attr = sum(c["profiles"] == ("My Profile" if i % 17 < 14 else "Alex") for i, c in enumerate(cells))
        metrics.append(dict(n=count or "nested", rules=report["rules"], occurrences=report["occurrences"],
                            distinct=report["unique_ingredients"], total=report["total"], eligible=report["eligible_pairs"],
                            reused=report["counts"].get("assessed", 0), results=dict(results),
                            unresolved=report["unresolved"], audited=audited, wrong=wrong, missing=missing,
                            profiles=attr, explained=[sum(map(explanation, matched)), len(matched)],
                            ms=elapsed, mib=peak))
    return metrics


if __name__ == "__main__":
    with sandbox(HERE.parents[1]):
        print(json.dumps(measure(), indent=2))
