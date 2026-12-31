"""Personal and combined decisions share the existing account and family roster."""
import json
import os
from pathlib import Path
from uuid import uuid4

from test_food_profiles import client, draft
from test_rules_editor import rules_app, data_dir
from test_store_permissions import sign_in
from test_ingredient_image_lightbox import run_browser
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services.product_food_checks import evaluate_product

URL = "/api/personal-profiles"


def read(client):
    response = client.get(URL)
    assert response.status_code == 200, response.data
    return response.get_json()


def change(client, action, **fields):
    before = read(client)
    data = dict(action=action, revision=before["revision"], **fields)
    if action != "select":
        preview = client.post(URL, json=data)
        assert preview.status_code == 200, preview.data
        data["confirm"] = preview.get_json()["preview"]
        assert before == read(client)
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.data
    return read(client)


def test_migration_and_scope(client, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    original = json.loads(path.read_text())
    owner = draft(client)
    first = read(client)
    assert first["single"] == "me" and len(first["merged"]) == 4
    assert json.loads(path.read_text()) == original
    new = change(client, "create", name="Avery")
    pid = new["people"][-1]["id"]
    assert json.loads(path.with_name("food_rules.before-personal-profiles.json").read_text()) == original
    assert client.post(URL, json=dict(action="select", revision=first["revision"], people=[pid])).status_code == 409
    assert not change(client, "select", people=[pid])["merged"]
    assert client.post("/api/food_rules", json=owner).status_code == 409
    personal = draft(client)
    assert not any(personal["food_rules"].values()) and not personal["dietary"]["profiles"]
    personal["food_rules"]["avoid"].append({"label": "Plain only", "terms": ["organic"]})
    personal["dietary"]["rows"]["avoid"].append(dict(id=uuid4().hex, independent=True, origin="manual"))
    result = client.post("/api/food_rules", json=personal)
    assert result.status_code == 200, result.data
    assert len(change(client, "select", people=["me", pid])["merged"]) == 5
    assert read(client)["conflicts"] == ["Certified organic"]
    assert client.post("/api/food_rules", json=draft(client)).status_code == 409
    effective = client.get("/api/food_rules").get_json()["food_rules"]
    assert "Avery" not in str(effective) and pid not in str(effective)
    assert not evaluate_product({"name": "organic apple"}, effective)["ok"]
    assert change(client, "select", people=["me"])["merged"] == first["merged"]
    assert draft(client)["food_rules"] == owner["food_rules"]
    sign_in(client, "user-b")
    assert len(read(client)["people"]) == 1
    assert client.post(URL, json=dict(action="select", revision=read(client)["revision"], people=[pid])).status_code == 400


def test_shared_rules_and_overrides(client):
    new = change(client, "create", name="Alex")
    pid = new["people"][-1]["id"]
    ids = [r["id"] for r in new["records"] if r["category"] == "avoid"]
    change(client, "assign", owner="me", rules=ids, people=["*"])
    modified = draft(client)
    modified["food_rules"]["avoid"][0]["label"] = "Updated label"
    res = client.post("/api/food_rules", json=modified)
    assert res.status_code == 409 and "Alex" in str(res.get_json()["checks"]["shared"])
    assert len(change(client, "select", people=[pid])["merged"]) == 3
    assert not any(draft(client)["food_rules"].values())
    assert len(change(client, "remove", owner="me", rules=ids[:1], people=[pid])["merged"]) == 2
    change(client, "override", owner="me", rules=ids[1:2], people=[pid])
    assert len(draft(client)["food_rules"]["avoid"]) == 1
    change(client, "select", people=["me"])
    change(client, "copy", owner="me", rules=ids, people=[pid])
    change(client, "select", people=[pid])
    assert len(draft(client)["food_rules"]["avoid"]) == 2
    assert not draft(client)["dietary"].get("conditions")
    merged = change(client, "select", people=["*"])["merged"]
    assert len(merged) == 4 and len(merged[1]["people"]) == 2
    assert len(change(client, "archive", id=pid)["merged"][1]["people"]) == 1
    assert len(change(client, "restore", id=pid)["merged"][1]["people"]) == 2


def test_pausing_shared_rule_confirms_impact_and_preserves_recipients(client):
    person = change(client, "create", name="Alex")["people"][-1]["id"]
    rid = draft(client)["dietary"]["rows"]["avoid"][0]["id"]
    change(client, "assign", owner="me", rules=[rid], people=["*"])
    for paused in (True, False):
        data = draft(client)
        data["dietary"]["rows"]["avoid"][0]["paused"] = paused
        res = client.post("/api/food_rules", json=data)
        assert res.status_code == 409
        assert res.get_json()["checks"]["shared"][0]["id"] == rid
        data["approvals"] = {"shared": [rid]}
        assert client.post("/api/food_rules", json=data).status_code == 200
        shared = change(client, "select", people=[person])
        assert len(shared["merged"]) == (0 if paused else 1)
        record = next(r for r in shared["records"] if r["id"] == rid)
        assert person in record["recipients"] and record["active"] is not paused
        change(client, "select", people=["me"])


def test_rule_reasons_stay_with_the_owner_and_require_confirmation(client):
    person = change(client, "create", name="Alex")["people"][-1]["id"]
    rid = draft(client)["dietary"]["rows"]["avoid"][0]["id"]
    change(client, "assign", owner="me", rules=[rid], people=["*"])
    original = client.get("/api/food_rules").json["food_rules"]
    data = draft(client)
    note = "Private household reason"
    data["dietary"]["rule_notes"] = {rid: note}
    assert client.post("/api/food_rules", json=data).status_code == 400
    data["approvals"] = {"rule_notes": True}
    for invalid in ("x"*241, "name@example.test", 42):
        data["dietary"]["rule_notes"][rid] = invalid
        assert client.post("/api/food_rules", json=data).status_code == 400
    data["dietary"]["rule_notes"][rid] = note
    assert client.post("/api/food_rules", json=data).status_code == 200
    assert client.get("/api/food_rules").json["food_rules"] == original
    assert note not in str(read(client))
    legacy = draft(client)
    assert legacy["dietary"].pop("rule_notes") == {rid: note}
    assert client.post("/api/food_rules", json=legacy).status_code == 200
    change(client, "select", people=[person])
    assert note not in str(draft(client))
    change(client, "select", people=["me"])
    data = draft(client)
    assert data["dietary"]["rule_notes"] == {rid: note}
    data["dietary"]["rule_notes"] = {}
    data["approvals"] = {"rule_notes": True}
    assert client.post("/api/food_rules", json=data).status_code == 200
    assert "rule_notes" not in draft(client)["dietary"]


def test_list_and_label(client):
    new = change(client, "create", name="Alex")
    pid = new["people"][-1]["id"]
    result = change(client, "list", list="current", people=[pid])
    with client.application.test_request_context():
        from flask import session
        with client.session_transaction() as saved:
            session.update(saved)
        assert not any(food.shopping_rules().values())
        assert len(food.load_food_rules()["avoid"]) == 3
    payload = dict(revision=result["revision"], action="label", label="organic rice, citric acid")
    assert client.post(URL, json=payload).get_json()["checks"][0]["blocked_by"] == ["No citric acid"]
    payload.update(barcode="12345678", label="")
    assert not client.post(URL, json=payload).get_json()["has_label"]


def test_profile_permissions_and_external_archive(client):
    assert client.get(URL + "?viewer_user_id=user-b").status_code == 403
    created = change(client, "create", name="Alex")
    pid = created["people"][-1]["id"]
    change(client, "select", people=[pid])
    stale = draft(client)
    assert client.patch("/api/meal-plan/members/" + pid, json={"archived": True}).status_code == 200
    assert read(client)["selected"] == ["me"]
    assert client.post("/api/food_rules", json=stale).status_code == 409
    assert len(draft(client)["food_rules"]["avoid"]) == 3
    assert client.application.test_client().get(URL).status_code in (401, 403)


def test_meal_people_and_recovery(client, monkeypatch):
    from PushShoppingList.services import personal_profiles as people
    from PushShoppingList.services.meal_plan_shopping_service import _review_people
    before = read(client)
    with monkeypatch.context() as m:
        def unavailable(*args, **kwargs):
            raise OSError("Disk unavailable")
        m.setattr(people, "atomic_write_json", unavailable)
        data = dict(action="create", name="Lee", revision=before["revision"])
        data["confirm"] = client.post(URL, json=data).json["preview"]
        assert client.post(URL, json=data).status_code == 503
    assert read(client) == before
    new = change(client, "create", name="Taylor")
    pid = new["people"][-1]["id"]
    assert len(change(client, "link", id=pid)["people"]) == 1
    with client.application.test_request_context():
        from flask import session
        with client.session_transaction() as saved:
            session.update(saved)
        messages = _review_people([{"recipe_name": "Soup", "people": [pid],
                                    "items": [{"name": "citric acid"}]}])
        assert len(messages) == 1 and "No citric acid" in messages[0]
    assert change(client, "link", id="")["people"][-1]["id"] == pid


def test_copies_and_saved_products(client):
    from PushShoppingList.services.product_selection_service import recheck_personal_choices
    from test_food_profiles import add_rule, add_profile
    body = draft(client)
    rid = add_rule(body)
    private = add_profile(body, rid)
    body["approvals"] = {"consent": [private["id"]]}
    assert client.post("/api/food_rules", json=body).status_code == 200
    new = change(client, "create", name="Remy", source="me", rules=[rid])
    pid = new["people"][-1]["id"]
    change(client, "select", people=[pid])
    personal = draft(client)
    assert private["name"] not in str(personal) and rid not in str(personal)
    assert len(personal["food_rules"]["review"]) == 1
    assert not personal["dietary"]["profiles"]
    product = {"product_name": "Soda", "ingredients": "water, citric acid", "viable": True}
    choice = {"selected_product": dict(product), "candidates": [dict(product)], "store_results_list": [
        {"best_product": dict(product), "valid_alternatives": [dict(product)]}]}
    recheck_personal_choices(choice, personal["food_rules"])
    assert choice["selected_product"]
    recheck_personal_choices(choice, body["food_rules"])
    assert not choice["selected_product"] and not choice["candidates"][0]["viable"]
    assert not choice["store_results_list"][0]["valid_alternatives"]


def test_switcher(rules_app):
    script = Path(__file__).with_name("browser") / "personal_profiles.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []


def test_scan_barcode_recipe_badges(rules_app):
    from flask import session
    from PushShoppingList.services import pantry_service, recipe_edit_service, recipe_url_service

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry_service.save_pantry_inventory({"items": [
            dict(barcode="12345678", ingredient_name="Broth", product_name="Vegetable broth",
                 ingredients="Water, citric acid"),
        ]})
        urls = []
        for title, ingredient, inferred in [("Lentil soup", "broth", True), ("Bean soup", "broth", False),
                                             ("Tea", "water", True)]:
            url = f"https://example.com/recipe-{len(urls)}"
            urls.append(url)
            recipe_edit_service.save_recipe_output(url, {
                "source_url": url, "recipe_title": title, "ai_inferred": inferred,
                "ingredients": [{"ingredient": ingredient}],
            })
        recipe_url_service.save_recipe_urls(urls)
    script = Path(__file__).with_name("browser") / "personal_profiles.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"barcode": True, "screens": os.getenv("RULES_QA")})
    assert result["errors"] == []


def test_edit_person_rules_without_switching(client):
    pid = change(client, "create", name="Nate")["people"][-1]["id"]
    change(client, "select", people=["*"])
    url = "/sections/rules?viewer_user_id=user-a&edit_person=" + pid
    response = client.get(url)
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    data = json.loads(response.get_data(as_text=True).split('id="rulesEditorData">')[1].split("</script>")[0])
    body = {key: data[key] for key in ("food_rules", "dietary", "edit_person", "viewer_user_id")}
    assert not any(body["food_rules"].values())
    body["food_rules"]["avoid"].append({"label": "No kelp", "terms": ["kelp"]})
    body["dietary"]["rows"]["avoid"].append(dict(id=uuid4().hex, independent=True, origin="manual"))
    assert client.post("/api/food_rules", json=dict(body, edit_person="me")).status_code == 409
    assert client.post("/api/food_rules", json=dict(body, viewer_user_id="user-b")).status_code == 403
    result = client.post("/api/food_rules", json=body)
    assert result.status_code == 200, result.data
    state = read(client)
    assert state["selected"] == ["*"]
    assert [r["owner"] for r in state["records"] if r["label"] == "No kelp"] == [pid]
    assert "kelp" in str(client.get("/api/food_rules").get_json()["food_rules"])
    assert client.post("/api/food_rules", json=body).status_code == 409
    change(client, "archive", id=pid)
    assert client.get(url).status_code == 400
    assert client.post("/api/food_rules", json=body).status_code == 400
    sign_in(client, "user-b")
    assert client.get(url).status_code == 403


def test_shopping_profile_edit(rules_app, client):
    change(client, "create", name="Nate")
    change(client, "create", name="Gary")
    script = Path(__file__).with_name("browser") / "personal_profiles.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA"), "edit": True})
    assert result["errors"] == []
    assert read(client)["selected"] == ["me"]
    assert [row["owner"] for row in read(client)["records"] if row["label"] == "Check kelp"] == [result["gary"]]


