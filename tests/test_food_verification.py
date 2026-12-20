"""Exercise the real queue, job, approval and persistence boundaries with offline public pages."""
import json
import os
import time
from pathlib import Path

import pytest

from test_condition_restrictions import (admin, act, ai, batch, food, get, library, POST, reviews,
                                         rules_app, run_browser, save, source, sign_in)
from PushShoppingList.services import condition_food_allergens as allergens
from PushShoppingList.services import health_reference_discovery as discovery
from PushShoppingList.services import condition_dietary_evidence as evidence, condition_food_terms as terms

EGG = "hc022"
GUIDE = "https://medlineplus.gov/foodallergy.html"
LIST = "<h1>Food Allergies</h1><p>Major food allergens include milk, eggs, fish, peanuts, tree nuts and soybeans.</p>"
INSTRUCTION = "<h1>Food Allergies</h1><p>People with food allergies should avoid foods they are allergic to.</p>"


def review(row, url, now=None, **changes):
    page = source.fetch(url)
    result = dict(accessible=True, overall="partial", content_status="attention",
                  checks={k:dict(status="supported" if k in ("relevance", "category") else "indirect") for k in ai.CHECKS},
                  version=ai.VERSION, validator_revision=ai.VALIDATOR_REVISION, destination=url, status="partial",
                  reference_id=library.revision(url), source_hash=page["source_hash"])
    result.update(changes)
    stamp = now or time.time()
    with reviews.database() as db:
        db.execute("""INSERT INTO reviews(condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome)
                      VALUES (?,?,?,?,?,?,?,?,?)""", (row["id"],url,reviews.condition_hash(row),reviews.snapshot(row,url),
                                                      "user-a","manual",stamp,stamp,json.dumps(result)))


@pytest.fixture
def pages(admin, monkeypatch):
    row = library.records()[EGG]
    url = row["references"][0]
    pages = {url:LIST, GUIDE:INSTRUCTION}
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, ("<html><main>"+pages[url]+"</main></html>").encode()))
    monkeypatch.setattr(ai, "estimate", lambda *a, **kw:0.1)
    monkeypatch.setattr(ai, "_request", lambda *a, **kw:dict(restrictions=[]))
    review(row, url)
    return pages


def attach(pages, text=INSTRUCTION):
    row = library.records()[EGG]
    pages[GUIDE] = text
    library.update(dict(row, references=[*row["references"], GUIDE], reference_details={GUIDE:dict(reviewed_at="2025-01-01")}),
                   library.revision(library.records()))
    row = library.records()[EGG]
    review(row, row["references"][0])


def run(admin, **kwargs):
    return batch(admin, **dict(dict(complete_food=True, selected=[EGG], discover=False), **kwargs))


def preview(admin, **kwargs):
    return admin.post(POST, json=dict(action="preview", mode="restrictions", scope="selected",
                                      selected=[EGG], complete_food=True, discover=False, **kwargs)).json


@pytest.mark.parametrize("name,plural", [("Egg","Eggs"),("Peanut","PEANUTS"),("Soybean","soybeans"),
                                        ("tree nut","Tree-nuts"),("Fiber","Fibre")])
def test_grammatical_variants(name, plural):
    assert terms.equivalent(name, plural)
    assert evidence._instruction("Avoid "+plural+".", name) == "Avoid"
    assert evidence._instruction("Avoid "+plural+" oil.", name) is None
    assert evidence._instruction("Avoid "+plural+"-free foods.", name) is None


def test_association_alone(admin, pages):
    assert preview(admin, partial=False)["total"] == 0
    assert preview(admin)["attached"] == 1
    result = run(admin)
    assert result["calls"] == 0
    p, = get(admin)["queue"]
    assert p["name"] == "Egg" and p["target"] == "Allergen" and p["basis"] == "Allergen association"
    assert p["status"] == food.WAITING and p["eligible"] and "plural" in p["normalization"]
    assert p["type"] == food.PENDING
    assert run(admin)["results"][0]["unchanged"]
    assert not get(admin)["links"][EGG]
    act(admin, "accept_all", confirmed=True)
    link, = get(admin)["links"][EGG]
    assert link["association_verified"] and link["type"] == food.PENDING and not link["approved"]
    assert not food.recommendations(library.records(), library._read(with_food=True)[-1])
    run(admin, unchanged=False)
    assert not get(admin)["queue"]
    attach(pages)
    run(admin)
    act(admin, "accept_all", confirmed=True)
    updated, = get(admin)["links"][EGG]
    assert updated["id"] == link["id"] and updated["type"] == "Avoid" and updated["status"] == food.VERIFIED


def test_same_page_two_passages_reuse_saved_link(admin, pages, monkeypatch):
    row = library.records()[EGG]
    url = row["references"][0]
    pages[url] = LIST + "<p>Background.</p>" * 6 + (
        "<h2>Food labels</h2><p>People with food allergies should read labels and avoid the foods they are allergic to. "
        "This requirement is met if the label identifies the source.</p>")
    review(row, url)
    monkeypatch.setattr(ai, "_request", lambda *a, **k:pytest.fail("Direct local evidence must skip AI"))
    d, = act(admin,"definition",name="Egg")["definitions"].values()
    save(admin,EGG,[dict(id=d["id"],type="Avoid",target="Allergen")])
    result = run(admin,discover=True)
    assert result["calls"] == 0 and result["results"][0]["improved"] == 1
    p, = get(admin)["queue"]
    assert p["pid"] == "P002" and p["guidance"]["pid"] == "P010" and p["guidance"]["url"] == url
    act(admin, "accept", id=p["id"], confirmed=True)
    link, = get(admin)["links"][EGG]
    assert link["status"] == food.VERIFIED and link["id"] == d["id"]
    assert "reviewed_at" not in library.records()[EGG].get("reference_details", {}).get(url, {})


def test_sibling_allergens_and_subgroups_are_not_synonyms():
    row = library.records()[EGG]
    assert not allergens.association(row,"Egg","Major food allergens include eggplant, milk and peanuts.")
    assert not allergens.association(row,"Peanut","Major food allergens include eggs and peanuts.")
    soy = dict(row,name="Soy Allergy",aliases=["Soybean allergy"])
    assert allergens.association(soy,"Soy","Major food allergens include milk and soybeans.")
    shellfish = dict(row,name="Shellfish Allergy",aliases=["Crustacean shellfish allergy"])
    assert not allergens.association(shellfish,"Shellfish","Major food allergens include fish and crustacean shellfish.")
    assert not allergens.guidance([dict(text="People with food allergies should avoid foods they are allergic to. Except for some children.")])


def test_shared_list_once_per_job_and_no_broadening(admin, pages, monkeypatch):
    url = library.records()[EGG]["references"][0]
    pages[url] = ("<h1>Food allergies</h1><h2>Major Food Allergens</h2>"
                  "<p>This law identified eight foods as major food allergens: milk, eggs, fish, "
                  "Crustacean shellfish, tree nuts, peanuts, wheat, and soybeans.</p>"
                  "<p>A later change identified another food, declaring sesame as the 9th major food allergen.</p>")
    expected = {"Milk Allergy":"milk", "Egg Allergy":"egg", "Fish Allergy":"fish",
                "Shellfish Allergy":"crustacean shellfish", "Tree Nut Allergy":"tree nut",
                "Peanut Allergy":"peanut", "Wheat Allergy":"wheat", "Soy Allergy":"soy", "Sesame Allergy":"sesame"}
    selected = {cid:row for cid,row in library.records().items() if row["name"] in expected}
    assert len(selected) == 9
    for row in selected.values():
        assert url in row["references"]
        review(row, url)
    calls = []
    fetch = source.fetch
    def count(url):
        calls.append(url)
        return fetch(url)
    monkeypatch.setattr(source, "fetch", count)
    result = run(admin, selected=list(selected), local_only=True)
    assert result["calls"] == 0 and calls == [url]
    assert len(get(admin)["queue"]) == 9, result["results"]
    act(admin, "accept_all", confirmed=True)
    view = get(admin)
    assert not view["queue"] and calls == [url, url]
    for cid,row in selected.items():
        link, = view["links"][cid]
        assert view["definitions"][link["id"]]["name"].casefold() == expected[row["name"]]
        assert link["type"] == food.PENDING and link["association_verified"]
    assert not food.recommendations(library.records(), library._read(with_food=True)[-1])


@pytest.mark.parametrize("html", [
    "<h2>Major food allergens</h2><ul><li>Milk</li><li>Eggs</li></ul>",
    "<p>Major food allergens:</p><table><tr><td>Eggs</td></tr><tr><td>Fish</td></tr></table>",
])
def test_structured_lists(admin, pages, html):
    row = library.records()[EGG]
    pages[row["references"][0]] = "<h1>Food Allergies</h1>"+html
    review(row, row["references"][0])
    run(admin, local_only=True)
    p, = get(admin)["queue"]
    assert p["type"] == food.PENDING and p["eligible"]
    act(admin,"accept",id=p["id"],confirmed=True)
    assert get(admin)["links"][EGG][0]["association_verified"]


ALLERGY_LIST = ("<h1>Food Allergy</h1><p>Most food allergies are caused by:</p>"
                "<ul><li>Milk</li><li>Fish</li><li>Tree nuts, such as almonds, walnuts, pecans</li>"
                "<li>Crustacean shellfish, such as shrimp, crab, lobster, and crayfish</li></ul>"
                "<h2>Other information</h2><p>Testing information.</p><p>Diagnosis information.</p>"
                "<h2>Treatment</h2><p>People with food allergies should avoid foods they are allergic to.</p>")


def test_allergy_example_and_separate_guidance(admin, pages, monkeypatch):
    pages[GUIDE] = ALLERGY_LIST
    row = library.records()["hc029"]
    review(row, GUIDE)
    d, = act(admin, "definition", name="Almond")["definitions"].values()
    save(admin, row["id"], [dict(id=d["id"], type="Avoid", target="Allergen", url=GUIDE)])
    monkeypatch.setattr(ai, "_request", lambda *a, **kw:pytest.fail("Evidence already available"))
    result = run(admin, selected=[row["id"]])
    assert result["calls"] == 0 and not result["results"][0]["rejected"]
    p, = get(admin)["queue"]
    assert p["eligible"] and p["name"] == "Almond" and p["type"] == "Avoid"
    assert [b["kind"] for b in p["citations"]] == ["p", "li"]
    assert p["guidance"]["url"] == GUIDE and p["guidance"]["pid"] not in [b["pid"] for b in p["citations"]]
    assert not food.recommendations(library.records(), library._read(with_food=True)[-1])
    with pytest.raises(ValueError, match="unrelated"):
        evidence.citations(dict(passage_ids=[p["citations"][1]["pid"], p["guidance"]["pid"]]), source.fetch(GUIDE))
    act(admin, "accept", id=p["id"], confirmed=True)
    link, = get(admin)["links"][row["id"]]
    assert link["approved"] and link["passage"] == p["passage"] and link["proof"]["guidance"] == p["guidance"]


@pytest.mark.parametrize("extra", ["intro", "none", "sibling", "invented"])
def test_model_cites_list_and_distant_guidance(admin, pages, monkeypatch, extra):
    pages[GUIDE] = ALLERGY_LIST
    row = library.records()["hc029"]
    review(row, GUIDE)
    blocks = source.fetch(GUIDE)["passages"]
    bullet, = [k for k,b in blocks.items() if "almonds" in b["text"]]
    guide, = [k for k,b in blocks.items() if "avoid" in b["text"]]
    sibling, = [k for k,b in blocks.items() if b["text"] == "Milk"]
    intro = blocks[bullet]["introduced_by"]
    ids = dict(intro=[intro], none=[], sibling=[sibling], invented=["P999"])[extra] + [bullet, guide]
    proposal = dict(name="Almond", type="Avoid", target="Allergen", explanation="Provider wording",
                    verdict="supported", passage_ids=ids)
    def fake(*args, **kwargs):
        args[4]({})
        return dict(restrictions=[proposal])
    monkeypatch.setattr(ai, "_request", fake)
    result = run(admin, selected=[row["id"]], passages=False)
    assert result["calls"] == 1
    if extra in ("sibling", "invented"):
        assert result["results"][0]["rejected"] and not get(admin)["queue"]
        return
    p, = get(admin)["queue"]
    assert p["eligible"] and [b["pid"] for b in p["citations"]] == [intro, bullet]
    assert p["guidance"]["pid"] == guide and "Provider wording" not in p["explanation"]
    act(admin, "accept", id=p["id"], confirmed=True)
    assert get(admin)["links"][row["id"]][0]["approved"]


def test_unreviewed_allergen_context_then_check_saved(admin, pages, monkeypatch):
    pages[GUIDE] = ALLERGY_LIST
    row = library.records()["hc043"]
    d, = act(admin, "definition", name="Shrimp")["definitions"].values()
    save(admin, row["id"], [dict(id=d["id"], type="Avoid", target="Allergen", url=GUIDE)])
    monkeypatch.setattr(ai, "_request", lambda *a, **kw:pytest.fail("Free check"))
    def check():
        return act(admin, "check_saved", condition=row["id"], id=d["id"])
    view = check()
    context = view["passage_previews"][row["id"]][d["id"]]
    assert "shrimp" in context["citations"][1]["text"] and context["guidance"]["url"] == GUIDE
    assert not view["queue"] and not view["links"][row["id"]][0]["approved"]
    assert not library._read(with_food=True)[-1]["sources"].get(row["id"])
    assert not library.records()[row["id"]].get("reference_details")
    library.update(dict(row, reference_details={GUIDE:dict(reviewed_at="2025-01-01")}),library.revision(library.records()))
    proposal, = check()["queue"]
    assert proposal["eligible"] and proposal["name"] == "Shrimp"
    assert len(check()["queue"]) == 1
    save(admin,row["id"],[dict(id=d["id"], type="Avoid",target="Allergen", url="", passage="Manual edit")])
    assert row["id"] not in get(admin)["passage_previews"]


def test_browser_allergy_passages(admin, pages, rules_app):
    pages[GUIDE] = ALLERGY_LIST
    review(library.records()["hc029"], GUIDE)
    for cid, name in (("hc029", "Almond"), ("hc043", "Shrimp")):
        defs = act(admin, "definition", name=name)["definitions"]
        rid, = [key for key, d in defs.items() if d["name"] == name]
        save(admin, cid, [dict(id=rid, type="Avoid", target="Allergen", url=GUIDE)])
    run(admin, selected=["hc029"], local_only=True)
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"passages":True})
    assert result["errors"] == []
    view = get(admin)
    assert view["links"]["hc029"][0]["approved"]
    assert not view["links"]["hc043"][0]["approved"]


def test_allergy_bullet_relevance_preserves_source_context(admin, pages):
    from test_health_reference_reviews import finding
    pages[GUIDE] = ALLERGY_LIST
    page, row = source.fetch(GUIDE), library.records()["hc029"]
    pid, = [k for k,v in page["passages"].items() if "almonds" in v["text"]]
    intro = page["passages"][pid]["introduced_by"]
    assert ai._check(finding([row["name"]], [pid]), "relevance", row, page, [])["status"] == "unknown"
    item = finding([row["name"]], [intro, pid])
    relevance = ai._check(item, "relevance", row, page, [])
    assert relevance["status"] == "supported" and relevance["passage_ids"] == [intro, pid]
    assert ai._check(item, "name", row, page, [])["status"] == "indirect"
    assert ai._check(finding(["Peanut Allergy"], [intro, pid]), "relevance", dict(row,name="Peanut Allergy"), page, [])["status"] == "unknown"


@pytest.mark.parametrize("food,bullet,accepted", [
    ("Cashew", "Tree nuts (including almonds, walnuts, pecans, and cashews)", True),
    ("Pecan", "Tree nuts, such as almonds, pecans, and cashews", True),
    ("Nut", "Tree nuts, such as almonds, walnuts, pecans", False),
    ("Milk", "Tree nuts, such as almonds and milk chocolate", False),
    ("Almond", "Tree nuts, such as almonds, except when cooked", False),
    ("Peanut", "Tree nuts, such as almonds and walnuts", False),
    ("Shellfish", "Crustacean shellfish, such as crab and lobster", False),
])
def test_named_examples_only(food, bullet, accepted):
    row = dict(name=food+" Allergy",kind="Food allergy")
    blocks = [dict(pid="P001",kind="p", text="Most food allergies are caused by:"),
              dict(pid="P004",kind="li",introduced_by="P001",text=bullet)]
    assert bool(evidence.association_basis(row,food,blocks,"Food Allergy")) == accepted
    blocks[0]["text"] = "Foods to try:"
    assert not evidence.association_basis(row,food,blocks,"Food Allergy")


def test_independent_type_and_expiration(admin, pages):
    row = library.records()[EGG]
    d, = act(admin, "definition", name="EGGs")["definitions"].values()
    save(admin,EGG,[dict(id=d["id"], type="Limit", target="Allergen", explanation="Manual")])
    run(admin, local_only=True)
    act(admin,"accept_all",confirmed=True)
    link, = get(admin)["links"][EGG]
    assert link["association_verified"] and link["type"] == "Limit" and link["explanation"] == "Manual"
    assert not link["approved"] and not link.get("proof") and link["id"] == d["id"]
    save(admin,EGG,[dict(link, type="Review")])
    assert get(admin)["links"][EGG][0]["association_verified"]
    review(row, row["references"][0], source_hash="updated")
    assert not get(admin)["links"][EGG][0]["association_verified"]


def test_trigger_in_same_paragraph(admin, pages):
    row = library.records()["hc005"]
    url = row["references"][0]
    pages[url] = ("<h1>Celiac Disease</h1><h2>What is celiac disease?</h2>"
                  "<p>Celiac disease is a digestive disorder. The disease is triggered by eating foods containing gluten.</p>")
    review(row, url)
    d, = act(admin, "definition", name="Gluten")["definitions"].values()
    save(admin,row["id"],[dict(id=d["id"], type="Avoid", target="Ingredient")])
    run(admin, selected=[row["id"]], local_only=True)
    suggestion, = get(admin)["queue"]
    assert suggestion["eligible"] and suggestion["type"] == food.PENDING
    act(admin, "accept_all", confirmed=True)
    link, = get(admin)["links"][row["id"]]
    assert link["association_verified"] and not link["approved"]
    other = dict(text="Another disease is being discussed. The disease is triggered by eating foods containing gluten.",
                 pid="P006")
    assert not evidence.association_basis(row, "Gluten", [other], row["name"])


def test_adverse_trigger_and_incidental_mentions(admin, pages, monkeypatch):
    cid = "hc005"
    row = library.records()[cid]
    url = row["references"][0]
    pages[url] = ("<h1>Celiac Disease</h1><p>Example grain may trigger symptoms.</p>"
                  "<p>Enjoy example fruit.</p><p>Example sugar is listed here.</p>")
    review(row, url)
    def fake(*args, **kwargs):
        args[4]({})
        return dict(restrictions=[dict(name="Example "+name,type="Pending",target="Ingredient",
             explanation="Test",passage_ids=["P00"+str(n)],verdict="supported")
             for n,name in enumerate(("grain","fruit","sugar"),2)])
    monkeypatch.setattr(ai, "_request", fake)
    result = run(admin, selected=[cid])
    assert result["calls"] == 1, result
    p, = get(admin)["queue"]
    assert p["name"] == "Example grain" and p["type"] == food.PENDING
    act(admin, "dismiss", id=p["id"])
    run(admin, selected=[cid], unchanged=False)
    assert not get(admin)["queue"]


@pytest.fixture
def fiber_idea(admin, pages, monkeypatch):
    row = library.records()["hc012"]
    url = row["references"][0]
    pages[url] = ("<h1>Crohn’s Disease</h1><p>Discuss fiber with a doctor.</p>"
                  "<p>Eat a healthy, well-balanced diet.</p><p>Limit sample spice.</p>")
    review(row, url)
    idea = dict(name="Insuble fiber", type="Review", target="Nutrient", explanation="Individual tolerance varies.")
    revisions = iter(["Insoluble fiber may require review.", "Insoluble fiber may require individual review."])
    def fake(*args, **kwargs):
        if kwargs["name"] == "general_food_ideas":
            return dict(restrictions=[idea])
        if kwargs["name"] == "general_food_check":
            return dict(checks=[dict(index=0, decision="Revise", type="Review", target="Nutrient",
                        reason="Check the spelling.", explanation=next(revisions))])
        pytest.fail("No AI required for absent foods or direct instructions")
    monkeypatch.setattr(ai, "_request", fake)
    batch(admin, general=True, selected=[row["id"]])
    p, = [p for p in get(admin)["queue"] if p.get("general")]
    for _ in range(2):
        result = batch(admin, general=True, scope="food_ai_check", idea_ids=[p["id"]])
        assert not result["failed"], result["errors"]
    p, = get(admin)["queue"]
    assert p["search_name"] == "insoluble fiber" and not p["can_approve_ai"]
    return dict(selected=[row["id"]], evidence_idea_id=p["id"], evidence_food=p["search_name"])


def test_scoped_food_search_does_not_broaden_or_publish(admin, pages, fiber_idea):
    result = run(admin, **fiber_idea, fallback=True)
    report, = result["results"]
    assert result["completed"] == 1 and report["no_evidence"] and not report["rejected"]
    assert not result["calls"] and not result["suggestions"] and not result["failed"]
    for fields in (dict(selected=[EGG]), dict(evidence_food="NSAIDs"), dict(evidence_idea_id="unknown"),
                   dict(evidence_food=""), dict(selected=[]), dict(restriction_id="another")):
        params = dict(fiber_idea, **fields)
        assert admin.post(POST,json=dict(params,action="preview",mode="restrictions",scope="selected",
                                         complete_food=True)).status_code == 400
    row = library.records()["hc012"]
    url = row["references"][0]
    pages[url] += "<p>Discuss insoluble fibre with your doctor.</p>"
    review(row, url)
    result = run(admin, **fiber_idea)
    assert result["suggestions"] == 1 and not result["calls"], result
    view = get(admin)
    proposal, = [p for p in view["queue"] if not p.get("general")]
    assert proposal["name"] == "insoluble fiber" and proposal["type"] == "Review" and proposal["eligible"]
    assert not view["links"][row["id"]]
    act(admin, "accept", id=proposal["id"], confirmed=True)
    view = get(admin)
    assert not view["queue"]
    link, = view["links"][row["id"]]
    assert link["approved"] and not link["ai_approved"] and view["definitions"][link["id"]]["name"] == "insoluble fiber"


def test_focused_discovery_requires_the_precise_target(admin, pages, fiber_idea, monkeypatch):
    broad = "https://medlineplus.gov/crohns-diet.html"
    specific = "https://medlineplus.gov/crohns-foods.html"
    pages[broad] = "<h1>Crohn’s Disease</h1><p>Discuss fiber with your doctor.</p>"
    pages[specific] = "<h1>Crohn’s Disease</h1><p>Discuss insoluble fiber with your doctor.</p>"
    monkeypatch.setattr(discovery, "_configured", lambda key, limit:[broad,specific] if key.endswith("URLS") else [])
    result = run(admin, **fiber_idea, discover=True)
    assert result["results"][0]["discovered"] == 1 and not result["calls"], result
    proposal, = [p for p in get(admin)["queue"] if not p.get("general")]
    assert proposal["name"] == "insoluble fiber" and proposal["url"] == specific


def test_searching_for_another_food_preserves_the_original_idea(admin, pages, fiber_idea):
    run(admin, **dict(fiber_idea, evidence_food="sample spice"))
    proposal, = [p for p in get(admin)["queue"] if not p.get("general")]
    act(admin, "accept", id=proposal["id"], confirmed=True)
    original, = get(admin)["queue"]
    assert original["id"] == fiber_idea["evidence_idea_id"]


def test_focused_model_ignores_unrelated_results(admin, pages, fiber_idea, monkeypatch):
    row = library.records()["hc012"]
    url = row["references"][0]
    pages[url] += "<p>Insoluble fiber is mentioned in this dietary article.</p>"
    review(row, url)
    def fake(request, schema, model, actor, reserve, **kw):
        reserve({})
        assert request["targets"] == ["insoluble fiber"]
        return dict(restrictions=[dict(name=name, type="Avoid", target="Ingredient", explanation="Example",
                   passage_ids=["P999"], verdict="supported") for name in
                   ("healthy, well-balanced diet", "NSAIDs", "fruits and vegetables", "fiber", "sample spice")])
    monkeypatch.setattr(ai, "_request", fake)
    result = run(admin, **fiber_idea)
    assert result["calls"] == 1 and result["completed"] == 1 and result["results"][0]["no_evidence"], result
    assert len(get(admin)["queue"]) == 1 and not result["results"][0]["rejected"]


def test_browser_manual_excerpt_is_separate_from_approval(admin, rules_app, monkeypatch):
    d, = act(admin, "definition", name="insoluble fiber")["definitions"].values()
    entry = dict(id=d["id"], type="Review", target="Nutrient", explanation="Individual tolerance varies.",
                 passage="A sample passage about insoluble fiber.")
    save(admin, "hc012", [entry])
    _, changes, categories, kinds, stored = library._read(with_food=True)
    link, = stored["links"]["hc012"]
    link.update(origin="admin_correction", excerpt=dict(url="https://example.org/article", publisher="Example",
                title="Example article", kind="qualified", note="Context from the editor.",
                related="https://example.org/details", related_passage="Another passage from the source."))
    library._write(changes, categories, kinds, stored)
    info = admin.post(POST, json=dict(action="preview", mode="restrictions", complete_food=True,
                                     scope="food_questions")).json
    assert info["manual"] == 1 and not info["total"] and not info["max_calls"]
    monkeypatch.setattr(source, "fetch", lambda *a, **k:pytest.fail("Manual citations cannot trigger a fetch"))
    act(admin, "check_saved", condition="hc012", id=d["id"], status=400)
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "excerpt":True})
    assert result["errors"] == []
    save(admin, "hc012", [dict(entry, explanation="New wording.")])
    item, = get(admin)["links"]["hc012"]
    assert item["excerpt"] == link["excerpt"] and not item["approved"] and not item["association_verified"]
    save(admin, "hc012", [dict(entry, passage="Edited", excerpt=link["excerpt"])])
    assert "excerpt" not in get(admin)["links"]["hc012"][0]


def test_browser_focused_food_search(admin, pages, fiber_idea, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "focused":True})
    assert result["errors"] == []
    assert not get(admin)["links"]["hc012"]


