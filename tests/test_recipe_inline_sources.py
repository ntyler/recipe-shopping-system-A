"""Source Information uses the recipe save boundary, including document uploads."""
import base64
import io
from copy import deepcopy
from pathlib import Path

import pytest

from PushShoppingList.services import menu_store_service as menus
from PushShoppingList.services import recipe_edit_service as editor
from PushShoppingList.services import recipe_source_edits as sources
from PushShoppingList.routes import recipe_routes
from test_recipe_save_backend import (
    configure_recipe_save_storage, editable_payload, recipe_route_client, seed_recipe,
)

URL = "https://example.test/corn-spoon-bread/"


@pytest.fixture
def client(monkeypatch, tmp_path):
    options = editor.editable_menu_source_options
    configure_recipe_save_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(editor, "editable_menu_source_options", options)
    store = {
        "restaurants": [
            {"id": "bakery", "restaurant_name": "Bakery"},
            {"id": "cafe", "restaurant_name": "Garden Cafe"},
        ],
        "menus": [{"id": "lunch", "restaurant_id": "cafe", "source_url": "https://example.test/lunch"}],
        "items": [], "sections": [],
    }
    original = deepcopy(store)
    monkeypatch.setattr(menus, "load_menu_store", lambda: store)
    monkeypatch.setattr(menus, "save_menu_store", lambda *_: pytest.fail("Modified a shared restaurant"))
    seed_recipe(URL)
    yield recipe_route_client()
    assert store == original


def submit(client, edits, **legacy):
    return client.post("/api/recipe", json={
        "original_url": URL, "recipe": editable_payload(URL, source_edits=edits, **legacy),
    })


def reload_recipe(client):
    return client.get("/api/recipe", query_string={"url": URL}).get_json()["recipe"]


def pdf_bytes():
    from PyPDF2 import PdfWriter
    pdf = PdfWriter()
    pdf.add_blank_page(width=144, height=144)
    data = io.BytesIO()
    pdf.write(data)
    return data.getvalue()


def test_source_link_changes_preserve_identity_and_allow_explicit_clear(client):
    links = {"document_source_url": "https://example.test/renamed?x=1&y=2",
             "menu_item_url": "https://example.test/food", "source_menu_url": "https://example.test/menu"}
    assert submit(client, links).status_code == 200
    loaded = reload_recipe(client)
    assert loaded["source_url"] == URL
    assert loaded["recipe_id"] == "recipe-stable-id"
    assert {key: loaded[key] for key in links} == links
    assert submit(client, dict.fromkeys(links, "")).status_code == 200
    assert submit(client, {}, source_menu_url="https://stale.example/").status_code == 200
    loaded = reload_recipe(client)
    assert all(loaded[key] == "" for key in links)


def test_restaurant_link_change_and_removal_are_recipe_local(client):
    seed_recipe(URL, restaurant_name="Old Name", restaurant_id="bakery",
                source_metadata={"restaurant_id": "bakery", "menu_item_id": "old-item"})
    association = {"restaurant_id": "cafe", "menu_id": "lunch"}
    assert submit(client, {"association": association}, restaurant_name="Wrong").status_code == 200
    loaded = reload_recipe(client)
    assert loaded["restaurant_name"] == "Garden Cafe"
    assert loaded["menu_id"] == "lunch"
    assert loaded["source_menu_url"] == "https://example.test/lunch"
    assert not loaded["menu_item_id"]
    assert submit(client, {"source_menu_url": ""}).status_code == 200
    assert not reload_recipe(client)["source_menu_url"]
    assert submit(client, {"association": {"restaurant_id": ""}}).status_code == 200
    loaded = reload_recipe(client)
    for key in ("restaurant_name", "restaurant_id", "menu_id", "menu_item_id", "source_menu_url"):
        assert not loaded[key]


