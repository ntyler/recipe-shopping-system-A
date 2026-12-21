"""Private rule completion exercises. All article and provider traffic is simulated."""
import os
from pathlib import Path

import pytest

from PushShoppingList.services import condition_research as research
from test_condition_auto_links import rule, first_rule
from test_condition_choices import recommendations
from test_food_profiles import add_profile, client, draft, rules_app, save
from test_health_reference_reviews import admin
from test_ingredient_image_lightbox import run_browser
from test_store_permissions import sign_in

API = "/api/food_rules/condition-research"
INBOX = "/api/master-data/health-conditions/research"
DETAILS = "/api/food_rules/condition-insights"


@pytest.fixture
def fake(monkeypatch):
    calls = []
    monkeypatch.setattr(research.ai, "model", lambda: "fixture-model")
    monkeypatch.setattr(research.ai, "estimate", lambda *args: None)
    monkeypatch.setattr(research.links.Catalog, "passages", lambda s: {})

    def search(words):
        calls.append(words)
        text = "People with Celiac Disease should avoid citric acid."
        yield dict(text=text, title="Synthetic article", url="https://pubmed.ncbi.nlm.nih.gov/123/",
                   passage="A001", publisher="Fixture", source_hash=research.library.revision(text))

    def model(data, schema, model_name, actor, reserve, **kwargs):
        reserve(data)
        calls.append(data)
        return dict(findings=[dict(term="T0", passage="P1", condition="Celiac Disease",
                                   support="direct", kind="Avoid"),
                              dict(term="T0", passage="P1", condition="Invented", support="direct", kind="Avoid"),
                              dict(term="T0", passage="P7", condition="Celiac Disease", support="direct", kind="Avoid")])

    monkeypatch.setattr(research, "_pubmed", search)
    monkeypatch.setattr(research.ai, "_request", model)
    return calls


def test_external_research_consent_integrity_privacy_and_replay(client, fake):
    body = draft(client)
    r = first_rule(body)
    quote = client.post(API, json=dict(action="preview", rules=[r, rule("organic"), rule("gluten-free"),
                                                             rule("cough syrups"), rule("red 40")]))
    assert quote.cache_control.no_store and quote.json["skipped"] == 3
    assert quote.json["price"] is None and len(quote.json["plans"]) == 2
    token = quote.json["plans"][0]["token"]
    request = dict(action="review", rules=[r], token=token)
    assert client.post(API, json=request).status_code == 400
    request.update(confirmed=True)
    assert client.post(API, json=dict(request, rules=[dict(r, terms=["red dye"])])).status_code == 400
    sign_in(client, "user-b")
    assert client.post(API, json=request).status_code == 400
    sign_in(client, "user-a")
    assert not fake
    result = client.post(API, json=request).json
    assert result["sent"] and len(result["reports"]) == 1
    assert fake[0] == ["citric acid"] and set(fake[1]) == {"terms", "passages", "rule_type"}
    assert r["label"] not in str(fake) and r["id"] not in str(fake)
    assert client.post(API, json=request).status_code == 400
    assert draft(client) == body
    m, = result["matches"]
    row = next(c for c in research.links.choices.records() if c["id"] == m["cid"])
    item = dict(rule_id=r["id"], confirmed=True, source="ai", match=m["evidence"], ticket=m["ticket"])
    c = dict(id="4"*32, master_id=m["cid"], name=row["name"], kind=row["kind"], links=[item], archived=False)
    body["dietary"]["conditions"] = [c]
    body["approvals"] = dict(conditions=[c["id"]])
    passage = item["match"]["citations"][0]
    passage["text"] += "!"
    assert save(client, body).status_code == 400
    passage["text"] = passage["text"][:-1]
    assert save(client, body).status_code == 200
    assert b"Synthetic article" not in client.get("/api/food_rules").data
    assert client.get(INBOX).status_code == 403


def test_unavailable_or_irrelevant_source_charges_no_ai(client, fake, monkeypatch):
    request = dict(action="preview", rules=[rule("red dye")])
    def check(partial):
        token = client.post(API, json=request).json["plans"][0]["token"]
        result = client.post(API, json=dict(request, action="review", token=token, confirmed=True)).json
        assert not result["sent"] and not result["matches"] and bool(result["failures"]) == partial
    check(False)
    def timeout(words):
        raise TimeoutError()
    monkeypatch.setattr(research, "_pubmed", timeout)
    check(True)
    assert fake == [["red dye"]]


