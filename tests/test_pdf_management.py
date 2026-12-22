from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from flask import session
import pytest

from PushShoppingList.services import pdf_duplicate_service as dup
from PushShoppingList.services import pdf_management_service as manage
from PushShoppingList.services import pdf_trash_service as trash
from PushShoppingList.services import storage_service as storage
from test_ingredient_image_lightbox import run_browser
from test_pdf_health import (BAD, GOOD, URL, USER, damaged, edit, events, health, isolate,
                             library, LIBRARY, mock_cloud, post,
                             r2, row_for, rules_app, shares, signed_in)
from test_recipe_pdf_durability import one_page_text_pdf

API = "/pdfs/management"


@pytest.fixture(autouse=True)
def isolate_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PACKAGE_DIR", tmp_path)
    monkeypatch.setattr(manage.admin, "LEGACY_EXTRACTOR_DIR", tmp_path / "legacy-extractor")
    monkeypatch.setattr(storage, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(r2, "delete_pdf_object", lambda *a, **kw: pytest.fail("Unexpected delete"))


@pytest.fixture
def twins(damaged):
    damaged.write_bytes(GOOD)
    folder = damaged.parent
    for name in ("garden_salad", "garden_salad_copy"):
        (folder / (name + ".pdf")).write_bytes(one_page_text_pdf("Garden Salad with basil"))
    (folder / "Papas_a_la_Huancaina.pdf").write_bytes(one_page_text_pdf("Papas and onions"))
    (folder / "Papas_a_la_Huancaína.pdf").write_bytes(one_page_text_pdf("Papas and cheese"))
    return folder


def request(client, action, ids=None, **fields):
    token = client.get(LIBRARY).json["csrf"]
    return client.post(API, headers={"X-CSRF-Token": token}, json={"action": action, "ids": ids, **fields})


def plans(client, op, *ids):
    response = request(client, "preview", ids, operation=op)
    assert response.status_code == 200, response.data
    return response.json


def confirm(client, op, prepared):
    approved = {p["id"]: p["approval"] for p in prepared["plans"]}
    response = request(client, "apply", list(approved), operation=op, approvals=approved, confirm=True)
    assert response.status_code == 200, response.data
    return response.json["results"]


def change(client, op, key):
    result = plans(client, op, key)
    assert len(result["plans"]) == 1, result
    outcome = confirm(client, op, result)
    assert outcome[0]["status"] == "completed", outcome


def test_scan_exact_possible_and_dismissal(twins, library):
    events(post(library, "duplicates"))
    data = library.get(LIBRARY).json["duplicates"]
    assert data["counts"] == {"exact": 1, "possible": 1}, data
    group = next(g for g in data["groups"] if g["type"] == "exact")
    assert group["keep"] and group["keep"] not in group["eligible"]
    assert data["savings"] == (twins / "garden_salad.pdf").stat().st_size
    result = plans(library, "trash", *group["ids"])
    assert len(result["plans"]) == 1 and result["results"][0]["id"] == group["keep"]
    assert request(library, "review", group=group["id"], choice="dismiss").status_code == 200
    events(post(library, "duplicates"))
    assert library.get(LIBRARY).json["duplicates"]["counts"]["exact"] == 0
    (twins / "garden_salad.pdf").write_bytes(one_page_text_pdf("A new PDF"))
    data = library.get(LIBRARY).json["duplicates"]
    assert not any(g["id"] == group["id"] for g in data["groups"])
    assert data["unchecked"]


def test_related_original_and_error_pages(twins, library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        Path(edit.recipe_pdf_path(URL, health.SOURCE)).write_bytes(GOOD)
    (twins / "broccoli.pdf").write_bytes(BAD)
    (twins / "broccoli_copy.pdf").write_bytes(BAD)
    before = library.get(LIBRARY).json
    pair = [row for row in before["pdfs"] if row["recipe"] == URL]
    assert not before["duplicates"]["last"]
    assert {row["kind"] for row in pair} == {health.GENERATED, health.SOURCE}
    assert pair[0]["recipe_group"] and pair[0]["recipe_group"] == pair[1]["recipe_group"]
    assert all(not row["recipe_group"] for row in before["pdfs"] if not row["recipe"])
    assert request(library, "rename", [pair[0]["id"]], title="Orzo notes").status_code == 200
    renamed = row_for(library, "Orzo notes")
    assert renamed["recipe_group"] == pair[1]["recipe_group"]
    assert renamed["recipe_title"] == pair[1]["recipe_title"]
    events(post(library, "duplicates"))
    data = library.get(LIBRARY).json["duplicates"]
    assert data["counts"] == {"exact": 1, "possible": 1}
    # The fixture deliberately uses identical bytes for both kinds.
    assert not {r["id"] for r in pair}.intersection(k for g in data["groups"] for k in g["ids"])
    assert dup.normalized("PAPAS_a_la_huancaína") == dup.normalized("Papas a la Huancaina")


def save_pair(url, title, recipe_id, ingredient, **metadata):
    original = Path(edit.recipe_pdf_path(url, health.SOURCE))
    generated = Path(edit.generated_recipe_pdf_path(url))
    edit.save_recipe_output(url, {
        **metadata,
        "source_url": url, "recipe_title": title, "recipe_id": recipe_id,
        "source_pdf_path": str(original), "generated_pdf_path": str(generated),
        "ingredients": [ingredient], "instructions": ["Stir together"],
    })
    original.write_bytes(one_page_text_pdf(f"{title} from {url}"))
    generated.write_bytes(one_page_text_pdf(f"{title}. Ingredients: {ingredient}. Stir together."))


def test_reused_menu_position_does_not_group_distinct_dishes(library, rules_app):
    dishes = ["Papas a la Huancaina", "AI-Inferred Churrasco a lo Pobre", "AI-Inferred Jalea Real"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for title in dishes:
            url = "https://restaurant.example/Menu.html?menu_item=menu-item-1-" + title.replace(" ", "_")
            save_pair(url, title, "", "red onions", restaurant_name="Pisco Mar", menu_item_id="section-001-item-001")
    events(post(library, "duplicates"))
    data = library.get(LIBRARY).json
    rows = [row for row in data["pdfs"] if row["title"] in dishes]
    assert len(rows) == 6 and len({row["recipe_group"] for row in rows}) == 3
    assert not data["duplicates"]["groups"]

    # Reproduce an existing scan where all three recipes had the same menu key.
    state = trash.load(USER)
    for row in rows:
        profile = state["profiles"][row["id"]]
        assert not profile["invalid"]
        profile["menu"] = health.digest("pisco mar", "section-001-item-001")
    trash.record(USER, state, "test", rows[0]["id"])
    cached = library.get(LIBRARY).json["duplicates"]
    assert {row["id"] for row in rows}.issubset(cached["checked"])
    assert not cached["groups"]


@pytest.mark.parametrize("second_id,ingredient,expected", [
    ("second", "yellow onions", []),
    ("second", "red onions", ["exact"]),
    ("first", "yellow onions", ["possible", "possible"]),
])
def test_same_title_needs_same_recipe_or_identical_bytes(library, rules_app, second_id, ingredient, expected):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        save_pair("https://one.example/lomo", "Lomo Saltado", "first", "red onions")
        save_pair("https://two.example/lomo", "Lomo Saltado", second_id, ingredient)
    rows = {row["id"]: row for row in library.get(LIBRARY).json["pdfs"] if row["title"] == "Lomo Saltado"}
    assert len(rows) == 4 and len({r["recipe_group"] for r in rows.values()}) == len({"first", second_id})
    events(post(library, "duplicates"))
    groups = library.get(LIBRARY).json["duplicates"]["groups"]
    assert [group["type"] for group in groups] == expected
    for group in groups:
        assert len({rows[key]["kind"] for key in group["ids"]}) == 1
        if group["type"] == "possible":
            assert not group["eligible"] and not group["keep"]
            assert "Same saved recipe" in group["why"]


def test_rename_trash_recover_and_permanent_delete(damaged, library, rules_app):
    row = row_for(library)
    key = row["id"]
    for name in [" ", "x"*151, "bad\nname"]:
        assert request(library, "rename", [key], title=name).status_code == 409
    assert request(library, "rename", [key], title="My Favorite Orzo").status_code == 200
    assert row_for(library, "My Favorite Orzo")["filename"] == damaged.name
    change(library, "trash", key)
    data = library.get(LIBRARY).json
    assert key not in [p["id"] for p in data["pdfs"]]
    assert data["trash"][0]["days"] == 30 and damaged.exists()
    assert post(library, "scan", ids=[key]).status_code == 404
    damaged.unlink()
    change(library, "restore", key)
    assert row_for(library, "My Favorite Orzo")["id"] == key
    assert damaged.read_bytes() == BAD
    change(library, "trash", key)
    change(library, "delete", key)
    assert not damaged.exists() and not library.get(LIBRARY).json["trash"]
    assert key not in [r["id"] for r in library.get(LIBRARY).json["pdfs"]]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output_metadata(URL)
        assert recipe["recipe_title"] == "Lemon Parmesan Orzo" and recipe["ingredients"] == ["fresh lemons"]


def test_reject_changed_confirmation_conflicts_and_unauthorized(damaged, library, rules_app, monkeypatch):
    key = row_for(library)["id"]
    assert library.post(API, json={"action": "preview"}).status_code == 403
    assert signed_in(rules_app, "user-b").post(API, json={"action": "preview"}).status_code == 403
    assert request(library, "rename", ["../orzo.pdf"], title="title").status_code == 404
    assert request(library, "apply", [key], operation="trash").status_code == 409
    assert request(library, "preview", [key,key], operation="trash").status_code == 409
    from PushShoppingList.services import user_account_service as accounts
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-b@example.com"})
    assert request(signed_in(rules_app, "user-b"), "preview", [key], operation="trash").status_code == 404
    preview = plans(library, "trash", key)
    damaged.write_bytes(GOOD)
    assert confirm(library, "trash", preview)[0]["status"] == "failed"
    change(library, "trash", key)
    damaged.write_bytes(BAD)
    assert not plans(library, "restore", key)["plans"]
    assert not plans(library, "delete", key)["plans"]
    assert damaged.read_bytes() == BAD


def test_storage_and_share_protections(damaged, library, rules_app, monkeypatch):
    damaged.write_bytes(GOOD)
    cloud = mock_cloud(rules_app, damaged, monkeypatch, GOOD)
    key = row_for(library)["id"]
    form = {"storage":"workspace","pdf_filename":damaged.name}
    token = library.post("/pdfs/share", json=form).json["token"]
    assert not plans(library, "remove_local", key)["plans"]
    change(library, "trash", key)
    assert rules_app.test_client().get("/share/pdf/" + token).data == GOOD
    change(library, "restore", key)
    assert library.post("/pdfs/share/revoke", json={"token":token}).status_code == 200
    change(library, "remove_local", key)
    assert not damaged.exists() and cloud["data"] == GOOD
    assert row_for(library)["storage"] == "cloud"


def test_conditional_cloud_removal_and_reference_checks(damaged, library, rules_app, monkeypatch):
    damaged.write_bytes(GOOD)
    cloud = mock_cloud(rules_app, damaged, monkeypatch, GOOD)
    row = row_for(library)
    key = row["id"]
    prepared = plans(library,"remove_cloud",key)
    assert prepared["plans"], prepared
    cloud["etag"] = "changed"
    assert confirm(library, "remove_cloud", prepared)[0]["status"] == "failed"
    other = shares.workspace_pdf_dir("user-b").parent / "menus" / "menu.json"
    other.parent.mkdir(exist_ok=True, parents=True)
    other.write_text(json.dumps({"pdf":row["public_url"]}))
    assert not plans(library, "remove_cloud", key)["plans"]
    other.write_text("{}")
    def conditional(object_key, *, expected_etag):
        assert expected_etag == cloud["etag"] and object_key.endswith(damaged.name)
        cloud["data"] = None
        return {"ok": True}
    monkeypatch.setattr(r2, "delete_pdf_object", conditional)
    change(library, "remove_cloud", key)
    assert not row_for(library)["public_url"]
    assert damaged.read_bytes() == GOOD and cloud["data"] is None


def test_download_and_retention(twins, library, rules_app):
    ids = [p["id"] for p in library.get(LIBRARY).json["pdfs"] if p["filename"].startswith("garden")]
    response = request(library, "download", ids)
    with ZipFile(BytesIO(response.data)) as archive:
        assert len(archive.namelist()) == 2 and all("/" not in f for f in archive.namelist())
    change(library, "trash", ids[0])
    state = trash.load(USER)
    state["trash"][ids[0]]["expires"] = "2001-01-01T00:00:00Z"
    trash.record(USER, state, "test", ids[0])
    runner = rules_app.test_cli_runner()
    args = ["pdf_bp","cleanup-trash","--user-id","user-a"]
    result = runner.invoke(args=args)
    assert result.exit_code == 0 and "eligible" in result.output, (result.output,result.exception)
    assert library.get(LIBRARY).json["trash"]
    assert runner.invoke(args=args+["--apply"]).exit_code == 0
    assert not library.get(LIBRARY).json["trash"]
    assert runner.invoke(args=args+["--apply"]).exit_code == 0


def test_missing_cloud_restore_is_conditional(damaged, library, rules_app, monkeypatch):
    damaged.write_bytes(GOOD)
    cloud = mock_cloud(rules_app, damaged, monkeypatch, GOOD)
    key = row_for(library)["id"]
    change(library, "trash", key)
    cloud["data"] = None
    damaged.unlink()
    prepared = plans(library, "restore", key)
    assert prepared["plans"] and prepared["plans"][0]["restore_cloud"], prepared
    cloud.update(data=BAD, etag="new")
    assert confirm(library, "restore", prepared)[0]["status"] == "failed"
    assert cloud["data"] == BAD
    cloud["data"] = None

    def upload(path, *, object_key, overwrite, expected_etag, validated, validation):
        assert not overwrite and not expected_etag and validated and validation["ok"]
        assert cloud["data"] is None
        cloud.update(data=path.read_bytes(), etag="restored")
        return {**r2.head_pdf_object(object_key), "verified": True}

    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok": False})
    assert confirm(library, "restore", prepared)[0]["status"] == "failed"
    assert damaged.read_bytes() == GOOD and library.get(LIBRARY).json["trash"]
    monkeypatch.setattr(r2, "upload_pdf", upload)
    change(library, "restore", key)
    assert cloud["data"] == GOOD and row_for(library)["public_url"]


def test_partial_batch_and_link_revocation(twins, library, rules_app):
    row = row_for(library)
    other = row_for(library, "Garden Salad")
    token = library.post("/pdfs/share", json={"storage": "workspace", "pdf_filename": row["filename"]}).json["token"]
    preview = plans(library, "trash", row["id"], other["id"])
    (twins / other["filename"]).write_bytes(BAD)
    assert [r["status"] for r in confirm(library, "trash", preview)] == ["completed", "failed"]
    assert rules_app.test_client().get("/share/pdf/" + token).status_code == 200
    change(library, "delete", row["id"])
    assert rules_app.test_client().get("/share/pdf/" + token).status_code != 200
    assert (twins / other["filename"]).read_bytes() == BAD


def test_duplicate_scan_cancel_and_cached_recheck(twins, library, rules_app, monkeypatch):
    stream = post(library, "duplicates")
    try:
        job = json.loads(next(iter(stream.response)))["job"]
        client = signed_in(rules_app, "user-a")
        assert post(client, "duplicates").status_code == 409
        assert post(client, "cancel", job=job).status_code == 200
        assert json.loads(list(stream.response)[-1])["cancelled"]
    finally:
        stream.close()
    assert not library.get(LIBRARY).json["duplicates"]["last"]
    events(post(library, "duplicates"))
    monkeypatch.setattr(health, "inspect_file", lambda *a: pytest.fail("Unchanged PDFs re-read"))
    events(post(library, "duplicates"))
    assert library.get(LIBRARY).json["duplicates"]["counts"]["exact"] == 1


def test_keep_choice_protects_one_pdf_without_removing_any(twins, library):
    events(post(library, "duplicates"))
    groups = library.get(LIBRARY).json["duplicates"]["groups"]
    group = next(g for g in groups if g["type"] == "exact")
    assert group["keep"] == row_for(library, "Garden Salad")["id"]
    assert not next(g for g in groups if g["type"] == "possible")["keep"]
    other = group["eligible"][0]
    assert request(library, "review", group=group["id"], choice="protect", id="unknown").status_code == 409
    assert request(library, "review", group=group["id"], choice="protect", id=other).status_code == 200
    events(post(library, "duplicates"))
    data = library.get(LIBRARY).json
    current = next(g for g in data["duplicates"]["groups"] if g["id"] == group["id"])
    assert current["protected"] and current["keep"] == other and current["eligible"] == [group["keep"]]
    assert not data["trash"] and not plans(library, "trash", other)["plans"]
    assert request(library, "review", group=group["id"], choice="unprotect").status_code == 200
    assert plans(library, "trash", other)["plans"]


def test_workspace_and_legacy_references_prevent_delete(twins, library):
    row = row_for(library, "Garden Salad")
    key = row["id"]
    change(library, "trash", key)
    other = twins.parent / "menus" / "record.json"
    other.parent.mkdir(exist_ok=True, parents=True)
    other.write_text(json.dumps({"file": "/pdfs/view/" + row["filename"] + "?storage=workspace"}))
    assert not plans(library, "delete", key)["plans"]
    other.write_text("{}")
    legacy = manage.admin.LEGACY_EXTRACTOR_DIR / "data" / "output" / "record.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({"local": str(twins / row["filename"])}))
    assert not plans(library, "delete", key)["plans"]
    assert (twins / row["filename"]).exists()


def test_management_browser(twins, library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        save_pair("https://kitchen.example.com/corn", "Corn Spoon Bread", "bread", "fresh corn")
        save_pair("https://one.example/menu?item=stew", "Garden Stew", "stew", "green peas")
        save_pair("https://two.example/menu?item=stew", "Garden Stew", "stew", "sweet peas")
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pdf_management.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name":cookie.key, "value":cookie.value,
    })
    assert result["errors"] == []