def test_correction_needs_an_independent_endorsement(admin, fiber_idea, monkeypatch):
    p, = get(admin)["queue"]
    fields = dict(id=p["id"], name=p["name"], type=p["type"], target=p["target"], explanation=p["explanation"])
    act(admin,"correct_ai",confirmed=True,status=400,**fields)
    fields["name"] = p["search_name"]
    act(admin,"correct_ai",status=400,**fields)
    view = act(admin,"correct_ai",confirmed=True,**fields)
    edited, = view["queue"]
    assert edited["edited_from"] == p["id"] and edited["can_check_ai"] and not edited["can_save_ai"]
    assert not edited["can_approve_ai"] and not view["links"]["hc012"]
    act(admin,"save_ai",id=edited["id"],confirmed=True,status=400)
    act(admin,"keep_correction",id=edited["id"],confirmed=True,status=400)
    act(admin,"approve_ai_all",ids=[edited["id"]],confirmed=True,status=400)
    def check(request, *args, **kwargs):
        assert request["suggestions"][0]["name"] == "insoluble fiber"
        return dict(checks=[dict(index=0, decision="Endorse", reason="OK as written.",
                                 type="", target="", explanation="")])
    monkeypatch.setattr(ai, "_request", check)
    batch(admin,general=True,scope="food_ai_check",idea_ids=[edited["id"]],auto_approve_ai=True)
    view = get(admin)
    link, = view["links"]["hc012"]
    assert link["ai_approved"] and not link["approved"] and not link["association_verified"]
    assert not view["queue"]
    assert library._read(with_food=True)[-1]["general_suggestions"][p["id"]]["revision_check"]["decision"] == "Revise"


@pytest.fixture
def repeated_idea(admin, fiber_idea, monkeypatch):
    original, = get(admin)["queue"]
    act(admin, "keep_correction", id=original["id"], confirmed=True, status=400)
    answers = iter([("Limit", "First proposed limit."), ("Review", "Individual response varies."),
                    ("Limit", "Second proposed limit.")])

    def revise(*args, **kwargs):
        kind, explanation = next(answers)
        return dict(checks=[dict(index=0, decision="Revise", type=kind, target="Nutrient",
                                  explanation=explanation, reason="Change the classification.")])

    monkeypatch.setattr(ai, "_request", revise)
    for version, explanation in enumerate(["My first edit.", "Individual response varies."]):
        item, = get(admin)["queue"]
        view = act(admin, "correct_ai", id=item["id"], confirmed=True, name="insoluble fiber",
                   target="Nutrient", type="Review", explanation=explanation)
        edited, = view["queue"]
        options = dict(general=True, scope="food_ai_check", idea_ids=[edited["id"]], auto_approve_ai=True)
        batch(admin, **options)
        if not version:
            p, = get(admin)["queue"]
            assert p["can_keep_correction"] and p["can_check_revision"] and not p["repeated_classification"]
            batch(admin, **options)
    view = get(admin)
    assert not view["links"]["hc012"]
    p, = view["queue"]
    assert p["repeated_classification"] and p["can_keep_correction"] and not p["can_check_revision"]
    assert admin.post(POST, json=dict(options, mode="restrictions", action="preview")).status_code == 400
    monkeypatch.setattr(ai, "_request", lambda *a, **k:pytest.fail("Manual save must not call AI"))
    return p


def test_keep_admin_version_is_manual_unverified_and_single_item(admin, repeated_idea):
    pid = repeated_idea["id"]
    act(admin, "keep_correction", id=pid, status=400)
    act(admin, "keep_correction", ids=[pid], confirmed=True, status=400)
    act(admin, "approve_ai_all", ids=[pid], confirmed=True, status=400)
    act(admin, "save_ai_revision", id=pid, confirmed=True, status=400)
    with pytest.raises(ValueError):
        food.handle(dict(action="keep_correction", id=pid, revision=get(admin)["revision"], confirmed=True), "other")
    view = act(admin, "keep_correction", id=pid, confirmed=True, type="Avoid", explanation="Ignore this input.")
    assert view["summary"]["saved"] == 1 and not view["queue"]
    link, = get(admin)["links"]["hc012"]
    assert link["type"] == "Review" and link["explanation"] == "Individual response varies."
    assert link["status"] == "Admin correction · Unverified" and link["target"] == "Nutrient"
    assert not (link["approved"] or link["association_verified"] or link["ai_approved"] or link.get("ai_check"))
    saved = library._read(with_food=True)[-1]["general_suggestions"][pid]
    assert saved["closed"] == "saved" and saved["kept_correction"] and not saved["saved_revision"]
    assert saved["ai_check"]["revision"]["type"] == "Limit"
    act(admin, "keep_correction", id=pid, confirmed=True, status=400)


def test_keep_correction_protects_existing_links_and_stale_queue(admin, repeated_idea):
    pid = repeated_idea["id"]
    before = get(admin)["revision"]
    d, = act(admin, "definition", name="insoluble fiber")["definitions"].values()
    save(admin, "hc012", [dict(id=d["id"], type="Limit", target="Nutrient")])
    act(admin, "keep_correction", id=pid, revision=before, confirmed=True, status=409)
    view = get(admin)
    assert not view["queue"]
    assert any(p["id"] == pid and p["closed"] == "linked" for p in view["history"])
    act(admin, "keep_correction", id=pid, confirmed=True, status=400)
    assert get(admin)["links"]["hc012"][0]["type"] == "Limit"


def test_browser_keeps_admin_correction(admin, repeated_idea, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "keep":True})
    assert result["errors"] == []
    assert not get(admin)["queue"] and get(admin)["links"]["hc012"][0]["type"] == "Review"


@pytest.mark.parametrize("bulk", [True, False])
def test_shared_vocabulary_across_conditions(admin, pages, monkeypatch, bulk):
    selected = []
    for row in library.records().values():
        if row["name"] in ("Celiac Disease", "Gout"):
            url = row["references"][0]
            pages[url] = "<h1>"+row["name"]+"</h1><p>Example grains may trigger symptoms.</p>"
            review(row, url)
            selected.append(row["id"])
    assert len(selected) == 2
    names = iter(["Example grain", "Example grains"])
    def fake(*args, **kwargs):
        args[4]({})
        return dict(restrictions=[dict(name=next(names), type="Pending", target="Ingredient",
                    explanation="Test", passage_ids=["P002"], verdict="supported")])
    monkeypatch.setattr(ai, "_request", fake)
    run(admin, selected=selected)
    first, second = get(admin)["queue"]
    if bulk:
        act(admin, "accept_all", confirmed=True)
    else:
        act(admin, "accept", id=first["id"], confirmed=True)
        act(admin, "accept", id=second["id"], confirmed=True)
    view = get(admin)
    assert not view["queue"]
    definition, = view["definitions"].values()
    for cid in selected:
        link, = view["links"][cid]
        assert link["id"] == definition["id"] and link["association_verified"]


