"""Equipment tools run against the isolated registry and session fixtures."""
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from test_ingredient_classifications import (
    HEADERS, URL, classified, shop, packages, kitchen, studio, wheat_recipe, rules_app,
    reviewed, recipe_client, run_browser,
)

API = "/api/master-data/equipment/selection"
HISTORY = "/api/edit-history?area=equipment"


@pytest.fixture
def equipment(classified):
    app, path = classified
    with sqlite3.connect(path) as db:
        ids = {}
        for name in ("Frying pan", "Fry pan", "Saucepan", "Sauce pan", "Blender",
                     "Immersion blender", "Mixing bowls", "Mixing bowl", "Kitchen tool", "Cake pan", "Scale"):
            ids[name] = db.execute("""INSERT INTO equipment
                (user_id,name,normalized_name,equipment_section,created_at,updated_at)
                VALUES ('user-a',?,?,'MISC','','') RETURNING id""", (name, name.lower())).fetchone()[0]
        db.execute("""UPDATE equipment SET equipment_section_user_confirmed=1 WHERE name='Fry pan'""")
        db.execute("UPDATE equipment SET equipment_section='MEASURING' WHERE name='Scale'")
        db.executemany("""INSERT INTO recipe_equipment (user_id,equipment_id,recipe_id)
                          VALUES ('user-a',?,?)""", [(ids[n], URL) for n in ("Frying pan", "Saucepan")])
    return app, path, ids


def call(app, operation, status=200, **body):
    response = app.client.post(API, json=dict({"owner": "user-a", "scope": "mine", "operation": operation}, **body),
                               headers=HEADERS)
    assert response.status_code == status, response.get_data(as_text=True)[:500]
    return response.json


def snapshot(path):
    with sqlite3.connect(path) as db:
        return [db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
                for table in ("equipment", "recipe_equipment")]


def test_scoped_tools(equipment):
    app, path, ids = equipment
    with sqlite3.connect(path) as db:
        foreign = db.execute("UPDATE equipment SET user_id='user-b' WHERE name='Scale' RETURNING id").fetchone()[0]
    assert app.client.post(API, json={}).status_code == 403
    call(app, "choices", 400, owner="user-b")
    call(app, "choices", 400, scope="all")
    for raw in ([], [False], [1, 1], ["2"]):
        call(app, "usage", 400, ids=raw)
    call(app, "usage", 409, ids=[foreign])
    before = path.read_bytes()
    data = call(app, "choices", search="blender", section="MISC")
    assert set(data["filtered"]) == {ids["Blender"], ids["Immersion blender"]}
    assert foreign not in data["all"]
    assert set(data["groups"]["used"]) == {ids["Frying pan"], ids["Saucepan"]}
    assert len(data["groups"]["duplicates"]) == 6
    assert ids["Kitchen tool"] in data["groups"]["low"]
    assert ids["Fry pan"] not in data["groups"]["unconfirmed"]
    pairs = call(app, "duplicates", ids=data["all"])["pairs"]
    assert len(pairs) == 3 and not any("blender" in str(p).lower() for p in pairs)
    usage = call(app, "usage", ids=data["all"])["usage"]
    assert len(usage) == 1 and len(usage[0]["items"]) == 2 and usage[0]["href"]
    assert before == path.read_bytes()


@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_review_apply_history(equipment, mode):
    app, path, ids = equipment
    before = snapshot(path)
    body = dict(ids=list(ids.values()), mode=mode)
    if mode == "manual":
        call(app, "review", 400, **body, section="FAKE")
        body["section"] = "COOKWARE"
    data = call(app, "review", **body)
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["Frying pan"]["checked"] and rows["Frying pan"]["section"] == "COOKWARE"
    assert not rows["Fry pan"]["checked"]
    assert rows["Fry pan"]["eligible"] == (mode == "manual")
    if mode == "automatic":
        assert not rows["Cake pan"]["checked"] and rows["Cake pan"]["unresolved"]
        assert not rows["Scale"]["eligible"]
        assert rows["Blender"]["section"] == "APPLIANCES"
    body["revision"] = data["revision"]
    selected = [ids["Frying pan"], ids["Fry pan"]]
    call(app, "apply", 400 if mode == "manual" else 409, **body, approved=selected)
    assert before == snapshot(path)
    if mode == "automatic":
        selected[1] = ids["Mixing bowl"]
    body.update(approved=selected, replaceConfirmed=True)
    assert call(app, "apply", **body)["count"] == 2
    after = snapshot(path)
    assert after[0] != before[0] and after[1] == before[1]
    with sqlite3.connect(path) as db:
        assert db.execute("""SELECT equipment_section, equipment_section_user_confirmed
                             FROM equipment WHERE name='Frying pan'""").fetchone() == ("COOKWARE", mode == "manual")
    call(app, "apply", 409, **body)
    entries = app.client.get(HISTORY+"&record=equipment", headers=HEADERS).json["undo"]
    assert len(entries) == 1 and entries[0]["bulk"]
    for direction, expected in [("undo", before), ("redo", after)]:
        response = app.client.post(HISTORY, headers=HEADERS,
                                   json=dict(record="equipment", id=entries[0]["id"], direction=direction))
        assert response.status_code == 200, response.json
        assert snapshot(path) == expected
    with sqlite3.connect(path) as db:
        db.execute("UPDATE equipment SET name='Skillet' WHERE name='Frying pan'")
    response = app.client.post(HISTORY, headers=HEADERS,
                               json=dict(record="equipment", id=entries[0]["id"], direction="undo"))
    assert response.status_code == 409


