"""Phase 2E. No network access, user records or paid credentials."""
import sys
from pathlib import Path

import pytest

from PushShoppingList.services import product_food_checks as food

HERE = Path(__file__).resolve().parent / "food_accuracy" / "phase2e"
sys.path.insert(0, str(HERE))
import score_v2
import corpus


def check(value, target):
    return food.evaluate_product({"ingredients": value}, {"avoid": [dict(label=target, terms=[target])]})["checks"][0]


def test_v2_editorial_contract():
    corpus.frozen()
    cases = corpus.CASES
    assert len(cases) == len({c["id"] for c in cases}) >= 500
    assert len(corpus.DISHES) >= 50
    assert len({(c["original"].casefold(), tuple(c["terms"])) for c in cases}) == len(cases)
    for key in ("original", "family"):
        dev, held = [{c[key] for c in cases if c["split"] == name} for name in ("dev", "held")]
        assert not dev.intersection(held)
    for ref in corpus.REFERENCES:
        assert len({c["split"] for c in cases if c["reference"].split("/")[0] == ref.split("/")[0]}) == 1


@pytest.mark.parametrize("target", ["soy", "canola"])
def test_e01_alternative_oil_is_not_two_declarations(target):
    statement = "Salt, oil (soybean and/or canola), mustard, whey powder"
    hit = check(statement, target)
    assert hit["state"] == "potential_conflict" and "confirmed" != hit.get("presence")
    assert check(statement, "milk")["presence"] == "confirmed"
    assert check(statement, "mustard")["presence"] == "confirmed"
    assert check("Soy flour, oil (soybean and/or canola)", "soy")["presence"] == "confirmed"
    assert check("Canola and/or soybean oil", target)["state"] == "potential_conflict"


@pytest.mark.parametrize("phrase,state", [
    ("May also contain milk", "potential_conflict"),
    ("Traces of whey may be present", "potential_conflict"),
    ("Packed on the same equipment as milk", "cross_contact"),
    ("Made on equipment shared with milk", "cross_contact")])
def test_e02_qualifiers(phrase, state):
    assert check(phrase, "milk")["state"] == state
    assert check(phrase + ". Ingredients: casein", "milk")["presence"] == "confirmed"
    assert check("Contains soy, " + phrase, "soy")["presence"] == "confirmed"


@pytest.mark.parametrize("source,target", [
    ("Organic cornstarch", "corn"), ("Contains HFCS", "corn"),
    ("Flavour enhancer MSG", "monosodium glutamate"), ("HFCS", "high fructose corn syrup"),
    ("High-fructose corn syrup", "hfcs"), ("Monosodium glutamate", "msg")])
def test_e03_identity(source, target):
    assert check(source, target)["presence"] == "confirmed"
    assert check("No MSG or HFCS", target)["outcome"] != "blocked"
    assert check("MSG2 extract", target)["outcome"] != "blocked"


def test_e04_cacao():
    assert check("Raw cacao butter", "milk")["outcome"] == "no_match"
    assert check("Cacao butter, butter", "milk")["presence"] == "confirmed"


@pytest.mark.parametrize("source,target", [
    ("Gelatine granules", "pork"), ("Lecithin powder", "egg"), ("Vegetable lecithin", "soy"),
    ("Natural flavouring", "milk")])
def test_e05_missing_source(source, target):
    assert check(source, target)["outcome"] == "unknown"
    assert check("Sunflower lecithin powder", "soy")["outcome"] == "no_match"
    assert check("Porcine gelatin powder", "porcine")["presence"] == "confirmed"


@pytest.mark.parametrize("choice", ["soybean, canola and/or sunflower", "soybean, canola, and/or sunflower"])
def test_e06_bounded_multiway_lists(choice):
    text = f"Salt, vegetable oil ({choice}), whey"
    for term in ("soy","canola","sunflower"):
        assert check(text, term)["state"] == "potential_conflict"
    assert check(text, "milk")["presence"] == "confirmed"
    assert check(text, "salt")["presence"] == "confirmed"
    assert check("No soy and/or wheat", "wheat")["outcome"] == "no_match"
    assert check("No soy and/or wheat. Contains wheat flour", "wheat")["presence"] == "confirmed"