def test_discovery_and_private_draft(admin, pages):
    run(admin)
    original, = get(admin)["queue"]
    act(admin,"save_draft",id=original["id"])
    result = run(admin, discover=True)
    assert result["results"][0]["discovered"] == 1, result
    p, = get(admin)["queue"]
    assert p["draft"] and not p["approved_draft"] and p["eligible"] and p["guidance"]["origin"] == "discovered"
    assert not get(admin)["links"][EGG]
    act(admin,"accept",id=p["id"],confirmed=True)
    assert GUIDE not in library.records()[EGG]["references"]


def test_conflicting_instructions_and_access(admin, pages, rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-b")
    assert client.post(POST,json=dict(mode="restrictions",complete_food=True,scope="all",action="preview")).status_code == 403
    attach(pages, "<h1>Egg Allergy</h1><p>Avoid eggs.</p><p>Limit eggs.</p>")
    run(admin)
    p, = get(admin)["queue"]
    assert p["status"] == food.CONFLICT and not p["eligible"]
    act(admin,"accept_all",confirmed=True,status=400)


def test_fallback_is_opt_in_and_keeps_ideas_private(admin, pages, monkeypatch):
    assert preview(admin, existing=False)["total"] == 0
    def fake(request, *args, **kwargs):
        assert set(request) == {"condition","type"}
        return dict(restrictions=[dict(name="Egg",type="Avoid",target="Allergen",explanation="An idea.")])
    monkeypatch.setattr(ai,"_request",fake)
    run(admin, existing=False, fallback=True)
    p, = get(admin)["queue"]
    assert p["general"] and not p["eligible"] and not get(admin)["links"][EGG]
    assert preview(admin, existing=False, fallback=True)["total"] == 0


NUTS = "https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/"


def long_article(admin, pages):
    row = library.records()["hc030"]
    library.update(dict(row, references=[NUTS,GUIDE]), library.revision(library.records()))
    d, = act(admin, "definition", name="Brazil Nut")["definitions"].values()
    save(admin, row["id"], [dict(id=d["id"], type="Avoid", target="Allergen", url=NUTS)])
    filler = "".join(f"<p>Background information for research group {i}. " + "Methods and analysis. "*4 + "</p>"
                     for i in range(270))
    pages[NUTS] = ("<h1>Tree nut allergies</h1>" + filler + "<h2>Allergy findings</h2>"
                   "<p>Three nuts account for most TN allergies: cashew, Brazil nut, and walnut.1,4 "
                   + "Study results from a long article. "*13 + "</p>" + filler)
    return row["id"]


def test_food_questions_find_once_and_keep_proposals_separate(admin, pages):
    cid = long_article(admin, pages)
    opts = dict(scope="food_questions", supporting=True, complete_food=True, discover=False)

    def estimate():
        return admin.post(POST, json=dict(action="preview", mode="restrictions", **opts)).json

    assert get(admin)["links"][cid][0]["evidence_state"] == "missing"
    assert estimate()["associations"] == 1
    result = run(admin, local_only=True, **opts)
    assert result["calls"] == 0
    view = get(admin)
    item, = view["queue"]
    link, = view["links"][cid]
    assert link["evidence_state"] == item["current"]["evidence_state"] == "found"
    assert not link["approved"] and not link.get("passage")
    rows, _, _, _, stored = library._read(with_food=True)
    assert "evidence_state" not in stored["links"][cid][0]
    assert "evidence_state" not in food.catalog(rows, stored)["links"][cid][0]
    info = estimate()
    assert info["found"] == 1
    assert info["associations"] == info["max_calls"] == info["total"] == 0
    act(admin, "dismiss", id=item["id"])
    assert estimate()["associations"] == 1


@pytest.fixture
def attachment_queue(admin, pages):
    article = "https://pmc.ncbi.nlm.nih.gov/articles/PMC345678/"
    for cid, name, url in (("hc030", "Brazil Nut", NUTS), ("hc031", "Cashew", NUTS), ("hc037", "Walnut", article)):
        row = library.records()[cid]
        library.update(dict(row, references=[url, GUIDE]), library.revision(library.records()))
        defs = act(admin, "definition", name=name)["definitions"]
        rid, = [key for key, d in defs.items() if d["name"] == name]
        save(admin, cid, [dict(id=rid, type="Avoid", target="Allergen", url=url)])
        pages[url] = ("<h1>Tree nut allergies</h1><p>Three nuts account for most TN allergies: cashew, "
                      "Brazil nut, and walnut. Patients reported allergies to one or more of these nuts.</p>")
    run(admin, scope="food_questions", local_only=True)
    queue = get(admin)["queue"]
    assert len(queue) == 3 and all(p["can_attach"] and p["review_sources"] for p in queue)
    return [p["id"] for p in queue]


def test_attach_all_only_explicit_reviewed_current_items(admin, pages, attachment_queue, monkeypatch):
    ids = attachment_queue
    before = get(admin)
    fetches = []
    fetch = source.fetch
    def track(url):
        fetches.append(url)
        return fetch(url)
    monkeypatch.setattr(source, "fetch", track)
    act(admin, "attach_all", ids=ids, reviewed_sources=True, status=400)
    act(admin, "attach_all", ids=ids, confirmed=True, status=400)
    opts = dict(confirmed=True, reviewed_sources=True)
    act(admin, "attach_all", **opts, status=400)
    act(admin, "attach_all", ids=ids * 2, **opts, status=400)
    act(admin, "attach_all", ids=ids+["unknown"], **opts, status=409)
    act(admin, "accept_all", ids=ids, **opts, status=400)
    assert not fetches and get(admin)["revision"] == before["revision"]
    pages[NUTS] += "<p>The publisher changed the article.</p>"
    result = act(admin, "attach_all", ids=ids, **opts)
    assert result["summary"]["saved"] == 1 and len(result["skipped"]) == 2
    assert len(fetches) == len(set(fetches)) == 3
    assert result["links"]["hc037"][0]["status"] == food.VERIFIED
    assert not result["links"]["hc030"][0]["approved"] and not result["links"]["hc031"][0]["approved"]
    assert len(result["queue"]) == 2
    act(admin, "attach_all", ids=ids, revision=before["revision"], **opts, status=409)


def test_attach_all_rejects_new_foods_and_stale_links(admin, pages, attachment_queue):
    attach(pages)
    run(admin, local_only=True)
    view = get(admin)
    new, = [p for p in view["queue"] if p["condition"] == EGG]
    assert new["eligible"] and not new["can_attach"]
    opts = dict(confirmed=True, reviewed_sources=True)
    act(admin, "attach_all", ids=[*attachment_queue, new["id"]], **opts, status=400)
    assert get(admin)["revision"] == view["revision"]
    link, = view["links"]["hc031"]
    save(admin, "hc031", [dict(link, type="Review")])
    act(admin, "attach_all", ids=attachment_queue, **opts, status=400)
    assert not get(admin)["links"]["hc030"][0]["approved"]


def test_attach_all_rechecks_shared_guidance_before_any_write(admin, pages, attachment_queue):
    before = get(admin)
    pages[GUIDE] += "<p>New guidance.</p>"
    opts = dict(ids=attachment_queue, confirmed=True, reviewed_sources=True)
    act(admin, "attach_all", **opts, status=400)
    assert get(admin)["revision"] == before["revision"]
    pages[GUIDE] = INSTRUCTION
    after = act(admin, "attach_all", **opts)
    assert after["summary"]["saved"] == 3 and not after["queue"]
    assert len([item for item in after["history"] if item.get("closed") == "saved"]) == 3


def test_browser_attach_all(admin, rules_app, attachment_queue):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "attachAll":True})
    assert not result["errors"]
    view = get(admin)
    remaining, = view["queue"]
    assert remaining["condition"] == "hc037"
    for cid in ("hc030", "hc031"):
        link, = view["links"][cid]
        assert link["status"] == food.VERIFIED and link["proof"]["guidance"]["url"] == GUIDE
        assert link["proof"]["origin"] == "restriction_review"


def test_bulk_evidence_long_article_and_review_boundary(admin, pages):
    from PushShoppingList.services import condition_restriction_review as rr
    cid = long_article(admin, pages)
    page = source.fetch(NUTS)
    assert page["truncated"]
    full = source.dietary_view(page)
    row = library.records()[cid]
    payload = rr._request(dict(targets=["Brazil Nut"], exclude=[]), row, full)
    assert sum(map(len, payload["passages"].values())) <= source.TEXT_LIMIT
    assert len(payload["passages"]) <= source.MAX_PASSAGES
    assert "Allergy findings" in payload["passages"].values()
    opts = dict(supporting=True, selected=[cid], local_only=True)
    result = run(admin, **opts)
    assert result["supporting"] and not result["calls"] and not result["failed"]
    report, = result["results"]
    assert report["passages_found"] == 2 and report["improved"] == 1 and not report["remaining"]
    view = get(admin)
    item, = view["queue"]
    assert item["eligible"] and item["review_sources"] and item["guidance"]["url"] == GUIDE
    assert int(item["pid"][1:]) > source.MAX_PASSAGES and item["pid"] in payload["passages"]
    assert item["passage"] == full["passages"][item["pid"]]["text"]
    assert not view["links"][cid][0]["approved"]
    repeated, = run(admin, **opts)["results"]
    assert repeated["unchanged"] and repeated["awaiting"] == 1
    assert run(admin, **dict(opts, unchanged=False))["results"][0]["kept"] == 1
    act(admin,"accept_all",ids=[item["id"]],confirmed=True,reviewed_sources=True,status=400)
    act(admin,"accept",id=item["id"],confirmed=True,status=400)
    for url in (GUIDE, NUTS):
        original = pages[url]
        pages[url] += "<p>Later revision.</p>"
        act(admin,"accept",id=item["id"],confirmed=True,reviewed_sources=True,status=400)
        assert not get(admin)["links"][cid][0]["approved"]
        pages[url] = original
    link, = act(admin,"accept",id=item["id"],confirmed=True,reviewed_sources=True)["links"][cid]
    assert link["approved"] and link["proof"]["origin"] == "restriction_review"
    assert library.records()[cid] == row


def test_related_seafood_article_requires_a_named_target(admin, pages):
    url = "https://pmc.ncbi.nlm.nih.gov/articles/PMC987654/"
    for cid, ref, title in (("hc038", NUTS, "Fish and shellfish"), ("hc044", url, "Seafood allergies")):
        row = library.records()[cid]
        library.update(dict(row, references=[ref, GUIDE], reference_details={ref:dict(title=title)}),
                       library.revision(library.records()))
    d, = act(admin, "definition", name="Cod")["definitions"].values()
    save(admin, "hc038", [dict(id=d["id"], type="Avoid", target="Allergen", url=NUTS)])
    pages[NUTS] = "<h1>Fish and shellfish</h1><p>Overview of general fish allergy research and diagnostic methods.</p>"
    pages[url] = ("<h1>Seafood allergies</h1><p>Of patients who reported one or more fish allergies (n = 20), "
                  "tuna (25%) and salmon (20%) were the most frequent allergens. Other reported fish included "
                  "cod (10%) and whitefish (5%).</p>")
    report, = run(admin, selected=["hc038"], supporting=True, local_only=True, discover=True)["results"]
    assert report["discovered"] == 1 and report["awaiting"] == 1
    p, = get(admin)["queue"]
    assert p["name"] == "Cod" and p["url"] == url and p["guidance"]["url"] == GUIDE
    assert p["review_sources"] and not get(admin)["links"]["hc038"][0]["approved"]
    assert url not in library.records()["hc038"]["references"]


@pytest.mark.parametrize("text", [
    "Three nuts account for most TN allergies: cashew, Brazil nut butter, and walnut.",
    "No studies examined Brazil nut allergy.",
    "A recipe uses Brazil nuts. These nuts account for most TN allergies: cashew and walnut.",
    "Myth: These nuts account for most TN allergies: cashew, Brazil nut, and walnut.",
    "Do these nuts account for most TN allergies: cashew, Brazil nut, and walnut?",
])
def test_list_mentions_do_not_verify_an_allergy(admin, text):
    assert not allergens.association(library.records()["hc030"], "Brazil Nut", text)


def test_missing_evidence_ai_cannot_cite_unsent_paragraphs(admin, pages, monkeypatch):
    cid = long_article(admin, pages)
    indexed = source.dietary_view(source.fetch(NUTS))["passages"]
    def fake(*args, **kwargs):
        args[4]({})
        unsent = next(pid for pid in indexed if pid not in args[0]["passages"])
        return dict(restrictions=[dict(name="Brazil Nut", type="Avoid", target="Allergen",
                    verdict="supported", explanation="Avoid Brazil nuts.", passage_ids=[unsent])])
    monkeypatch.setattr(ai, "_request", fake)
    result = run(admin, selected=[cid], supporting=True, passages=False)
    assert not result["failed"] and result["calls"] == 1 and result["results"][0]["rejected"]
    assert not get(admin)["queue"]