def test_pubmed_reader_only_uses_requested_abstracts(monkeypatch):
    def fixture(resource, **args):
        if resource == "esearch":
            assert '"red 40"[Title/Abstract]' in args["term"]
            return b'{"esearchresult":{"idlist":["123","bad"]}}'
        assert resource == "efetch" and args["id"] == "123"
        return b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
            <Article><ArticleTitle>Sample</ArticleTitle><Abstract><AbstractText>Red <i>40</i> is named.</AbstractText>
            </Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    monkeypatch.setattr(research, "_entrez", fixture)
    ref, = research._pubmed(["red 40"])
    assert ref["text"] == "Red 40 is named." and ref["url"] == "https://pubmed.ncbi.nlm.nih.gov/123/"


def test_admin_inbox_is_explicit_and_deduplicated(admin, fake, monkeypatch):
    def search(words):
        yield dict(text="People with Example Syndrome should avoid red dye.", title="Example",
                   url="https://pubmed.ncbi.nlm.nih.gov/123/", passage="A001", source_hash="fixture")
    monkeypatch.setattr(research, "_pubmed", search)
    monkeypatch.setattr(research.ai, "_request", lambda *a, **kw:dict(findings=[
        dict(term="T0", passage="P1", condition="Example Syndrome", support="direct", kind="Avoid")]))
    r = rule("red dye")
    token = admin.post(API, json=dict(action="preview", rules=[r])).json["plans"][0]["token"]
    response = admin.post(API, json=dict(action="review", rules=[r], token=token, confirmed=True)).json
    assert not response["matches"] and not admin.get(INBOX).json["items"]
    proposal = response["reports"][0]["proposal"]
    assert admin.post(INBOX, json=dict(action="propose", token=proposal+"x")).status_code == 400
    for _ in range(2):
        item, = admin.post(INBOX, json=dict(action="propose", token=proposal)).json["items"]
        assert "Private rule" not in str(item) and item["name"] == "Example Syndrome"
    assert not admin.post(INBOX, json=dict(action="dismiss", id=item["id"])).json["items"]
    assert "Example Syndrome" not in str(research.library.records())


def test_private_insights_only_show_verified_ingredients(client, recommendations, monkeypatch):
    cid, rec = "hc009", recommendations["hc009"][0]
    fid = rec["food_id"]
    mock = research.links
    original = research.library.records_with_guide_kinds
    def records(**kwargs):
        rows, kinds, food = original(**kwargs)
        return rows, kinds, dict(food, matches={"user-a":{"private":True}})
    monkeypatch.setattr(research.library, "records_with_guide_kinds", records)
    monkeypatch.setattr(research.foods, "catalog", lambda *a:dict(links={cid:[dict(
        status=research.foods.VERIFIED, id=fid, proof=dict(url=rec["url"], publisher="Example",
        citations=[dict(pid="P012", text="Exact source passage.")], private="sensitive"))]}))
    monkeypatch.setattr(mock.ingredients, "index", lambda actor: {1:dict(name="Private name", aliases=["alias"])})
    monkeypatch.setattr(mock.ingredients, "project", lambda *args:[dict(condition=cid, restriction=fid,
                          ingredient=1, status=mock.ingredients.VERIFIED)])
    response = client.get(DETAILS)
    assert response.cache_control.no_store and b"sensitive" not in response.data
    info = response.json[cid]["details"][fid]
    assert info["ingredients"] == [dict(name="Private name", aliases=["alias"])]
    assert info["citations"][0]["text"] == "Exact source passage."
    sign_in(client, "user-b")
    assert b"Private name" not in client.get(DETAILS).data


def test_compact_rule_workspace(client, rules_app, recommendations, fake):
    script = Path(__file__).with_name("browser") / "rule_workspace.cjs"
    before = draft(client)
    add_profile(before, before["dietary"]["rows"]["require"][0]["id"], "Local", "Other")
    add_profile(before, before["dietary"]["rows"]["require"][0]["id"], "Seasonal", "Other")["enabled"] = False
    assert save(client, before).status_code == 200
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"screens": os.getenv("RULES_QA")})
    assert result == {"errors": [], "writes": 1}
    after = draft(client)
    assert before["food_rules"]["avoid"] == after["food_rules"]["avoid"]
    assert len(after["food_rules"]["review"]) == 1
    assert after["food_rules"]["prefer"] == [{"label": "Check local produce", "terms": ["apple", "pear"]}]
    item, = after["dietary"]["rows"]["prefer"]
    assert item["paused"] and not item["independent"]
    assert item["id"] in after["dietary"]["profiles"][0]["rule_ids"]
    assert client.get("/api/food_rules").json["food_rules"]["prefer"] == []
    condition, = after["dietary"]["conditions"]
    assert condition["master_id"] == "hc009"
    assert condition["links"][0]["source"] == "library"
    assert set(after["dietary"]["rule_notes"].values()) == {"Private citrus note", "Household choice"}
    decision, = after["dietary"]["link_decisions"].values()
    assert decision["action"] == "preference"
    assert not fake