def test_offline_v2_scoring():
    data = score_v2.breakdown(score_v2.evaluate())
    checks = data["check"]
    assert checks["exact"][0] >= 582 and checks["exact"][1] == 586
    assert checks["reassurance"][0] == checks["assertions"][0] == 0
    assert checks["tp"] == 332 and not checks["fp"] and not checks["fn"]
    assert data["check/expected/U"]["unknown"] == 23
    assert checks["tn"] + checks["withheld_negative"] == 158
    assert data["dish"]["exact"][0] >= 51


@pytest.fixture
def trial(tmp_path, monkeypatch):
    from types import SimpleNamespace as Obj
    import json
    import experiment as exp
    from PushShoppingList.services import rule_analysis_jobs as worker
    monkeypatch.setattr(exp, "HERE", tmp_path / "fake" / "tests" / "bench" / "case")
    args = exp.parser().parse_args(["--count","3","--models","mini","--limit","3","--budget","1",
                                    "--out", str(tmp_path / "run")])
    log = []
    def reply(**fields):
        log.append(fields)
        pair = dict(ingredient=0, rule=0, finding="no_indication", reason="", verify="")
        return Obj(model=fields["model"], usage=Obj(prompt_tokens=200, completion_tokens=40, total_tokens=240),
                   choices=[Obj(finish_reason="stop", message=Obj(content=json.dumps(dict(checks=[pair]))))])
    client = Obj(chat=Obj(completions=Obj(create=reply)))
    def invoke():
        return exp.run(args, worker, lambda: client)
    def enable_mock():
        args.live = False
        args.approve = invoke()["fingerprint"]
        args.live = True
    return Obj(args=args, exp=exp, worker=worker, log=log, invoke=invoke, enable=enable_mock,
               api=client.chat.completions, reply=reply)


def test_dry_plan_and_opt_in(trial):
    t = trial
    original_prompt = t.worker.PROMPT
    assert t.invoke()["mode"] == "dry" and not t.log and not t.args.out.exists()
    # Variant A uses the archived baseline even as the production prompt evolves.
    request = t.exp.body(t.worker, t.exp.select(3)[0], "A", "mini")
    assert request["messages"][0]["content"] == t.exp.PROMPTS["A"]
    assert t.worker.PROMPT == original_prompt
    t.args.live = True
    with pytest.raises(ValueError):
        t.invoke()
    t.enable()
    t.args.prompts = "C"
    with pytest.raises(ValueError):
        t.invoke()
    t.args.limit = 2
    with pytest.raises(ValueError):
        t.invoke()
    t.args.limit = 3
    t.args.budget = t.exp.D(".2")
    with pytest.raises(ValueError):
        t.invoke()
    assert not t.log and not t.args.out.exists()


def test_scoring_and_budget_math(trial):
    exp = trial.exp
    assert exp.reserve("current") == exp.D("10.52304")
    assert exp.charge("mini",100,20,50) == exp.D("0.00013125")
    assert exp.select(24) == exp.select(120)[:24] == exp.select(240)[:24]
    for expected, finding, verdict in [("P","verify","abstain"), ("U","no_indication","unsupported_probe"),
                                       ("N","unknown","abstain"), ("X","potential_conflict","wrong_warning"),
                                       ("M","no_indication","fn"), ("N","cross_contact","fp")]:
        cid = next(c["id"] for c in corpus.CASES if c["expected"] == expected)
        assert exp.classify(cid, finding) == verdict


def test_stop_resume_and_ledger(trial):
    t = trial
    t.enable()
    def stop(**fields):
        (t.args.out / "STOP").touch()
        return t.reply(**fields)
    t.api.create = stop
    assert t.invoke()["reserved"] == 1
    t.args.resume = True
    assert t.invoke()["remaining"] == 2
    (t.args.out / "STOP").unlink()
    t.api.create = t.reply
    report = t.invoke()
    assert report["remaining"] == 0 and report["strata"]
    assert report["scores"]["mini/A"]["tokens"]["input"] == 600
    assert t.invoke() == report and len(t.log) == 3
    assert "expected" not in t.log[0]["messages"][1]["content"]
    assert not t.log[0]["store"] and t.log[0]["max_completion_tokens"] == t.exp.CAP
    t.args.prompts = "D"
    t.enable()
    with pytest.raises(ValueError, match="changed"):
        t.invoke()
    assert len(t.log) == 3