@pytest.mark.parametrize("edits", [
    {"menu_item_url": "javascript:alert(1)"}, {"source_menu_url": "https://x:bad/"},
    {"document_source_url": "file:///tmp/one.pdf"}, {"association": {"restaurant_id": "missing"}},
    {"association": {"restaurant_id": "bakery", "menu_id": "lunch"}},
    {"source": {"name": "../bad.pdf"}}, {"source": {"name": "ok.pdf", "replacement": "AAAA"}},
    {"generated": {"name": "Bad.pdf", "replacement": "AAAA"}}, {"source": {"path": "other.pdf"}},
])
def test_invalid_source_patch_is_rejected_before_writes(client, edits):
    before = editor.load_recipe_output(URL)
    response = submit(client, edits)
    assert response.status_code == 422
    assert response.get_json()["field_errors"]["source_edits"]
    assert editor.load_recipe_output(URL) == before


def test_pdf_rename_replace_and_detach_leave_original_artifacts_intact(client, monkeypatch):
    archive = editor.recipe_archive_pdf_path(URL)
    archive.write_bytes(b"shared original")
    cloud = "https://cdn.example.test/bread.pdf"
    seed_recipe(URL, source_pdf_path=str(archive), generated_cloudflare_pdf_url=cloud,
                source_cloudflare_pdf_url="https://cdn.example.test/original.pdf")
    assert submit(client, {"generated": {"name": "My Bread"}}).status_code == 200
    loaded = reload_recipe(client)
    assert loaded["generated_pdf_name"] == "My Bread.pdf"
    assert loaded["generated_cloudflare_pdf_url"] == cloud
    data = pdf_bytes()
    assert submit(client, {"source": {"name": "New.PDF", "replacement": base64.b64encode(data).decode()}}).status_code == 200
    loaded = reload_recipe(client)
    upload = Path(loaded["source_pdf_path"])
    assert upload.parent == archive.parent and upload != archive
    assert upload.read_bytes() == data
    assert not loaded["source_cloudflare_pdf_url"]
    assert loaded["source_pdf_name"] == "New.pdf"
    assert loaded["generated_cloudflare_pdf_url"] == cloud
    assert "source_edits" not in editor.load_recipe_output(URL)
    monkeypatch.setattr(editor, "existing_r2_recipe_pdf_result", lambda *a, **kw: pytest.fail("Used stale R2 key"))
    monkeypatch.setattr(editor.cloudflare_r2_storage, "has_any_r2_config", lambda: False)
    assert editor.ensure_recipe_pdf_cloudflare_link(URL)["pdf_path"] == str(upload)
    assert submit(client, {"source": {"remove": True}, "generated": {"remove": True}}).status_code == 200
    assert submit(client, {}, source_pdf_path=str(archive), generated_cloudflare_pdf_url=cloud).status_code == 200
    loaded = reload_recipe(client)
    for key in ("generated_cloudflare_pdf_url", "generated_pdf_name", "source_pdf_path", "source_pdf_name"):
        assert not loaded[key]
    for kind in sources.PDF_KINDS.values():
        assert not editor.ensure_recipe_pdf_cloudflare_link(URL, pdf_kind=kind)["ok"]
    assert upload.read_bytes() == data
    assert archive.read_bytes() == b"shared original"


def test_failed_save_rolls_back_only_the_new_pdf(tmp_path):
    archive = tmp_path / "original.pdf"
    archive.write_bytes(b"shared")
    with pytest.raises(RuntimeError, match="save failed"):
        with sources.save_documents({}, {"source": {"name": "New.pdf", "replacement": b"new"}}, archive) as path:
            assert path.read_bytes() == b"new"
            raise RuntimeError("save failed")
    assert list(tmp_path.iterdir()) == [archive]


def test_direct_regeneration_requires_explicit_overwrite(client, monkeypatch):
    def render(url, *, overwrite_r2=False):
        return {"ok": True, "url": url, "overwrite": overwrite_r2}

    monkeypatch.setattr(recipe_routes, "create_recipe_pdf_from_url", render)
    for flags, expected in [({}, False), ({"overwrite_r2": "false"}, False), ({"overwrite_r2": True}, True)]:
        result = client.post("/api/recipe_pdf", json={"url": URL, **flags}).get_json()
        assert result == {"ok": True, "url": URL, "overwrite": expected}