def test_rule_evidence_books(client, rules_app, recommendations, fake, monkeypatch):
    # The same food has different excerpts for two conditions. The first also
    # has a separate guidance article. No general condition reference qualifies.
    rec = recommendations["hc009"][1]
    other = dict(rec, url="https://medlineplus.gov/second.html")
    recommendations["hc002"].append(other)
    def proof(url, pid, text):
        return dict(url=url, publisher="Fixture", title="Sample " + pid,
                    citations=[dict(pid=pid, text=text)])
    first = proof(rec["url"], "P001", "First article excerpt.")
    first["guidance"] = proof("https://medlineplus.gov/guidance.html", "P002", "Separate guidance.")
    second = proof(other["url"], "P003", "Second condition only.")
    monkeypatch.setattr(research.foods, "catalog", lambda *args: dict(links={
        cid: [dict(id=rec["food_id"], status=research.foods.VERIFIED, last_reviewed="2026-01-02", proof=item)]
        for cid, item in [("hc009", first), ("hc002", second)]
    }))
    body = draft(client)
    citric, nitrate, nitrite = [row["id"] for row in body["dietary"]["rows"]["avoid"]]
    def condition(cid, name, item):
        return dict(id=cid[-1]*32, master_id=cid, kind="Medical condition", name=name, archived=False,
                    links=[dict(rule_id=citric, source="guidance", confirmed=True, library=item)])
    a = condition("hc009", "First condition", rec)
    b = condition("hc002", "Second condition", other)
    a["links"].extend([dict(rule_id=nitrate, source="ai", confirmed=True),
                       dict(rule_id=nitrite, source="manual", confirmed=True)])
    body["dietary"]["conditions"] = [a, b]
    body["approvals"] = dict(conditions=[a["id"], b["id"]])
    assert save(client, body).status_code == 200
    before = draft(client)
    script = Path(__file__).with_name("browser") / "rule_evidence.cjs"
    assert run_browser(rules_app, script.read_text(encoding="utf8"), {}) == {"errors": []}
    assert draft(client) == before and not fake
    sign_in(client, "user-b")
    assert not draft(client)["dietary"].get("conditions")


def test_rule_completion_browser(client, rules_app, recommendations, fake):
    script = Path(__file__).with_name("browser") / "condition_completion.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
    body = draft(client)
    assert len(body["dietary"]["conditions"]) == 1
    assert len(body["dietary"]["conditions"][0]["links"]) == 2
    assert body["food_rules"]["review"][0]["label"] == "Sodium"


def test_research_fills_empty_manual_link_without_replacing_note(client, rules_app, fake):
    body = draft(client)
    row = next(c for c in research.links.choices.records() if c["name"] == "Celiac Disease")
    item = dict(rule_id=first_rule(body)["id"], confirmed=True, source="manual", reason="Personal note")
    c = dict(id="7"*32, master_id=row["id"], name=row["name"], kind=row["kind"], links=[item], archived=False)
    body["dietary"]["conditions"] = [c]
    body["approvals"] = dict(conditions=[c["id"]])
    assert save(client, body).status_code == 200
    script = Path(__file__).with_name("browser") / "condition_completion.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"manual": True})
    assert result["errors"] == []
    after = draft(client)
    assert after["food_rules"] == body["food_rules"]
    condition, = after["dietary"]["conditions"]
    link, = condition["links"]
    assert link["source"] == "ai" and link["match"]["citations"][0]["research"]
    assert link["reason"] == item["reason"] and "Personal note" not in str(fake)


def test_admin_research_browser(admin, rules_app, fake, monkeypatch):
    def search(words):
        yield dict(text="People with Example Syndrome should avoid citric acid.", title="Example",
                   url="https://pubmed.ncbi.nlm.nih.gov/123/", passage="A001", source_hash="fixture")
    monkeypatch.setattr(research, "_pubmed", search)
    monkeypatch.setattr(research.ai, "_request", lambda *args, **kwargs: dict(findings=[
        dict(term="T0", passage="P1", condition="Example Syndrome", support="direct", kind="Avoid")]))
    setup = draft(admin)
    rows = setup["dietary"]["rows"]
    add_profile(setup, rows["require"][0]["id"], "Organic", "Dietary preference")
    add_profile(setup, rows["avoid"][0]["id"], "Additives", "Dietary preference")
    add_profile(setup, rows["avoid"][1]["id"], "Preservatives", "Dietary preference")
    assert save(admin, setup).status_code == 200
    before = draft(admin)
    script = Path(__file__).with_name("browser") / "condition_completion.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"admin": True, "screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
    assert draft(admin) == before and len(admin.get(INBOX).json["items"]) == 1
    assert "Example Syndrome" not in str(research.library.records())
