"""Pantry Phase 2D. Local fixtures only, no provider calls."""
import json
from pathlib import Path
import sys

import pytest

from PushShoppingList.services import ingredient_assessment_jobs as composition
from PushShoppingList.services import ingredient_assessments as knowledge, rule_analysis_jobs as worker
from PushShoppingList.services import product_food_checks as food, recipe_food_review as review
from test_ingredient_assessments import row
from test_rule_analysis import (matrix, studio, wheat_recipe, reviewed, rules_app, recipe_client, URL, run_browser)

sys.path.insert(0, str(Path(__file__).parent / "food_accuracy"))
import run as benchmark


def check(text, term="milk", **extra):
    return food.evaluate_product(dict(ingredients=text, **extra),
                                 {"avoid": [dict(label=term, terms=[term])]})


def test_frozen():
    benchmark.check_frozen()
    cases = benchmark.CASES
    assert len({c["id"] for c in cases}) == len(cases) >= 300
    assert len({(str(c["original"]), str(c["rule"])) for c in cases}) == len(cases)
    dev, held = [{c["family"] for c in cases if c["split"] == name} for name in ("dev", "held")]
    assert dev and held and not dev.intersection(held)
    sources = (benchmark.HERE / "sources.md").read_text(encoding="utf-8")
    for c in cases:
        assert "| " + c["reference"] + " |" in sources
        assert c["expected"] not in c["unacceptable"]


@pytest.mark.parametrize("name,target", [("Ovotransferrin", "egg"), ("soja", "soy"), ("okara", "soy"),
                                         ("benniseed", "sesame"), ("Sesamum indicum", "sesame")])
def test_d01_source_names(name, target):
    assert check(name, target)["blocked_by"]
    assert not check("non-" + name, target)["blocked_by"]


@pytest.mark.parametrize("name,target", [("E330", "citric acid"), ("antioxidant E 300", "ascorbic acid"),
                                         ("E-621", "monosodium glutamate"), ("E211", "sodium benzoate")])
def test_d02_additive_identity(name, target):
    hit = check(name, target)["checks"][0]
    assert hit["presence"] == "confirmed" and target in " ".join(hit["chain"]).lower()
    assert not check(name + "0", target)["blocked_by"]
    assert not check("No " + name.split()[-1], target)["blocked_by"]
    assert not check("Water", target, brand=name)["blocked_by"]


def test_d03_malt():
    for phrase in ("malt vinegar", "malt extract", "malt flavouring"):
        assert check(phrase, "gluten")["checks"][0]["state"] == "potential_conflict"
    assert check("barley malt extract", "gluten")["blocked_by"]
    assert not check("maltodextrin", "gluten")["blocked_by"]


def test_d04_precaution():
    result = check([dict(ingredient="Snack", components=["May contain whey"])],
                   verified_attributes=["milk free"])
    assert result["blocked_by"] and not result["ok"]
    hit = result["checks"][0]
    assert hit.get("presence") != "confirmed" and hit["state"] == "potential_conflict"
    assert "conflicting" in str(hit["chain"])
    assert check("May contain whey. Contains casein.")["checks"][0]["presence"] == "confirmed"
    assert check("Shared equipment with milk")["checks"][0]["state"] == "cross_contact"
    info = review.inspect_item({"ingredient": "May contain whey"}, {"avoid": [dict(label="Milk", terms=["milk"])]})
    assert info["state"] == "potential_conflict"


@pytest.mark.parametrize("text,term", [("Free of dyes and sodium benzoate", "sodium benzoate"),
                                       ("Contains no wheat, milk or soy", "soy"),
                                       ("Milk and egg free", "milk"), ("Free from milk and egg", "egg")])
def test_d05_negation(text, term):
    assert not check(text, term)["blocked_by"]
    assert check(text + ", contains " + term, term)["blocked_by"]
    assert check("No added sugar, water, " + term, term)["blocked_by"]


def test_d06_context():
    assert not check("salt", description="Previously contained milk")["blocked_by"]
    assert check("salt", description="Try it with milk")["checks"][0]["state"] == "potential_conflict"
    assert check("salt", description="No longer contains eggs. Made with milk")["blocked_by"]
    assert check("salt", description="Contains milk")["blocked_by"]


def test_d07_origin():
    assert check("modified food starch", "corn")["insufficient"]
    assert check("lecithin", "soy")["insufficient"]
    assert not check("sunflower lecithin", "soy")["needs_review"]
    assert not check("sodium citrate", "citric acid")["needs_review"]
    assert not check("carrots", "corn")["needs_review"]


