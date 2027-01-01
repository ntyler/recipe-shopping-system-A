"""The library and cookbook cards resolve the same private first page."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path

from flask import session
from PIL import Image
import pytest

from PushShoppingList.services import menu_pdf_service as pdf, menu_store_service as menus
from PushShoppingList.services import menu_thumbnail_service as thumbs
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, rules_app


STUDIO = "/cookbooks/supper/menu-builder/studio/"
HEADERS = {"X-Requested-With": "fetch"}
LINKED = "/api/cookbooks/supper/linked-menus?viewer_user_id=user-a"


def save_design(client, theme="midnight", **prior):
    draft = client.post(STUDIO + "original", json={}, headers=HEADERS).json["draft"]
    draft.update(theme=theme, title="Dinner", restaurant="Garden Café", paper="", ink="", accent="")
    starter, main = draft["dishes"]
    extras = [dict(starter, name=name, recipe="", price=price, origin="manual")
              for name, price in (("Garden salad", "$8"), ("Roasted squash", "$9"), ("Leek soup", "$7"))]
    draft["dishes"] = [starter, *extras, main] + [
        dict(main, name=name, recipe="", price=price, origin="manual") for name, price in (
            ("Seared salmon", "$23"), ("Wild mushroom risotto", "$19"), ("Spring vegetable tart", "$16"),
            ("Braised short ribs", "$26"), ("Fresh linguine", "$18"), ("Herb crusted trout", "$24"),
            ("Crispy polenta", "$14"), ("Charred eggplant", "$15"), ("Lemon chicken", "$20"),
            ("Ravioli", "$18"), ("Ricotta gnocchi", "$19"), ("Sea bass", "$28"),
        )]
    response = client.post(STUDIO + "save", json=dict(prior, draft=draft), headers=HEADERS)
    assert response.status_code == 200, response.json
    return response.json


def card(client, mid, source=LINKED):
    return next(row for row in client.get(source).json["menus"] if row["id"] == "menu:" + mid)


def preview_image(result):
    return Image.open(BytesIO(base64.b64decode(result["image"].split(",")[1])))


def test_studio_first_page_and_cache(menu_client, rules_app, monkeypatch):
    client = menu_client
    saved = save_design(client)
    mid = saved["id"]
    row = card(client, mid)
    assert row == card(client, mid, "/api/menu-library")
    initial = client.get(row["preview"])
    assert initial.cache_control.private and initial.cache_control.no_store
    result = initial.json["preview"]
    assert result and result["source"] == "studio" and result["pages"] > 1
    rendered = preview_image(result)
    assert rendered.height == 1500 and rendered.width < rendered.height
    if os.getenv("RECIPE_SCREENSHOTS"):
        rendered.save(Path(os.environ["RECIPE_SCREENSHOTS"]) / "menu-render.png")
    monkeypatch.setattr(thumbs, "_studio_page", lambda detail: pytest.fail("cache miss"))
    assert client.get(row["preview"]).json["preview"] == result
    second = row["preview"] + "&page=2"
    page = client.get(second)
    assert page.status_code == 200 and page.cache_control.private and page.cache_control.no_store
    assert page.json["page"] == 2 and page.json["pages"] == result["pages"]
    assert page.json["images"][0] != result["image"]
    monkeypatch.setattr(thumbs, "_studio_proof", lambda detail: pytest.fail("proof cache miss"))
    strip = client.get(row["preview"] + "&page=1&strip=1").json
    assert len(strip["images"]) == result["pages"] and strip["images"][0] != strip["images"][1]
    assert client.get(row["preview"] + "&page=9999").status_code == 404
    assert client.get(row["preview"] + "&page=0").status_code == 400
    assert client.get(row["preview"] + "&page=invalid").status_code == 400
    assert client.patch(row["rename"], json={"name": "  Winter  Edition "}).status_code == 200
    assert card(client, mid)["versionName"] == "Winter Edition"
    assert card(client, mid)["name"] == row["name"]
    assert client.get(row["preview"]).json["preview"] == result
    assert not card(client, mid)["pdfs"]
    save_design(client, "wine", **saved)
    updated = card(client, mid)
    assert client.get(second).status_code == 409
    assert updated["preview"] != row["preview"] and updated["versionName"] == "Winter Edition"
    monkeypatch.setattr(thumbs, "_studio_page", lambda detail: ("updated", 9))
    assert client.get(updated["preview"]).json["preview"]["pages"] == 9
    assert client.patch(row["rename"], json={"name": "x" * 81}).status_code == 400
    assert client.patch(row["rename"].replace("user-a", "user-b"), json={"name": "Test"}).status_code == 403
    other = rules_app.test_client()
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert other.get(row["preview"]).status_code == 404
    assert other.get(second).status_code == 404


def test_pdf_only_preview_uses_latest_readable_page(menu_client, rules_app, tmp_path, monkeypatch):
    client = menu_client
    monkeypatch.setattr(pdf, "MENU_PDF_DIR", tmp_path)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        for i, color in enumerate(["red", "blue", "green"]):
            path = tmp_path / f"menu{i}.pdf"
            if i != 2:
                Image.new("RGB", (360, 240), color).save(path, save_all=True, append_images=[Image.new("RGB", (360, 240))])
            store["pdf_logs"].append(dict(id=f"log{i}", menu_id="dinner", local_pdf_path=str(path),
                                          generated_at=f"2026-12-0{i+1}"))
        menus.save_menu_store(store)
    row = card(client, "dinner")
    data = client.get(row["preview"]).json["preview"]
    assert data["source"] == "pdf" and data["pages"] == 2
    image = preview_image(data)
    assert image.width > image.height and image.getpixel((50, 50))[2] > 245
    second = row["preview"] + "&page=2&document=" + data["document"]
    page = client.get(second)
    assert page.status_code == 200 and page.json["pages"] == 2
    assert preview_image({"image": page.json["images"][0]}).getpixel((50, 50))[2] < 5
    assert client.get(second + "unknown").status_code == 409
    assert not card(client, "brunch", "/api/menu-library")["preview"]


def test_temporary_render_failure_uses_cloud_pdf_then_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "CACHE", tmp_path)
    pdf_data = BytesIO()
    Image.new("RGB", (100, 120), "white").save(pdf_data, "PDF")
    detail = {"menu": {"id": "cloud", "studio": {"theme": "forest"}, "revision": "rev"},
              "pdf_logs": [{"cloudflare_pdf_path": "menu-pdfs/cloud.pdf"}]}

    def fetch(key, max_bytes):
        assert key == "menu-pdfs/cloud.pdf" and max_bytes == thumbs.MAX_PDF_BYTES + 1
        return {"ok": True, "bytes": pdf_data.getvalue()}

    def unavailable(detail):
        raise TimeoutError()

    monkeypatch.setattr(thumbs.r2, "read_pdf_object_bytes", fetch)
    monkeypatch.setattr(thumbs, "_studio_page", unavailable)
    assert thumbs.first_page(detail)["source"] == "pdf"
    monkeypatch.setattr(thumbs, "_studio_page", lambda detail: ("current", 4))
    assert thumbs.first_page(detail)["source"] == "studio"


def test_existing_revision_export_and_fourteen_page_strip(menu_client, rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr(pdf, "MENU_PDF_DIR", tmp_path)
    saved = save_design(menu_client)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        detail = menus.get_menu(saved["id"])
        path = tmp_path / pdf.menu_pdf_filename(detail)
        sheets = [Image.new("RGB", (96, 128), (i * 15, 0, 0)) for i in range(1, 15)]
        sheets[0].save(path, "PDF", save_all=True, append_images=sheets[1:])
        menus.record_menu_pdf_generated(saved["id"], "Dinner", path)
    url = card(menu_client, saved["id"])["preview"]
    assert menu_client.get(url).json["preview"]["pages"] == 14
    assert len(menu_client.get(url + "&page=1&strip=1").json["images"]) == 8
    remaining = menu_client.get(url + "&page=9&strip=1").json["images"]
    assert len(remaining) == 6
    last = menu_client.get(url + "&page=14").json
    assert last["pages"] == last["page"] == 14
    assert preview_image({"image": last["images"][0]}).getpixel((10, 10))[0] > 200
    assert card(menu_client, saved["id"])["pdfs"] == 1


@pytest.mark.parametrize("scenario", ["menu_thumbnails", "menu_viewer"])
def test_menu_previews_in_browser(menu_client, rules_app, scenario):
    records = [save_design(menu_client, theme) for theme in ("midnight", "parchment")]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"] = [m for m in store["menus"] if m["id"] in {r["id"] for r in records}]
        menus.save_menu_store(store)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / (scenario + ".cjs")
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []
