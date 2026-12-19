"""Exercise the real queue, job, approval and persistence boundaries with offline public pages."""
import json
import os
import time
from pathlib import Path

import pytest

from test_condition_restrictions import (admin, act, ai, batch, food, get, library, POST, reviews,
                                         rules_app, run_browser, save, source, sign_in)
from PushShoppingList.services import condition_food_allergens as allergens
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
                      VALUES (?,?,?,?,?,?,?,?,?)""", (EGG,url,reviews.condition_hash(row),reviews.snapshot(row,url),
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
    assert p["status"] == food.MISSING and not p["eligible"] and "plural" in p["normalization"]
    act(admin, "accept_all", confirmed=True, status=400)
    assert run(admin)["results"][0]["unchanged"]
    assert not get(admin)["links"][EGG]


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


def test_changed_source_blocks_and_reports_failure(admin,pages):
    pages[library.records()[EGG]["references"][0]] += "<p>Updated.</p>"
    result = run(admin)
    assert result["failed"] == 1 and result["calls"] == 0
    assert EGG in get(admin)["verification_errors"] and not get(admin)["queue"]


def test_local_only_blocks_paid_fallback(admin, pages, monkeypatch):
    monkeypatch.setattr(ai,"_request",lambda *a,**kw:pytest.fail("Unexpected model usage"))
    attach(pages,"<h1>Egg Allergy</h1><p>Discuss your condition and read food labels for eggs.</p>")
    result = run(admin,local_only=True,passages=False,fallback=True)
    assert result["calls"] == result["max_calls"] == 0
    assert all(not p["eligible"] and not p.get("general") for p in get(admin)["queue"])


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


@pytest.mark.parametrize("entry", ["dashboard", "saved"])
def test_browser_food_completion(admin, pages, rules_app, entry):
    attach(pages)
    if entry == "saved":
        d, = act(admin, "definition", name="Egg")["definitions"].values()
        save(admin, EGG, [dict(id=d["id"], type="Avoid", target="Allergen")])
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "completion":entry})
    assert result["errors"] == []
    assert get(admin)["links"][EGG][0]["status"] == food.VERIFIED