@pytest.mark.parametrize("fault", ["request","usage","completion","json","validation","interrupt"])
def test_no_free_retries(trial, fault):
    t = trial
    t.args.budget = t.exp.D(".31")
    t.enable()
    def fail(**fields):
        reply = t.reply(**fields)
        if fault == "interrupt":
            raise KeyboardInterrupt
        if fault == "request":
            raise TimeoutError("synthetic")
        if fault == "usage":
            reply.usage.total_tokens = 3
        if fault == "completion":
            reply.choices[0].finish_reason = "length"
        if fault == "json":
            reply.choices[0].message.content = "{"
        if fault == "validation":
            reply.choices[0].message.content = '{"checks":[]}'
        return reply
    t.api.create = fail
    if fault == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            t.invoke()
    else:
        assert t.invoke()["scores"]["mini/A"]["failures"][fault]
    t.args.resume = True
    result = t.invoke()
    assert t.exp.D(result["accounted_usd"]) <= t.args.budget
    if fault in ("request","usage","interrupt"):
        assert len(t.log) == result["reserved"] == 1
        assert t.exp.D(result["accounted_usd"]) == t.exp.reserve("mini")
        assert result["interrupted"] == ([0] if fault == "interrupt" else [])
    else:
        assert len(t.log) == 3 and result["scores"]["mini/A"]["invalid_rate"] == 1


def test_paired_repeats(trial):
    t = trial
    t.args.trials, t.args.prompts, t.args.models, t.args.limit = 2, "BCDE", "mini,nano", 48
    t.enable()
    result = t.invoke()
    assert len(t.log) == 48 and len(result["scores"]) == 8
    assert result["scores"]["nano/C"]["consistency"] == 1
    pairs = t.exp.compare(t.args.out, t.args.out)["paired"]
    assert pairs["mini/E vs nano/B"]["matched"] == 6


def test_new_rule_reuses_uncertain_composition_without_upgrading_it(monkeypatch):
    import time
    from PushShoppingList.services import ingredient_assessments as ai
    from PushShoppingList.services import rule_analysis as analysis
    name = "tamarind glaze"
    fact = dict(model="mock", checked=time.time(), version=ai.VERSION, independent=True,
                explanation="Possible wheat in thickener", edges=[dict(kind="possible", target="wheat")])
    data = dict(enabled=False, custom=True, model="mock", pairs={}, rows={name:fact})
    monkeypatch.setattr(ai, "snapshot", lambda: data)
    assert ai.status(name, data, ["wheat"])[0] == "complete"
    result = check(name, "wheat")
    assert result["state"] == "potential_conflict"
    assert "ai" in result["provenance"].lower() and result.get("presence") != "confirmed"
    key = analysis.key("avoid", {"terms":["wheat"]})
    assert analysis.missing(name, "", [key], data) == (key,)
    fact["checked"] -= ai.TTL + 1
    assert ai.status(name, data)[0] == "stale"
    assert not ai.evidence(name, "wheat")[0]
    fact.update(checked=time.time(), model="different")
    assert not ai.evidence(name, "wheat")[0]


def test_production_key_rejected(monkeypatch):
    import experiment as exp
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("PANTRY_EVALUATION_KEY", "dummy")
    with pytest.raises(ValueError, match="separate project"):
        exp.provider()


def test_expanded_coverage():
    import workloads
    result = workloads.measure()
    matrix = result["matrix"]
    assert [m["top_cells"] for m in matrix] == [85,170,425,850,1700]
    assert all(m["total"] == m["profiles"] and not m["actual_requests"] for m in matrix)
    assert matrix[-1]["total"] > 1700
    assert matrix[-1]["mismatches"] == [
        ["Stevia extract","N8","P"], ["Soup base>Broth>Wheat starch","P14","U"]]
    assert result["scenarios"]["recipe50"]["joint"]["requests"] == 71
