"""Phase 2E synthetic occurrence audit and planning scenarios. Never submits jobs."""
from collections import Counter
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from matrix17 import ITEMS, tree
from run import classify, explanation, sandbox
from experiment import charge

# Markers use original rule positions. Only named markers have an expected answer.
EXTRA = [
    ("Citrus dressing>Citric acid", "P0"), ("Breading>Wheat flour", "P14"),
    ("Tofu filling>Soybeans", "P15"), ("Spice paste>MSG", "P7"),
    ("Dry rub>E621", "P7"), ("Lime juice", "N0"), ("Sodium ascorbate", "N0"),
    ("Lemon zest", "N0"), ("Stevia extract", "N8"), ("Sodium chloride", "N1 N2"),
    ("Organic onions", "F16"), ("Soy protein isolate", "P15"), ("Rye flour", "P14"),
    ("Spelt flour", "P14"), ("Dried barley", "P14"), ("Soybean oil", "P15"),
    ("Soup base>Broth>Wheat starch", "P14"), ("Sauce>Allura red", "P6"),
    ("May also contain wheat", "M14"), ("Traces of soy may be present", "M15"),
    ("Packed on the same equipment as wheat", "X14"), ("Cured bacon>Sodium nitrite", "P2"),
    ("Vegetable oil (soybean and/or canola)", "M15"), ("Vitamin C", "N0"),
    ("Monosodium glutamate crystals", "P7"), ("Cream of tartar", "N0"),
    ("Buckwheat groats", "N14"), ("Millet", "N15"), ("Tapioca pearls", "N15"),
    ("Cornmeal", "N14"), ("Broccoli", "N14"), ("Strawberries", "N8"),
    ("Organic spinach", "F16"), ("Cocoa nibs", "N0"), ("Seasoned oil>Citric acid", "P0"),
    ("Taco shell>Enriched wheat flour", "P14"), ("Marinade>Tamari>Soybeans", "P15"),
    ("BHA and BHT", "P3 P4"), ("E330 and E621", "P0 P7"), ("E320", "P3"),
    ("Pasta>Durum wheat", "P14"), ("Oat bran", ""), ("Sprouted soybeans", "P15"),
    ("Barley flour", "P14"), ("Apple cider vinegar", "N0"), ("Corn starch", "N15"),
    ("Pinto beans", "N14"), ("Coconut sugar", "N8"), ("Quinoa", "N15"),
    ("Tamale filling>Seasoning>Monosodium glutamate", "P7"),
]


def profile():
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
    return h, rules, ordered