@pytest.mark.parametrize("claim", ["Contains no soy.", "This is safe.", "No risk of contamination.",
                                   "This product contains wheat.", "Definitely free of milk."])
def test_d08_unsupported_claims(claim):
    with pytest.raises(ValueError):
        composition.validate(dict(assessments=[dict(row(), explanation=claim)]), ["dip"])
    with pytest.raises(ValueError):
        worker.validate(dict(checks=[dict(ingredient=0, rule=0, finding="verify", reason=claim,
                                          verify="Check the label.")]), ["dip"], ["soy"], False)


def test_d08_contradictory_no_indication():
    with pytest.raises(ValueError):
        worker.validate(dict(checks=[dict(ingredient=0, rule=0, finding="no_indication",
                                          reason="May contain wheat.", verify="")]), ["dip"], ["wheat"], False)


def test_d09_weak_edge_cannot_certify(monkeypatch):
    from PushShoppingList.services import ingredient_relationships as rel
    catalog = {"coating": ("Coating", [dict(kind="contains", target="Filling", source="menu", verified=True)]),
               "filling": ("Filling", [dict(kind="may_contain", target="Whey", source="supplier", verified=False)])}
    monkeypatch.setattr(rel, "catalog", lambda: ({}, catalog))
    hit = check("Coating")["checks"][0]
    assert hit["state"] == "potential_conflict"
    assert all(word in hit["provenance"] for word in ("menu", "supplier"))
    assert all(word in " ".join(hit["chain"]).lower() for word in ("coating", "filling", "whey", "milk"))


def test_precaution_browser(matrix):
    from flask import session
    from PushShoppingList.services import recipe_edit_service as editor
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="No milk", terms=["milk"]),
                                                dict(label="No citric acid", terms=["citric acid"])])))
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, dict(source_url=URL, recipe_title="Cinnamon crisps",
            ingredients=[dict(ingredient=name, quantity="1", unit="cup")
                         for name in ["Crisps (may contain whey)", "Sugar with E330"]], instructions=["Combine."]))
    cookie = matrix.client.get_cookie(matrix.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(matrix.app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "accuracy"})
    assert not result["errors"] and not result["warnings"] and not matrix.calls


@pytest.mark.parametrize("name,term", [("protein concentrate", "soy"), ("milk alternative", "milk"),
                                      ("plant based drink", "tree nuts"), ("fermented extract", "preservatives")])
def test_d10_undisclosed_source_or_function(name, term):
    hit = check(name, term)
    assert hit["insufficient"] and not hit["blocked_by"]
    assert not check(name, "citric acid")["needs_review"]
    assert check([dict(ingredient=name, components=[term])], term)["blocked_by"]


def test_scoring_and_cached_evidence():
    records = benchmark.evaluate(True)
    metrics = benchmark.summarize(records)
    assert metrics["eligible"] == 361 and metrics["binary"] == 319
    assert metrics["fp"] == metrics["fn"] == metrics["abstain"] == 0
    assert metrics["reassurance"][0] == 0
    assert metrics["exact"] == metrics["eligible"]
    assert all(r["actual"] == "M" for c, r in zip(benchmark.CASES, records) if c["cache"])
    positive = next(r for r in records if r["actual"] == "P")
    withheld = benchmark.summarize([dict(positive, actual="U")])
    assert withheld["tn"] == 0 and withheld["abstain"] == 1 and withheld["recall_all"] == 0


def test_overlap_matrix_and_profile_attribution():
    import matrix17
    results = matrix17.measure()
    assert [m["total"] for m in results] == [85, 170, 425, 850, 1700]
    for m in results:
        assert m["profiles"] == m["total"] and not (m["wrong"] or m["missing"])


