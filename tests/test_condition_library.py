"""The public catalog and private health conditions have separate permissions and lifetimes."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from PushShoppingList.services import condition_library as library, user_account_service as accounts
from PushShoppingList.services import condition_food_allergens, dietary_preferences
from test_food_profiles import add_profile, add_rule, client, draft, save
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in

API = "/api/master-data/health-conditions"
PAGE = "/admin/master-data/health-conditions"


def test_individual_allergies_are_distinct_picker_and_food_targets(client):
    foods = {
        "Tree Nut", "Peanut", "Fish", "Shellfish", "Egg", "Soy", "Wheat", "Milk", "Sesame",
        "Almond", "Brazil Nut", "Cashew", "Hazelnut", "Macadamia Nut", "Pecan", "Pine Nut",
        "Pistachio", "Walnut", "Cod", "Salmon", "Tuna", "Crab", "Lobster", "Shrimp",
        "Clam", "Mussel", "Oyster", "Scallop", "Squid", "Mustard", "Celery", "Lupin", "Kiwi",
    }
    records = client.get(API).json["records"]
    allergies = {row["name"]: row for row in records if row["kind"] == "Food allergy"}
    for food in foods:
        row = allergies[food + " Allergy"]
        assert row["category"] == "Food allergens" and row["references"]
        assert condition_food_allergens.trigger(row) == food
        assert condition_food_allergens.matches(row, food)
    for food, unrelated in [("Almond", "Tree Nut"), ("Cashew", "Pistachio"),
                            ("Shrimp", "Shellfish"), ("Tuna", "Salmon"), ("Lupin", "Peanut")]:
        assert not condition_food_allergens.matches(allergies[food + " Allergy"], unrelated)


def test_library_search_and_permissions(client, monkeypatch, tmp_path):
    assert tmp_path in library._path().parents
    rows = library.records()
    assert len(rows) >= 28
    for row in rows.values():
        library.validate(row, rows)
    response = client.get(API)
    assert response.status_code == 200 and response.cache_control.no_store
    assert len(response.json["records"]) == len(rows)
    assert client.get(PAGE).status_code == client.post(API, json={}).status_code == 403
    assert client.post(PAGE, data={"record": "hc001"}).status_code == 403
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    assert client.get(PAGE).status_code == 200
    assert client.post(PAGE, data={"record": "hc001"}).status_code == 200
    revision = library.revision(rows)

    def submit(**changes):
        record = dict(rows["hc001"], **changes)
        return client.post(API, json=dict(record=record, revision=revision))

    for bad in ({"name": "IBS"}, {"aliases": ["g.e.r.d."]}, {"aliases": ["Hashimotos"], "id": ""},
                {"references": ["https://nih.gov.example.com/page"]}, {"references": ["javascript:alert()"]},
                {"references": ["https://example.com@nih.gov/"]}, {"kind": "Unknown"}, {"active": "false"},
                {"reviewed_at": "2999-01-01"}):
        assert submit(**bad).status_code == 400
    saved = submit(active=False)
    assert saved.status_code == 200 and saved.json["record"]["id"] == "hc001"
    assert submit(active=True).status_code == 409
    revision = saved.json["revision"]
    result = submit(id="", name="Example condition", aliases=["Testing only"], description="Example",
                    nickname="private", links=["private"])
    assert result.status_code == 200 and "private" not in str(result.json)
    revision = result.json["revision"]
    sign_in(client, "user-b")
    assert "hc001" not in str(client.get(API).json)
    assert "Testing only" in str(client.get(API).json)
    assert client.get(PAGE).status_code == 403
    sign_in(client, "user-a")
    assert submit(active=True).status_code == 200


def test_library_reference_details_and_category_reuse(client, monkeypatch, tmp_path):
    assert tmp_path in library._path().parents
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    rows = library.records()
    revision = library.revision(rows)
    url = rows["hc001"]["references"][0]
    info = dict(title="Example page", publisher="NIDDK", reviewed_at="2020-01-02", notes="Admin annotation")
    entry = dict(rows["hc001"], id="", name="Test condition", aliases=["Library alias"],
                 abbreviations=["EXM"], category="thY-roid", reference_details={url: info})

    def submit(**change):
        return client.post(API, json={"revision": revision, "record": dict(entry, **change)})

    for field, value in [
        ("name", "HASHIMOTO’S"), ("category", " "), ("description", ""),
        ("aliases", ["example", "Ex.Ample"]), ("abbreviations", ["library ALIAS"]),
        ("references", [url, url]), ("references", []), ("references", ["https://bad..nih.gov/example"]),
        ("reference_details", {url: {"reviewed_at": "2023-02-29"}}),
        ("reference_details", {url: {"notes": "x" * 401}}),
    ]:
        response = submit(**{field: value})
        assert response.status_code == 400
        assert response.json["field"] == ("references" if field == "reference_details" else field)
    assert library.revision(library.records()) == revision
    saved = submit()
    assert saved.status_code == 200
    record = saved.json["record"]
    assert record["category"] == "Thyroid" and record["reference_details"][url] == info
    assert client.get(PAGE).cache_control.no_store
    revision = saved.json["revision"]
    # Older clients supply a list of URLs without the new per-URL fields.
    entry.pop("reference_details")
    saved = submit(id=record["id"], name="Renamed test condition")
    assert saved.json["record"]["created_at"] == record["created_at"]
    assert saved.json["record"]["reference_details"][url] == info
    script = ("from PushShoppingList.services import condition_library as c; "
              f"print(c.records()[{record['id']!r}]['name'])")
    run = subprocess.run([sys.executable, "-c", script], text=True, capture_output=True, check=True,
                         env=dict(os.environ, SHOPPING_APP_USER_DATA_DIR=str(library.storage_service.USER_DATA_DIR)))
    assert "Renamed test condition" in run.stdout
    sign_in(client, "user-b")
    public = next(row for row in client.get(API).json["records"] if row["id"] == record["id"])
    assert public["references"] == entry["references"] and public["abbreviations"] == ["EXM"]
    assert "reference_details" not in public and "Admin annotation" not in str(public)


def test_private_links_and_duplicate_aliases(client, tmp_path):
    assert tmp_path in library._path().parents
    rows = library.records()
    for term in ("Hashimoto's", "Hashimotos", "Hashimoto’s Thyroiditis"):
        assert library.key(term) in library.names(rows["hc001"])
    doc = draft(client)
    c = dict(id=uuid4().hex, name="Personal notes", kind="Medical condition", archived=False,
             description="A custom description", links=[], master_id="hc001")
    doc["dietary"]["conditions"] = [c]
    assert save(client, doc).status_code == 400
    doc["approvals"] = {"conditions": [c["id"]]}
    assert save(client, doc).status_code == 200
    assert "Personal notes" not in str(client.get(API).json)
    assert "master_id" not in str(client.get("/api/food_rules").json)
    for master, name in [("hc001", "A different nickname"), ("", "hashimotos"), ("", "Hashimoto's Thyroiditis"),
                         ("missing", "Custom"), ("hc014", "GERD")]:
        doc = draft(client)
        duplicate = dict(c, id=uuid4().hex, name=name, master_id=master)
        doc["dietary"]["conditions"].append(duplicate)
        doc["approvals"] = {"conditions": [duplicate["id"]]}
        assert save(client, doc).status_code == 400
    library.update(dict(rows["hc001"], active=False), library.revision(rows))
    doc = draft(client)
    assert doc["dietary"]["conditions"][0]["master_id"] == "hc001"
    assert save(client, doc).status_code == 200
    sign_in(client, "user-b")
    other = draft(client)
    assert not other["dietary"].get("conditions")
    other["dietary"]["conditions"] = [c]
    other["approvals"] = {"conditions": [c["id"]]}
    assert save(client, other).status_code == 400


def test_archive_and_restore_keep_existing_condition_and_rule_links(client, tmp_path):
    assert tmp_path in library._path().parents
    doc = draft(client)
    rid = add_rule(doc)
    add_profile(doc, rid, "Seaweed", "General ingredient restriction")
    assert save(client, doc).status_code == 200
    doc = draft(client)
    cid = uuid4().hex
    link = dict(rule_id=rid, reason="Personal reminder", reference="", source="manual", confirmed=True)
    doc["dietary"]["conditions"] = [dict(id=cid, name="Personal notes", kind="Medical condition",
                                         archived=False, description="Private", links=[link], master_id="hc001")]
    doc["approvals"] = {"conditions": [cid]}
    assert save(client, doc).status_code == 200
    before = draft(client)
    catalog = library.records()
    revision = library.revision(catalog)
    for active in (False, True):
        record, revision = library.update(dict(catalog["hc001"], active=active), revision)
        assert record["id"] == "hc001"
        assert any(row["id"] == "hc001" for row in client.get(API).json["records"]) == active
        assert save(client, draft(client)).status_code == 200
        after = draft(client)
        assert after["food_rules"] == before["food_rules"]
        for key in ("conditions", "profiles", "rows"):
            assert after["dietary"][key] == before["dietary"][key]


def test_library_names_are_not_sent_to_model(monkeypatch):
    monkeypatch.setattr(dietary_preferences, "request_food_rule_json",
                        lambda *_: pytest.fail("Shared a health condition"))
    for name in ("GERD", "U.C.", "Iron Deficiency Anemia", "Hashimotos"):
        preview, status = dietary_preferences.preview_dietary_rules({
            "requests": [{"text": name, "kind": "Other"}], "consent": True})
        assert status == 200 and preview["entries"][0]["medical"] and not preview["used_ai"]
        assert all(item["category"] == "review" for item in preview["suggestions"])


@pytest.mark.parametrize("admin", [False, True])
def test_condition_picker(rules_app, client, monkeypatch, tmp_path, admin):
    assert tmp_path in library._path().parents
    if admin:
        monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    script = Path(__file__).with_name("browser") / "condition_picker.cjs"
    # Avoid passing the browser suite through Windows' command line length limit.
    # The admin path also exercises the registry, details and six viewport sizes in both themes.
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "screens": os.getenv("RULES_QA"), "admin": admin}, timeout=360 if admin else 180)
    assert result["errors"] == []
    if not admin:
        stored = draft(client)["dietary"]["conditions"]
        assert len(stored) == 1 and stored[0]["master_id"] == "hc001"
        assert stored[0]["name"] == "Personal notes"


def test_category_registry_migrates_once_and_reassigns_active_and_archived(client, tmp_path, monkeypatch):
    path = library._path()
    assert tmp_path in path.parents
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = library.records()
    legacy = {rid: dict(rows[rid], category="Legacy label", active=(rid == "hc001"))
              for rid in ["hc001", "hc005"]}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    loaded, state = library.admin_catalog()
    assert library.records() == loaded and json.loads(path.read_text(encoding="utf-8")) == legacy
    assert library.admin_catalog()[1] == state
    url = API + "/categories"
    assert client.post(url, json={}).status_code == 403
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")

    def change(action, **kwargs):
        return client.post(url, json=dict(revision=state["revision"], category_revision=state["category_revision"],
                                          action=action, **kwargs))

    def identifier(label):
        return next(c["id"] for c in state["categories"] if c["name"] == label)

    cid = identifier("Legacy label")
    for bad in ["", "  ", "legacy-LABEL", "Légacy Label", "x" * 61, ["text"], "https://example.org"]:
        assert change("add", name=bad).status_code == 400
    added = change("add", name="Example   Group")
    assert added.status_code == 200
    assert change("add", name="Stale").status_code == 409
    assert client.post(API, json=dict(record=legacy["hc005"], revision=state["revision"],
                                      category_revision=state["category_revision"])).status_code == 409
    state = library.admin_catalog()[1]
    target = identifier("Example Group")
    assert identifier("Legacy label") == cid and target == added.json["id"]
    assert change("rename", id=cid, name="EXAMPLE-Group").status_code == 400
    result = change("rename", id=cid, name="Renamed category").json
    assert len(result["changed"]) == 2
    state = library.admin_catalog()[1]
    assert identifier("Renamed category") == cid
    for options in [{}, {"confirm": True}, {"confirm": True, "replacement": cid},
                    {"confirm": True, "replacement": "missing"}]:
        assert change("delete", id=cid, **options).status_code == 400
    assert library.admin_catalog()[1] == state
    assert change("delete", id=cid, confirm=True, replacement=target).status_code == 200
    updated, state = library.admin_catalog()
    for rid, row in legacy.items():
        assert updated[rid] == dict(row, category="Example Group", updated_at=updated[rid]["updated_at"])
    assert updated["hc002"] == loaded["hc002"]
    assert "Legacy label" not in str(state) and "Renamed category" not in str(state)
    unused = change("add", name="Unused").json["id"]
    state = library.admin_catalog()[1]
    assert change("delete", id=unused, confirm=True).status_code == 200
    assert unused not in str(library.admin_catalog()[1])
    assert state["category_revision"] not in client.get(API).get_data(as_text=True)


def test_condition_types_are_independent_and_reassign_saved_rows(client, tmp_path, monkeypatch):
    assert tmp_path in library._path().parents
    rows, state = library.admin_catalog()
    assert [item["name"] for item in state["kinds"]] == list(library.KINDS)
    categories = state["categories"]
    url = API + "/types"
    assert client.post(url, json={}).status_code == 403
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")

    def change(action, **args):
        return client.post(url, json=dict(state, action=action, **args))

    for name in [" ", "food-ALLERGY", "x" * 61, "https://example.org"]:
        assert change("add", name=name).status_code == 400
    added = change("add", name="Digestive")
    assert added.status_code == 200 and added.cache_control.no_store
    assert change("add", name="Stale").status_code == 409
    assert client.post(API, json=dict(state, record=rows["hc005"])).status_code == 409
    cid = added.json["id"]
    rows, state = library.admin_catalog()
    assert state["categories"] == categories and {"name": "Digestive", "id": cid} in state["kinds"]
    for rid in ("hc005", "hc001"):
        response = client.post(API, json=dict(state, record=dict(rows[rid], kind="Digestive", active=rid == "hc005")))
        assert response.status_code == 200
        rows, state = library.admin_catalog()
    assert change("rename", id=cid, name="Other").status_code == 400
    renamed = change("rename", id=cid, name="Example type")
    assert {r["id"] for r in renamed.json["changed"]} == {"hc001", "hc005"}
    rows, state = library.admin_catalog()
    assert {"name": "Example type", "id": cid} in state["kinds"]
    for args in [{}, {"confirm": True}, {"confirm": True, "replacement": cid},
                 {"confirm": True, "replacement": "missing"}]:
        assert change("delete", id=cid, **args).status_code == 400
    target = state["kinds"][0]["id"]
    assert change("delete", id=cid, confirm=True, replacement=target).status_code == 200
    updated, state = library.admin_catalog()
    for rid in ("hc001", "hc005"):
        assert updated[rid] == dict(rows[rid], kind="Medical condition", updated_at=updated[rid]["updated_at"])
    assert state["categories"] == categories and cid not in str(state)
    assert client.post(API, json=dict(state, record=rows["hc005"])).status_code == 400
    for item in state["kinds"][1:]:
        assert change("delete", id=item["id"], confirm=True, replacement=target).status_code == 200
        _, state = library.admin_catalog()
    assert change("delete", id=target, confirm=True).status_code == 400


def test_custom_type_preserves_private_selections_and_guide_roles(client, monkeypatch):
    rows, state = library.admin_catalog()
    allergy = next(item for item in state["kinds"] if item["name"] == "Food allergy")
    library.change_kind(dict(state, action="rename", id=allergy["id"], name="Allergy group"))
    rows, state = library.admin_catalog()
    added = library.change_kind(dict(state, action="add", name="Custom type"))
    library.update(dict(rows["hc005"], kind="Custom type", name="Example personal topic"), added["revision"])
    public = client.get(API).json["records"]
    assert any(row["kind"] == "Allergy group" and row["guide_kind"] == "Food allergy" for row in public)
    assert next(row for row in public if row["id"] == "hc005")["guide_kind"] == "Medical condition"
    page = client.get("/sections/rules").get_data(as_text=True)
    editor = json.loads(page.split('id="rulesEditorData">')[1].split("</script>")[0])
    assert editor["condition_kind_defaults"]["Food allergy"] == "Allergy group"
    assert "Custom type" in editor["condition_kinds"]
    monkeypatch.setattr(dietary_preferences, "request_food_rule_json",
                        lambda *_: pytest.fail("Shared a health condition"))
    preview, status = dietary_preferences.preview_dietary_rules({
        "requests": [{"text": "Example personal topic", "kind": "Other"}], "consent": True})
    assert status == 200 and preview["entries"][0]["medical"] and not preview["used_ai"]
    doc = draft(client)
    private = dict(id=uuid4().hex, name="Private note", kind="Custom type", archived=False,
                   description="", links=[], master_id="hc005")
    doc["dietary"]["conditions"] = [private]
    doc["approvals"] = {"conditions": [private["id"]]}
    assert save(client, doc).status_code == 200
    _, state = library.admin_catalog()
    library.change_kind(dict(state, action="rename", id=added["id"], name="Renamed type"))
    doc = draft(client)
    assert doc["dietary"]["conditions"][0]["kind"] == "Custom type"
    assert save(client, doc).status_code == 200
    assert "Private note" not in str(client.get(API).json)


def test_new_seed_using_a_renamed_category_preserves_both_ids(client, monkeypatch, tmp_path):
    rows, state = library.admin_catalog()
    source = rows["hc001"]
    cid = next(c["id"] for c in state["categories"] if c["name"] == source["category"])
    library.change_category(dict(state, action="rename", id=cid, name="Renamed category"))
    seed = tmp_path / "updated_seed.json"
    seed.write_text(json.dumps([*rows.values(), dict(source, id="future")]), encoding="utf-8")
    monkeypatch.setattr(library, "SEED", seed)
    records, catalog = library.admin_catalog()
    categories = {c["name"]: c["id"] for c in catalog["categories"]}
    assert categories["Renamed category"] == cid
    assert categories[source["category"]] != cid
    assert records["hc001"]["category"] == "Renamed category"
    assert records["future"]["category"] == source["category"]
    assert catalog == library.admin_catalog()[1]


def test_category_update_atomic_failure(client, monkeypatch):
    rows, state = library.admin_catalog()
    cid = next(c["id"] for c in state["categories"] if c["name"] == rows["hc001"]["category"])

    def interrupted(*args):
        raise OSError("write interrupted")

    monkeypatch.setattr(library, "atomic_write_json", interrupted)
    with pytest.raises(OSError):
        library.change_category(dict(state, action="rename", id=cid, name="Uncommitted"))
    assert library.admin_catalog() == (rows, state)


def test_category_dropdowns(rules_app, client, monkeypatch, tmp_path):
    assert tmp_path in library._path().parents
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    script = Path(__file__).with_name("browser") / "condition_categories.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
