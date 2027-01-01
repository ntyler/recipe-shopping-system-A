"""Store logo discovery stays local to each account. No test contacts a live store."""
import base64
from io import BytesIO
import json
from pathlib import Path
import socket
import time

from PIL import Image
import pytest

from PushShoppingList.services import store_logo_service as logos, user_account_service as accounts
from test_rules_editor import data_dir
from test_stores_workspace import rules_app, viewer, run_browser
from test_store_permissions import sign_in


def artwork():
    buf = BytesIO()
    Image.new("RGB", (360, 210), "#358650").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def admin(viewer, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    return viewer


@pytest.fixture
def website(monkeypatch):
    calls = []

    def read(url, deadline, *, page=False):
        calls.append(url)
        if url == "https://grocer.org/":
            return url, b'<header><img alt="Grocer logo" src="/brand.png"></header>'
        if url == "https://grocer.org/brand.png":
            return url, artwork()
        if url == "https://fresh.org/":
            return url, b'<link rel="apple-touch-icon" href="/icon.png">'
        if url == "https://fresh.org/icon.png":
            return url, artwork()
        raise TimeoutError

    monkeypatch.setattr(logos, "_read", read)
    return calls


def test_existing_stores_use_saved_links_without_writes(viewer, tmp_path, website):
    path = data_dir(tmp_path) / "store_settings.json"
    stores = {
        "aldi": {"label": "ALDI", "url": "https://aldi.us"},
        "grocer": {"label": "Old Grocer", "url": "http://grocer.org/search?q=private",
                   "urlStoreSelector": "https://other.org/locations"},
        "branch": {"label": "Branch", "url": "https://grocer.org/branch"},
        "fresh": {"label": "Fresh", "url": "javascript:void(0)", "urlStoreSelector": "https://fresh.org/map"},
        "home": {"label": "Home", "homepage_url": "https://fresh.org", "url": "https://other.org"},
        "custom": {"label": "Custom", "logo_site": "https://fresh.org", "url": "https://other.org"},
        "empty": {"label": "No website"},
    }
    path.write_text(json.dumps({"stores": stores, "enabled_stores": ["grocer"]}), encoding="utf8")
    before = path.read_bytes()
    sources = viewer.get("/api/stores/logos").json["logos"]
    assert sources == viewer.get("/api/stores/catalog").json["logos"]
    assert not website
    assert "aldi" not in sources and "empty" not in sources
    assert sources["grocer"] == sources["old grocer"] == sources["branch"]
    assert sources["fresh"] == sources["home"] == sources["custom"]
    for key in ("grocer", "branch", "fresh"):
        assert viewer.get("/api/stores/logos/" + sources[key]).mimetype == "image/png"
    assert website == ["https://grocer.org/", "https://grocer.org/brand.png",
                       "https://fresh.org/", "https://fresh.org/icon.png"]
    assert path.read_bytes() == before


def test_add_edit_and_delete_logo(admin, website):
    data = dict(ajax="1", view="directory", store_label="The Grocer", homepage_url="https://grocer.org/?token=private",
                store_url="https://shop.org/search?query=")
    result = admin.post("/add_store", data=data).get_json()
    ref = result["logos"]["the_grocer"]
    assert not website
    assert admin.get("/api/stores/logos").json["logos"]["the grocer"] == ref
    url = "/api/stores/logos/" + ref
    assert admin.get(url + "?viewer_user_id=user-b").status_code == 403
    image = admin.get(url)
    assert image.mimetype == "image/png" and image.cache_control.private
    assert Image.open(BytesIO(image.data)).size == (256, 149)
    assert admin.get(url).data == image.data
    assert website == ["https://grocer.org/", "https://grocer.org/brand.png"]
    sign_in(admin, "user-b")
    assert admin.get(url).status_code == 404
    sign_in(admin, "user-a")
    result = admin.post("/update_store/the_grocer", data=dict(
        ajax="1", store_url="https://fresh.org/find?q=milk", homepage_url="")).json
    assert admin.get(url).status_code == 404
    updated = "/api/stores/logos/" + result["logos"]["the_grocer"]
    assert admin.get(updated).status_code == 200
    assert website[-2:] == ["https://fresh.org/", "https://fresh.org/icon.png"]
    admin.post("/delete_store/the_grocer", data={"ajax":"1"})
    assert admin.get(updated).status_code == 404


def test_unavailable_website_and_builtin(admin, website):
    result = admin.post("/add_store", data=dict(ajax="1", store_label="Offline",
                        urlStoreSelector="http://offline.org/locations")).json
    assert "aldi" not in result["logos"]
    url = "/api/stores/logos/" + result["logos"]["offline"]
    assert admin.get(url).status_code == admin.get(url).status_code == 204
    assert website == ["https://offline.org/", "https://offline.org/favicon.ico"]
    assert admin.post("/add_store", data=dict(ajax="1", store_label="Local")).json["logos"] == result["logos"]


def test_manual_upload_without_website_is_private_and_removable(admin, tmp_path, website):
    result = admin.post("/add_store", data=dict(
        ajax="1", view="directory", store_label="Main Market",
        store_logo=(BytesIO(artwork() + b"private metadata"), "../../unsafe.png"))).json
    ref = result["logos"]["main_market"]
    assert ref.startswith("upload-") and result["logos"]["main market"] == ref
    url = "/api/stores/logos/" + ref
    image = admin.get(url)
    assert image.mimetype == "image/png" and image.cache_control.private
    assert b"private metadata" not in image.data
    assert Image.open(BytesIO(image.data)).size == (256, 149)
    assert admin.get(url + "?viewer_user_id=user-b").status_code == 403
    sign_in(admin, "user-b")
    assert admin.get(url).status_code == 404
    sign_in(admin, "user-a")
    assert admin.get(url).data == image.data
    assert admin.post("/delete_store/main_market", data={"ajax":"1"}).json["ok"]
    assert admin.get(url).status_code == 404
    assert not list((data_dir(tmp_path) / "store-logo-uploads").glob("*"))
    assert not website


def test_upload_overrides_website_and_survives_edits(admin, website, tmp_path):
    for name in ("North", "South"):
        result = admin.post("/add_store", data=dict(ajax="1", store_label=name, homepage_url="https://grocer.org")).json
    auto = result["logos"]["north"]
    update = "/update_store/north"
    for _ in range(2):
        result = admin.post(update, data=dict(ajax="1", store_logo=(BytesIO(artwork()), "mark.png"))).json
        ref = result["logos"]["north"]
        assert ref != auto and result["logos"]["south"] == auto
        assert admin.get("/api/stores/logos/" + ref).status_code == 200
        assert len(list((data_dir(tmp_path) / "store-logo-uploads").glob("*"))) == 1
    result = admin.post(update, data=dict(ajax="1", homepage_url="https://fresh.org", store_label="New North")).json
    assert result["logos"]["new north"] == ref and not website
    result = admin.post(update, data=dict(ajax="1", reset_logo="1")).json
    assert admin.get("/api/stores/logos/" + ref).status_code == 404
    assert admin.get("/api/stores/logos/" + result["logos"]["north"]).status_code == 200
    assert website == ["https://fresh.org/", "https://fresh.org/icon.png"]


def test_manual_builtin_and_bad_uploads(admin, website):
    url = "/update_store/aldi"
    result = admin.post(url, data=dict(ajax="1", store_logo=(BytesIO(artwork()), "logo.png"))).json
    ref = result["logos"]["aldi"]
    assert admin.get("/api/stores/logos/" + ref).status_code == 200
    for invalid in (b"<svg></svg>", b"", b"x" * (5 * 1024 * 1024 + 1)):
        response = admin.post(url, data=dict(ajax="1", store_label="Invalid", store_logo=(BytesIO(invalid), "logo.png")))
        assert response.status_code == 400 and "logo" in response.json["error"]
    assert admin.post("/add_store", data=dict(ajax="1", store_label="Invalid",
                      store_logo=(BytesIO(b"fake"), "file.png"))).status_code == 400
    catalog = admin.get("/api/stores/catalog").json
    assert catalog["logos"]["aldi"] == ref
    assert all(row["label"] != "Invalid" for row in catalog["rows"])
    assert "aldi" not in admin.post(url, data=dict(ajax="1", reset_logo="1")).json["logos"]
    assert not website


def test_credential_editor_cannot_set_or_clear_upload(viewer):
    for fields in (dict(store_logo=(BytesIO(artwork()), "mark.png")), dict(reset_logo="1")):
        assert viewer.post("/update_store/aldi", data=dict(ajax="1", **fields)).status_code == 403
    assert "aldi" not in viewer.get("/api/stores/logos").json["logos"]


@pytest.mark.parametrize("format", ["JPEG", "WEBP"])
def test_raster_logo_converted_to_png(admin, format):
    buf = BytesIO()
    Image.new("RGB", (96, 64), "green").save(buf, format)
    buf.seek(0)
    result = admin.post("/update_store/aldi", data=dict(ajax="1", store_logo=(buf, "logo." + format.lower()))).json
    logo = admin.get("/api/stores/logos/" + result["logos"]["aldi"])
    assert Image.open(BytesIO(logo.data)).format == "PNG"


def test_failed_replacement_keeps_original_upload(admin, tmp_path, monkeypatch):
    from PushShoppingList.services import store_settings_service as settings

    def replace():
        return admin.post("/update_store/aldi", data=dict(ajax="1", store_logo=(BytesIO(artwork()), "logo.png")))

    ref = replace().json["logos"]["aldi"]
    def fail(_):
        raise OSError("settings unavailable")

    monkeypatch.setattr(settings, "save_store_settings", fail)
    with pytest.raises(OSError, match="settings unavailable"):
        replace()
    assert admin.get("/api/stores/logos/" + ref).status_code == 200
    assert [path.stem for path in (data_dir(tmp_path) / "store-logo-uploads").glob("*")] == [ref]


def test_structured_logo_and_icon_fallback(monkeypatch):
    calls = []
    def read(url, deadline, *, page=False):
        calls.append(url)
        if page:
            return "https://shop.org/", b'''<script type="application/ld+json">
                {"@graph":[{"@type":"Organization","logo":{"url":"/brand.png"}}]}</script>
                <link rel="icon" href="/tiny.png" sizes="16x16">
                <link rel="apple-touch-icon" href="//cdn.shop.org/touch.png">'''
        return url, artwork() if "touch" in url else b"<script>invalid</script>"
    monkeypatch.setattr(logos, "_read", read)
    assert logos.discover("https://shop.org").startswith(b"\x89PNG")
    assert calls == ["https://shop.org/", "https://shop.org/brand.png", "https://cdn.shop.org/touch.png"]


def test_only_public_sites(monkeypatch):
    for url in ("file:///local", "https://user:pw@shop.org/", "https://127.0.0.1", "https://localhost/",
                "https://shop.org:9999", "https://[::1]/", "https://shop.org\\@other.org"):
        assert not logos.website(url)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(None, None, None, None, ("10.0.0.1", 443))])
    assert not logos.discover("https://shop.org")
    assert logos._read("http://shop.org/", time.monotonic()+1) is None


def test_logo_browser(admin, rules_app, website, tmp_path):
    path = data_dir(tmp_path) / "store_settings.json"
    saved = json.loads(path.read_text(encoding="utf8"))
    saved["stores"]["old_market"] = {"label": "Old Market", "url": "https://fresh.org/search?q="}
    saved["enabled_stores"].append("old_market")
    path.write_text(json.dumps(saved), encoding="utf8")
    cookie = admin.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "store_logos.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value),
                              logo=base64.b64encode(artwork()).decode("ascii")))
    assert report["errors"] == []
    assert website == ["https://fresh.org/", "https://fresh.org/icon.png",
                       "https://grocer.org/", "https://grocer.org/brand.png"]