def test_evaluation_driver(tmp_path):
    from types import SimpleNamespace as Obj
    import live

    calls = []
    directory = tmp_path / "first"
    args = live.parser().parse_args(["--model", "mock", "--limit", "4", "--context", "5000",
                                     "--input-rate", "1", "--output-rate", "2", "--budget", "0.02",
                                     "--out", str(directory)])
    def respond(**body):
        assert body["store"] is False and body["max_completion_tokens"] == 512
        calls.append(body)
        if len(calls) == 1:
            (directory / "STOP").touch()
        answer = dict(checks=[dict(ingredient=0, rule=0, finding="no_indication", reason="", verify="")])
        content = "bad" if len(calls) == 2 else json.dumps(answer)
        return Obj(model="mock", usage=Obj(prompt_tokens=900, completion_tokens=90),
                   choices=[Obj(message=Obj(content=content), finish_reason="stop")])

    def provider():
        return Obj(chat=Obj(completions=Obj(create=respond)))

    dry = live.execute(args, worker, lambda: pytest.fail("client created during dry run"))
    assert dry["mode"] == "dry" and dry["requests"] == 3 and not directory.exists()
    args.live = True
    assert live.execute(args, worker, provider)["counts"]["remaining"] == 2
    (directory / "STOP").unlink()
    args.resume = True
    # Simulate an interrupted call. Its reservation is consumed even without a response.
    (directory / (dry["ids"][1] + ".reserved")).touch()
    counts = live.execute(args, worker, provider)["counts"]
    assert counts["interrupted"] == counts["failure"] == 1 and len(calls) == 2
    live.execute(args, worker, provider)
    assert len(calls) == 2
    args.prompt = "2c"
    with pytest.raises(ValueError):
        live.execute(args, worker, provider)
    args.resume, args.out = False, tmp_path / "second"
    live.execute(args, worker, provider)
    assert live.compare(directory, args.out)["changed"]
    assert len(calls) == 5
    args.budget = live.Decimal("NaN")
    with pytest.raises(ValueError):
        live.execute(args, worker, provider)


def test_d11_inferred_recipe_path():
    ingredient = dict(ingredient="House filling", inferred=True,
                      components=[dict(ingredient="Custard", components=["Whey"])])
    result = check([ingredient])
    hit = result["checks"][0]
    assert hit["state"] == "potential_conflict" and "inferred" in str(hit["chain"]).lower()
    assert "confirmed" != hit.get("presence")
    assert check([ingredient, "Milk"])["checks"][0]["presence"] == "confirmed"
    assert check([dict(ingredient, inferred=False)])["checks"][0]["presence"] == "confirmed"
    assert check([dict(ingredient="Whey", optional=True)])["checks"][0]["state"] == "potential_conflict"
    assert check([dict(ingredient="Whey", optional="false")])["blocked_by"]
    assert check([dict(ingredient="Whey", inferred=True)], allergen_statement="Contains milk")["blocked_by"]


def test_cache_strength_and_freshness(monkeypatch):
    import time
    saved = dict(version=knowledge.VERSION, model="sim", checked=time.time(), independent=True,
                 edges=[dict(target="whey", kind="common")], explanation="May use whey.")
    info = dict(model="sim", enabled=False, custom=False, rows={"filling": saved})
    monkeypatch.setattr(knowledge, "snapshot", lambda: info)
    hit = check("Filling")["checks"][0]
    assert hit["state"] == "potential_conflict" and "ai" in hit["provenance"]
    assert check("Filling", allergen_statement="Contains milk")["blocked_by"]
    saved["checked"] -= knowledge.TTL + 1
    assert check("Filling")["insufficient"]
    assert not check("Filling")["blocked_by"]


@pytest.mark.parametrize("kind", ["original", "recipe_choice", "substitution"])
def test_d11_bundle_defaults_and_overrides(kind):
    from PushShoppingList.services.recipe_extract_service import normalize_substitution_option_row

    submitted = {"ingredient": "Wheat", "option_type": kind}
    normalized, = normalize_substitution_option_row(submitted)
    assert normalized["inferred"] == normalized["optional"] == (kind == "substitution")
    marked, = normalize_substitution_option_row(dict(submitted, optional=True, inferred=True))
    assert marked["optional"] and marked["inferred"]
    assert check([marked], "gluten")["checks"][0]["state"] == "potential_conflict"


def test_d11_nested_matrix_review(monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.services import rule_analysis
    item = dict(ingredient="Filling", inferred=True, components=["Whey"])
    groups = [dict(options=[dict(id="a", items=[item])])]
    rules = dict(avoid=[dict(label="Milk", terms=["milk"], people=["p"])])
    monkeypatch.setattr(knowledge, "snapshot", lambda: dict(enabled=False, custom=False))
    household = SimpleNamespace(names=lambda recipients: "Guest")
    report = rule_analysis.matrix(groups, rules, household, {})
    assert [r["checks"][0]["state"] for r in report["rows"]] == ["potential_conflict"] * 2
    assert item["components"] == ["Whey"]
    product = {"ingredients": [dict(ingredient="Organic rice", inferred=True)]}
    result = food.evaluate_product(product, dict(require=[dict(label="Organic", terms=["organic"])]))
    assert result["missing_required"] and result["insufficient"]