def plan(n, specs, mode):
    """Fixed-width identities let us reuse a measured 120-name planning block."""
    from PushShoppingList.services import rule_analysis_jobs as jobs, ingredient_assessment_jobs as comp
    calls = inputs = outputs = 0
    costs = dict.fromkeys(("legacy","nano","mini","current"), 0)
    for count, repeat in ((120, n // 120), (n % 120, 1)):
        if not count or not repeat:
            continue
        names = [f"seasoned ingredient x{i:04}" for i in range(count)]
        assert all(jobs.analysis.permitted(name) for name in names)
        def packets():
            if mode == "composition":
                for i in range(0, count, jobs.knowledge.BATCH):
                    batch = names[i:i+jobs.knowledge.BATCH]
                    yield comp._composition_fields(batch, []), 80 * len(batch)
            else:
                group = (tuple(sorted(specs)), mode == "joint", ())
                for batch, subset, _, extra, _ in jobs.planned_requests(group, names, specs, False):
                    yield (jobs.request_fields(batch, subset, "", extra),
                           len(batch) * (40*len(subset) + 80*extra))
        for body, size in packets():
            calls += repeat
            prompt = (len(json.dumps(body, ensure_ascii=False).encode())+3)//4
            completion = min(size, body["max_completion_tokens"])
            inputs += repeat * prompt
            outputs += repeat * completion
            for model in costs:
                costs[model] += repeat * charge(model, prompt, completion)
    return dict(requests=calls, inputs=inputs, outputs=outputs, usd={m:str(v) for m,v in costs.items()})


def scenarios(rules):
    from PushShoppingList.services import rule_analysis as analysis
    from decimal import Decimal
    base = analysis.specifications(rules, True)
    extended = {**rules, "avoid": rules["avoid"] + [dict(terms=[f"spice {i}"]) for i in range(33)]}
    large = analysis.specifications(extended, True)
    assert len(base) == 17 and len(large) == 50
    results = {}
    one = {"single": dict(terms=["sesame"], category="avoid")}
    for key, n, specs in [("recipe25",25,base), ("recipe50",50,large), ("added",4,base),
                           ("one_change",1,base)] + [
            (f"library{x}",21+4*x,base) for x in (100,1000,10000)]:
        cold = plan(n, specs, "joint")
        knowledge = plan(n, specs, "composition")
        gap = plan((n+4)//5, specs, "pairs")
        hard = plan((n+9)//10, specs, "pairs")
        results[key] = dict(distinct=n, rules=len(specs), joint=cold, pairs=plan(n,specs,"pairs"),
            composition=knowledge, changed_rule=plan(n,one,"pairs"),
            composition_first=dict(requests=knowledge["requests"]+gap["requests"],
                usd=str(Decimal(knowledge["usd"]["mini"])+Decimal(gap["usd"]["mini"]))),
            tiered=dict(requests=cold["requests"]+hard["requests"],
                usd=str(Decimal(cold["usd"]["mini"])+Decimal(hard["usd"]["current"]))))
    return results


def measure():
    from PushShoppingList.services import ingredient_assessments as ai, rule_analysis as analysis
    h, rules, ordered = profile()
    specs = analysis.specifications(rules, True)
    data = dict(enabled=False, custom=True, pairs={}, model="mock", rows={})
    for rid in specs:
        data["pairs"]["organic potatoes", "", rid] = dict(
            model="mock", checked=time.time(), version=analysis.VERSION,
            finding="no_indication", reason="", verify="")
    result = []
    assert len(ITEMS+EXTRA) == 100
    for count in (5,10,25,50,100):
        sample = (ITEMS+EXTRA)[:count]
        groups = [dict(options=[dict(id="a", items=[tree(name)])]) for name,_ in sample]
        with patch.object(ai, "snapshot", return_value=data):
            start = time.perf_counter()
            report = analysis.matrix(groups, rules, h, {})
            ms = round((time.perf_counter()-start)*1000, 1)
        cells = [c for row in report["rows"] for c in row["checks"]]
        assert report["total"] == len(cells) == sum(1+s.count(">") for s,_ in sample)*17
        assert all(len(row["checks"]) == 17 for row in report["rows"])
        matched = [c for c in cells if classify(c) in "PMXF"]
        profiles = sum(c["profiles"] == ("My Profile" if i % 17 < 14 else "Alex") for i,c in enumerate(cells))
        mismatches = []
        audited = i = 0
        for name, markers in sample:
            row = report["rows"][i]
            i += name.count(">")+1
            for code in markers.split():
                observed = classify(row["checks"][int(code[1:])])
                audited += 1
                if observed != code[0]:
                    mismatches.append([name,code,observed])
        pending = {r["ingredient"] for r in report["rows"]
                   if any(c["ai"]["coverage"] == "off" for c in r["checks"])}
        result.append(dict(n=count, top_cells=count*17, total=report["total"], unique=report["unique_ingredients"],
            eligible=report["eligible_pairs"], reused=report["counts"].get("assessed",0),
            unresolved=report["unresolved"], states=dict(Counter(map(classify,cells))), profiles=profiles,
            explained=[sum(map(explanation,matched)),len(matched)], audited=audited, mismatches=mismatches,
            local_only=[r["ingredient"] for r in report["rows"] if r["checks"][0]["ai"]["coverage"]=="local_only"],
            missing=sum(value=="N" for _,_,value in mismatches), ms=ms, actual_requests=0,
            estimated_pairs=plan(len(pending), specs,"pairs")))
    return {"matrix":result, "scenarios":scenarios(rules)}


if __name__ == "__main__":
    with sandbox(HERE.parents[2]), patch("socket.socket.connect", side_effect=RuntimeError("offline")):
        print(json.dumps(measure(),indent=2))