def test_bulk_evidence_unavailable_and_empty_are_not_technical_errors(admin, pages, monkeypatch):
    cid = long_article(admin, pages)
    pages[NUTS] = "<h1>Allergies</h1><p>This reference only discusses testing for allergies and related topics.</p>"
    opts = dict(supporting=True, local_only=True, selected=[cid])
    def blocked(row, ctx, checkpoint):
        assert ctx["require_target"] and ctx["dietary_targets"] == ["Brazil Nut"]
        return [], 2
    monkeypatch.setattr(discovery, "_search", blocked)
    result = run(admin, **opts, discover=True)
    report, = result["results"]
    assert not result["failed"] and result["partial"] and not result["calls"]
    assert report["remaining"] and report["skipped_sources"] == 2
    assert report["outcome"] == "No relevant dietary guidance found"
    assert not get(admin)["queue"]
    assert run(admin, **opts, scope="food_unsuccessful")["total"] == 1
    def offline(*args, **kwargs):
        raise source.ReviewError("Unavailable")
    monkeypatch.setattr(source, "fetch", offline)
    result = run(admin, **opts)
    assert not result["failed"] and result["results"][0]["outcome"] == "Source unavailable"


def test_browser_supporting_evidence(admin, pages, rules_app):
    cid = long_article(admin, pages)
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "evidenceBatch":True})
    assert not result["errors"] and get(admin)["links"][cid][0]["approved"]


def test_changed_source_blocks_and_reports_warning(admin,pages):
    pages[library.records()[EGG]["references"][0]] += "<p>Updated.</p>"
    result = run(admin)
    assert not result["failed"] and result["partial"] == 1 and result["calls"] == 0
    assert result["results"][0]["outcome"] == "Source changed"
    assert EGG in get(admin)["verification_errors"] and not get(admin)["queue"]


def test_local_only_blocks_paid_fallback(admin, pages, monkeypatch):
    monkeypatch.setattr(ai,"_request",lambda *a,**kw:pytest.fail("Unexpected model usage"))
    attach(pages,"<h1>Egg Allergy</h1><p>Discuss your condition and read food labels for eggs.</p>")
    result = run(admin,local_only=True,passages=False,fallback=True)
    assert result["calls"] == result["max_calls"] == 0
    p, = get(admin)["queue"]
    assert p["type"] == food.PENDING and p["eligible"] and not p.get("general")
    assert p["url"] != GUIDE


def test_cross_reference_approval(admin, pages):
    attach(pages)
    before = library.records()[EGG]
    assert run(admin)["calls"] == 0
    p, = get(admin)["queue"]
    assert p["eligible"] and p["guidance"]["url"] == GUIDE and p["publisher"] == "FDA"
    assert not food.recommendations(library.records(),library._read(with_food=True)[-1])
    pages[GUIDE] += "<p>Updated</p>"
    act(admin, "accept", id=p["id"], confirmed=True, status=400)
    pages[GUIDE] = INSTRUCTION
    act(admin,"revalidate",id=p["id"])
    act(admin,"accept_all",ids=[p["id"]],confirmed=True)
    saved, = get(admin)["links"][EGG]
    assert saved["status"] == food.VERIFIED and saved["proof"]["guidance"]["pid"] == "P002"
    assert library.records()[EGG] == before
    assert preview(admin)["total"] == 0
    review(before, GUIDE, source_hash="new")
    assert get(admin)["links"][EGG][0]["status"] == food.STALE


@pytest.mark.parametrize("fields", [dict(truncated=True), dict(accessible=False), dict(overall="conflict"),
                                    dict(now=time.time()-86400*999), dict(checks={"relevance":{"status":"unknown"}})])
def test_partial_safeguards(admin, pages, fields):
    row = library.records()[EGG]
    if "now" in fields:
        with reviews.database() as db:
            db.execute("DELETE FROM reviews")
    review(row, row["references"][0], **fields)
    assert preview(admin)["total"] == 0


@pytest.mark.parametrize("text,expected", [
    ("<h1>Egg Allergy</h1><p>Avoid eggs.</p>",food.WAITING),
    ("<h1>Nutrition</h1><h2>Egg Allergy</h2><p>Avoid the following foods:</p><ul><li>Milk</li><li>Eggs</li></ul>",food.WAITING),
    ("<h1>Egg Allergy</h1><p>Avoid:</p><table><tr><td>Eggs</td></tr></table>",food.WAITING),
    ("<h1>Egg Allergy</h1><p>Do not avoid eggs.</p>",food.CONFLICT),
    ("<h1>Egg Allergy</h1><p>Some people may need to limit eggs.</p>",food.WAITING),
    ("<h1>Milk Allergy</h1><p>Avoid eggs.</p>",food.MISSING),
    ("<h1>Egg Allergy</h1><p>Avoid eggs.</p><p>Except during testing.</p>",food.WAITING)
])
def test_context(admin, pages, text, expected):
    attach(pages, text)
    # Test the instruction in isolation, without the independently valid list.
    if expected == food.MISSING:
        pages[library.records()[EGG]["references"][0]] = "<h1>Food Allergies</h1><p>Read labels carefully.</p>"
        review(library.records()[EGG],library.records()[EGG]["references"][0])
    run(admin)
    p, = get(admin)["queue"]
    assert p["status"] == expected, p
    if "Some people" in text or "Except" in text:
        assert p["type"] == "Review" and p["qualification"]
    if p["eligible"]:
        act(admin,"accept",id=p["id"],confirmed=True)


def test_existing_ai_reuses_link(admin, pages, monkeypatch):
    monkeypatch.setattr(ai, "_request", lambda *a,**kw:dict(restrictions=[
        dict(name="Egg",type="Avoid",target="Allergen",explanation="An unverified idea.")]))
    batch(admin, general=True, selected=[EGG])
    idea, = get(admin)["queue"]
    act(admin,"save_ai",id=idea["id"],confirmed=True)
    old, = get(admin)["links"][EGG]
    attach(pages,"<h1>Egg Allergy</h1><p>Avoid eating eggs.</p>")
    assert run(admin)["results"][0]["improved"] == 1
    assert get(admin)["links"][EGG][0]["origin"] == "general"
    p, = get(admin)["queue"]
    assert p["current"]["id"] == old["id"]
    act(admin,"accept",id=p["id"],confirmed=True)
    view = get(admin)
    saved, = view["links"][EGG]
    assert saved["status"] == food.VERIFIED and saved["id"] == old["id"] and len(view["definitions"]) == 1
    assert any(p.get("general") for p in view["history"])
    act(admin, "definition", name="Eggs",status=400)


@pytest.mark.parametrize("entry", ["dashboard", "saved", "pending"])
def test_browser_food_completion(admin, pages, rules_app, entry):
    if entry != "pending":
        attach(pages)
    if entry == "saved":
        d, = act(admin, "definition", name="Egg")["definitions"].values()
        save(admin, EGG, [dict(id=d["id"], type="Avoid", target="Allergen")])
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "completion":entry})
    assert result["errors"] == []
    assert get(admin)["links"][EGG][0]["status"] == (food.ASSOCIATED if entry=="pending" else food.VERIFIED)