def test_profile_rule_library(rules_app, client):
    from test_food_profiles import add_profile, save
    doc = draft(client)
    rows = doc["dietary"]["rows"]
    add_profile(doc, rows["require"][0]["id"], "Organic", "Dietary preference")
    add_profile(doc, rows["avoid"][0]["id"], "Additives", "Dietary preference")
    for kind, label, terms in [
        ("avoid", "No BHA", ["bha", "butylated hydroxyanisole"]),
        ("avoid", "No BHT", ["bht", "butylated hydroxytoluene"]),
        ("review", "Check sweeteners", ["corn syrup", "high fructose corn syrup", "agave", "maltose", "glucose", "dextrose"]),
        ("review", "Check dyes", ["red 40", "blue 1", "yellow 6"]),
        ("prefer", "Whole grains", ["oats", "whole wheat"]),
        ("prefer", "Local produce", ["locally grown"]),
        ("prefer", "Fresh herbs", ["basil", "parsley"]),
        ("prefer", "Plant protein", ["beans", "lentils"]),
        ("prefer", "Cold pressed oils", ["cold pressed"]),
    ]:
        rid = uuid4().hex
        doc["food_rules"][kind].append(dict(label=label, terms=terms))
        rows[kind].append(dict(id=rid, independent=True, origin="manual"))
    assert save(client, doc).status_code == 200
    before = draft(client)
    script = Path(__file__).with_name("browser") / "personal_profiles.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA"), "library": True})
    assert result["errors"] == []
    assert draft(client) == before