def test_explicit_ai_only(equipment, monkeypatch):
    from PushShoppingList.services import ingredient_store_section_review_service as ai
    app, path, ids = equipment
    uid = ids["Kitchen tool"]
    body = dict(ids=[uid, ids["Fry pan"], ids["Blender"]], mode="automatic")
    before = snapshot(path)
    calls = []
    def answer(client, payload, **kwargs):
        calls.append(json.loads(payload["messages"][1]["content"])["items"])
        result = json.dumps(dict(opinions=[dict(id=i, section="COOKWARE") for i in body["ids"]]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=result))])
    monkeypatch.setattr(ai, "get_openai_client", lambda: None)
    monkeypatch.setattr(ai, "throttled_chat_completion", answer)
    monkeypatch.setattr(ai, "record_openai_usage", lambda *a, **kw: None)
    body["revision"] = call(app, "review", **body)["revision"]
    assert not calls
    opinion = call(app, "opinion", **body)
    assert [i["id"] for i in calls[0]] == [uid] and len(opinion["opinions"]) == 1
    call(app, "apply", 409, **body, approved=[uid], opinion="invalid")
    assert before == snapshot(path)
    assert call(app, "apply", **body, approved=[uid], opinion=opinion["token"])["count"] == 1


def test_alias_and_option_usage(equipment, monkeypatch):
    from PushShoppingList.services import recipe_equipment_requirement_service as requirements
    app, path, ids = equipment
    uid = ids["Kitchen tool"]
    monkeypatch.setenv("RECIPE_EQUIPMENT_SCHEMA_WRITES_ENABLED", "true")
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        requirements.ensure_structured_equipment_schema(db, authorized=True)
        aid = db.execute("""INSERT INTO equipment_aliases
            (user_id,equipment_id,alias_name,alias_key,created_at,updated_at)
            VALUES ('user-a',?,'Stand mixer','stand mixer','','') RETURNING id""", (uid,)).fetchone()[0]
        req = db.execute("""INSERT INTO recipe_equipment_requirements
            (requirement_id,user_id,recipe_id,created_at,updated_at)
            VALUES ('r1','user-a',?,'','') RETURNING id""", (URL,)).fetchone()[0]
        db.execute("""INSERT INTO recipe_equipment_options
            (option_id,user_id,requirement_id,equipment_id,matched_alias_id,created_at,updated_at)
            VALUES ('o1','user-a',?,?,?,'','')""", (req, ids["Frying pan"], aid))
    data = call(app, "usage", ids=[uid, ids["Frying pan"]])
    assert len(data["usage"]) == 1 and not data["unused"]
    roles = {i["name"]: i["roles"] for i in data["usage"][0]["items"]}
    assert roles == {"Kitchen tool": ["Alias"], "Frying pan": ["Equipment", "Option"]}
    body = dict(mode="automatic", ids=[uid])
    review = call(app, "review", **body)
    item = review["rows"][0]
    assert item["checked"] and item["section"] == "APPLIANCES" and item["source"] == "Alias"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE equipment_aliases SET alias_name='Rolling pin' WHERE id=?", (aid,))
    call(app, "apply", 409, **body, approved=[uid], revision=review["revision"])


def test_equipment_browser(equipment):
    app, _, _ = equipment
    cookie = app.client.get_cookie(app.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "equipment_selection.cjs"
    assert run_browser(app.app, f"require({json.dumps(str(script.resolve()))})",
                       dict(cookie=dict(name=cookie.key, value=cookie.value)), timeout=280) == {"ok": True}
