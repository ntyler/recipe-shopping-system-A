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


def padded_artwork(background="white", color="#358650", size=(1200, 900)):
    # Deliberately off-center, with a white interior that must not be removed.
    image = Image.new("RGBA", size, background)
    image.paste(color, (35, 29, 175, 89))
    image.paste("white", (70, 41, 140, 77))
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("background", ["white", "#fafbff", (0, 0, 0, 0)])
def test_trim_before_resize_preserves_full_detail_and_inner_white(background):
    png = logos._thumbnail(padded_artwork(background))
    with Image.open(BytesIO(png)) as image:
        assert image.size == (140, 60)
        assert image.getpixel((0, 0)) == (53, 134, 80, 255)
        assert image.getpixel((65, 25)) == (255, 255, 255, 255)


def test_trim_preserves_white_ink_and_handles_empty_backgrounds():
    transparent = (0, 0, 0, 0)
    white_mark = logos._thumbnail(padded_artwork(transparent, "white"))
    assert Image.open(BytesIO(white_mark)).size == (140, 60)
    white_sheet = logos._thumbnail(padded_artwork("white", "white", (220, 120)))
    assert Image.open(BytesIO(white_sheet)).size == (220, 120)
    # White and colored details are both artwork on a transparent surface.
    image = Image.new("RGBA", (160, 96), transparent)
    image.paste("white", (10, 10, 45, 50))
    image.paste("red", (60, 15, 99, 72))
    assert logos._trim_margins(image).size == (89, 62)


def test_existing_padded_logos_fit_without_rewriting_files(admin, tmp_path, website):
    settings = data_dir(tmp_path) / "store_settings.json"
    ref = "upload-" + "a" * 32
    old_image = padded_artwork(size=(250, 155))
    path = data_dir(tmp_path) / "store-logo-uploads" / (ref + ".png")
    cache = data_dir(tmp_path) / "store-logos" / (logos._site_id("https://grocer.org") + ".png")
    for file in (path, cache):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(old_image)
    settings.write_text(json.dumps({"stores": {
        "first": {"label": "First", "logo_upload": ref},
        "second": {"label": "Second", "url": "https://grocer.org/search"},
    }}), encoding="utf8")
    before = settings.read_bytes()
    sources = admin.get("/api/stores/logos").json["logos"]
    for key in ("first", "second"):
        response = admin.get("/api/stores/logos/" + sources[key])
        assert Image.open(BytesIO(response.data)).size == (140, 60)
    assert settings.read_bytes() == before
    assert path.read_bytes() == cache.read_bytes() == old_image
    assert not website


def test_new_manual_framing_and_legacy_crops_keep_intended_margins(admin):
    png = padded_artwork(size=(256, 150))
    assert logos._fit_saved_logo(png, uploaded=True) == png
    assert Image.open(BytesIO(logos._fit_saved_logo(png, uploaded=False))).size == (140, 60)
    for flag, expected in [("1", (256, 150)), ("", (140, 60))]:
        result = admin.post("/update_store/aldi", data=dict(
            ajax="1", logo_cropped=flag, store_logo=(BytesIO(png), "logo.png"))).json
        saved = admin.get("/api/stores/logos/" + result["logos"]["aldi"])
        assert Image.open(BytesIO(saved.data)).size == expected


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
    for count in (1, 2):
        result = admin.post(update, data=dict(ajax="1", store_logo=(BytesIO(artwork()), "mark.png"))).json
        ref = result["logos"]["north"]
        assert ref != auto and result["logos"]["south"] == auto
        assert admin.get("/api/stores/logos/" + ref).status_code == 200
        assert len(list((data_dir(tmp_path) / "store-logo-uploads").glob("*"))) == count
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


def test_background_removal_belongs_to_each_store(admin, website):
    common = dict(ajax="1", homepage_url="https://grocer.org")
    admin.post("/add_store", data=dict(common, store_label="North Market", remove_logo_background="0"))
    result = admin.post("/add_store", data=dict(common, store_label="South")).json
    assert result["logos"]["north_market"] == result["logos"]["south"]
    assert result["logo_background_removal"] == {"north_market": False, "north market": False}
    update = "/update_store/north_market"
    result = admin.post(update, data=dict(ajax="1", store_label="New North")).json
    prefs = {"north_market": False, "new north": False}
    assert result["logo_background_removal"] == prefs
    for url in ("/api/stores/logos", "/api/stores/catalog"):
        assert admin.get(url).json["logo_background_removal"] == prefs
    assert admin.post(update, data=dict(ajax="1", remove_logo_background="1")).json[
        "logo_background_removal"]["north_market"] is True
    result = admin.post("/update_store/aldi", data=dict(ajax="1", remove_logo_background="0")).json
    assert result["logo_background_removal"]["aldi"] is False
    sign_in(admin, "user-b")
    assert not admin.get("/api/stores/logos").json["logo_background_removal"]


def test_recrop_restore_and_replace_preserve_previous_source(admin, tmp_path):
    url = "/update_store/aldi"
    endpoint = "/api/stores/logos/"
    source = padded_artwork() + b"private metadata"
    crop = padded_artwork(size=(256, 150))
    position = dict(zoom=175, x=31.5, y=-8)

    def recrop(**extra):
        return admin.post(url, data=dict(ajax="1", logo_position=json.dumps(position), logo_cropped="1",
                                         store_logo=(BytesIO(crop), "card.png"), **extra))

    first = recrop(store_logo_original=(BytesIO(source), "full.png")).json
    ref = first["logos"]["aldi"]
    assert first["logo_crops"]["aldi"] == dict(position, builtin=False)
    original = admin.get(endpoint + ref + "/original")
    assert original.cache_control.private and original.cache_control.no_store
    assert Image.open(BytesIO(original.data)).size == (1200, 900)
    assert b"private metadata" not in original.data
    assert admin.get(endpoint + ref + "/original?viewer_user_id=user-b").status_code == 403
    sign_in(admin, "user-b")
    assert admin.get(endpoint + ref + "/original").status_code == 403
    sign_in(admin, "user-a")

    second = recrop(logo_base=ref).json["logos"]["aldi"]
    assert second != ref and admin.get(endpoint + ref + "/original").status_code == 404
    assert admin.get(endpoint + second + "/original").data == original.data
    assert recrop(logo_base=ref).status_code == 400  # Stale open editor.
    assert recrop(store_logo_original=(BytesIO(b"invalid"), "bad.png")).status_code == 400
    restored = admin.post(url, data=dict(ajax="1", restore_logo="1", logo_base=second)).json
    assert "aldi" not in restored["logo_crops"]
    saved = endpoint + restored["logos"]["aldi"]
    assert Image.open(BytesIO(admin.get(saved).data)).size == (140, 60)
    assert admin.get(saved + "/original").data == original.data
    assert admin.get(endpoint + second).status_code == 404
    replacement = admin.post(url, data=dict(ajax="1", store_logo=(BytesIO(artwork()), "new.png"))).json
    assert admin.get(saved + "/original").status_code == 404
    originals = data_dir(tmp_path) / "store-logo-originals"
    assert {p.stem for p in originals.glob("*.png")} == {restored["logos"]["aldi"], replacement["logos"]["aldi"]}
    admin.post(url, data=dict(ajax="1", reset_logo="1"))
    assert len(list(originals.glob("*.png"))) == 2
    admin.post("/delete_store/aldi", data=dict(ajax="1"))
    assert not list(originals.glob("*.png"))


def test_logo_history_restores_frame_original_and_preference(admin, tmp_path, website):
    path = "/api/stores/market/logo-history"
    update = "/update_store/market"
    first = admin.post("/add_store", data=dict(
        store_label="Market", ajax="1", logo_position='{"zoom":145,"x":-14,"y":2}',
        store_logo_original=(BytesIO(padded_artwork()), "original.png"),
        store_logo=(BytesIO(padded_artwork(size=(256, 150))), "crop.png"),
        remove_logo_background="0")).json
    a = first["logos"]["market"]
    old = "/api/stores/logos/" + a
    thumb, source = admin.get(old).data, admin.get(old + "/original").data
    second = admin.post(update, data=dict(ajax="1", store_logo=(BytesIO(artwork()), "new.png"),
                                          remove_logo_background="1")).json
    b = second["logos"]["market"]
    assert second["logo_history_counts"] == {"market": 1}
    assert "logo_history" not in second["stores"]["market"]
    assert admin.get(old).status_code == admin.get(old + "/original").status_code == 404
    admin.post(update, data=dict(ajax="1", store_label="Renamed Market"))
    listing = admin.get(path)
    assert listing.cache_control.no_store
    entry, = listing.json["versions"]
    assert entry["cropped"] and not entry["remove"] and entry["replaced_at"]
    preview = path + "/" + entry["id"]
    assert admin.get(preview).data == thumb
    assert admin.get(preview + "?viewer_user_id=user-b").status_code == 403
    assert admin.get(preview.replace("/market/", "/aldi/")).status_code == 404
    sign_in(admin, "user-b")
    assert admin.get(path).status_code == admin.get(preview).status_code == 403
    sign_in(admin, "user-a")
    restore = dict(ajax="1", logo_history_id=entry["id"], logo_base=b)
    assert admin.post("/update_store/aldi", data=dict(restore, logo_base="builtin")).status_code == 400
    assert admin.post(update, data=dict(restore, logo_base="outdated")).status_code == 400
    assert admin.post(update, data=dict(restore, reset_logo="1")).status_code == 400
    result = admin.post(update, data=restore).json
    assert result["logos"]["market"] == a
    assert result["logo_crops"]["market"] == first["logo_crops"]["market"]
    assert result["logo_background_removal"]["market"] is False
    assert result["stores"]["market"]["label"] == "Renamed Market"
    assert admin.get(old + "/original").data == source
    assert admin.get(preview).status_code == 404
    assert admin.post(update, data=restore).status_code == 400
    reverse, = admin.get(path).json["versions"]
    assert admin.post(update, data=dict(ajax="1", logo_history_id=reverse["id"], logo_base=a)).json["logos"]["market"] == b
    admin.post("/delete_store/market", data=dict(ajax="1"))
    assert admin.get(path).status_code == 404
    for folder in ("store-logo-originals", "store-logo-uploads"):
        assert not list((data_dir(tmp_path) / folder).glob("*"))
    assert not website


def test_delete_logo_version_and_clear_only_this_store(admin, tmp_path, monkeypatch):
    from PushShoppingList.services import store_settings_service as settings

    def upload(key, *, crop=False):
        fields = dict(ajax="1", remove_logo_background="0")
        if crop:
            fields.update(logo_position='{"zoom":135,"x":-3,"y":5}',
                          store_logo_original=(BytesIO(padded_artwork()), "original.png"),
                          store_logo=(BytesIO(padded_artwork(size=(256, 150))), "crop.png"))
        else:
            fields["store_logo"] = (BytesIO(artwork()), "mark.png")
        return admin.post("/update_store/" + key, data=fields).json

    path = "/api/stores/local/logo-history"
    other = "/api/stores/other/logo-history"
    for key in ("local", "other"):
        admin.post("/add_store", data=dict(ajax="1", store_label=key))
    upload("local", crop=True)
    folders = [data_dir(tmp_path) / folder for folder in ("store-logo-uploads", "store-logo-originals")]
    def files():
        return {file for folder in folders for file in folder.glob("*.png")}

    first_files = files()
    assert len(first_files) == 3
    upload("local")
    upload("other")
    upload("other")
    other_versions = admin.get(other).json["versions"]
    before = admin.get(path).json
    headers = {"X-CSRF-Token": before["csrf"]}
    item = "/" + before["versions"][0]["id"]
    stale = dict(version_ids=[before["versions"][0]["id"]])
    assert admin.delete(path + item).status_code == 403
    assert admin.delete(path, json=stale, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert admin.delete(path + item + "?viewer_user_id=user-b", headers=headers).status_code == 403
    assert admin.delete(other + item, headers=headers).status_code == 404
    assert admin.delete(path, headers=headers).status_code == 400
    active = upload("local", crop=True)
    current = "/api/stores/logos/" + active["logos"]["local"]
    source = admin.get(current + "/original").data
    snapshot = files()
    assert admin.delete(path, json=stale, headers=headers).status_code == 409
    assert len(admin.get(path).json["versions"]) == 2
    def fail(_):
        raise OSError("save failed")
    with monkeypatch.context() as patch:
        patch.setattr(settings, "save_store_settings", fail)
        with pytest.raises(OSError, match="save failed"):
            admin.delete(path + item, headers=headers)
    assert files() == snapshot and admin.get(path + item).status_code == 200
    remaining, = admin.delete(path + item, headers=headers).json["versions"]
    assert files() == snapshot - first_files
    assert admin.get(path + item).status_code == admin.delete(path + item, headers=headers).status_code == 404
    assert admin.post("/update_store/local", data=dict(
        ajax="1", logo_base=active["logos"]["local"], logo_history_id=item[1:])).status_code == 400
    assert admin.get("/api/stores/catalog").json["logo_history_counts"]["local"] == 1
    cleared = admin.delete(path, json=dict(version_ids=[remaining["id"]]), headers=headers)
    assert cleared.json["versions"] == admin.get(path).json["versions"] == []
    assert admin.get(path + "/" + remaining["id"]).status_code == 404
    assert len(files()) == len(snapshot) - len(first_files) - 2
    assert admin.get(other).json["versions"] == other_versions
    catalog = admin.get("/api/stores/logos").json
    assert catalog["logo_history_counts"] == {"other": 1}
    for field in ("logos", "logo_crops", "logo_background_removal"):
        assert catalog[field] == active[field]
    assert admin.get(current + "/original").data == source


def test_clear_logo_history_keeps_shared_website_cache_and_current_logo(admin, website):
    for name in ("North", "South"):
        result = admin.post("/add_store", data=dict(ajax="1", store_label=name, homepage_url="https://grocer.org")).json
    shared = "/api/stores/logos/" + result["logos"]["south"]
    artwork_before = admin.get(shared).data
    admin.post("/update_store/north", data=dict(ajax="1", store_logo=(BytesIO(artwork()), "new.png")))
    path = "/api/stores/north/logo-history"
    data = admin.get(path).json
    response = admin.delete(path, json=dict(version_ids=[data["versions"][0]["id"]]),
                            headers={"X-CSRF-Token": data["csrf"]})
    assert response.status_code == 200 and not response.json["versions"]
    assert admin.get(shared).data == artwork_before
    assert website == ["https://grocer.org/", "https://grocer.org/brand.png"]


def test_non_admin_cannot_delete_logo_history(viewer):
    path = "/api/stores/aldi/logo-history"
    with viewer.session_transaction() as session:
        session["admin_csrf"] = "test-token"
    for url in (path, path + "/version"):
        assert viewer.delete(url, headers={"X-CSRF-Token": "test-token"}, json={"version_ids": ["version"]}).status_code == 403


def test_website_history_keeps_artwork_without_reverting_links(admin, website):
    result = admin.post("/add_store", data=dict(ajax="1", store_label="Market", homepage_url="https://grocer.org")).json
    original = admin.get("/api/stores/logos/" + result["logos"]["market"]).data
    result = admin.post("/update_store/market", data=dict(ajax="1", homepage_url="https://fresh.org")).json
    version, = admin.get("/api/stores/market/logo-history").json["versions"]
    assert version["kind"] == "website"
    result = admin.post("/update_store/market", data=dict(ajax="1", logo_base=result["logos"]["market"],
                                                          logo_history_id=version["id"])).json
    assert result["stores"]["market"]["logo_site"] == "https://fresh.org"
    assert admin.get("/api/stores/logos/" + result["logos"]["market"]).data == original
    assert website == ["https://grocer.org/", "https://grocer.org/brand.png"]


def test_logo_history_limit_and_failed_save(admin, tmp_path, monkeypatch):
    from PushShoppingList.services import store_settings_service as settings

    admin.post("/add_store", data=dict(ajax="1", store_label="Local"))
    def replace():
        return admin.post("/update_store/local", data=dict(ajax="1", store_logo=(BytesIO(artwork()), "new.png")))

    refs = [replace().json["logos"]["local"] for _ in range(logos._HISTORY_LIMIT + 2)]
    path = "/api/stores/local/logo-history"
    versions = admin.get(path).json["versions"]
    assert len(versions) == logos._HISTORY_LIMIT
    def fail(_):
        raise OSError("save failed")
    monkeypatch.setattr(settings, "save_store_settings", fail)
    with pytest.raises(OSError, match="save failed"):
        replace()
    assert admin.get(path).json["versions"] == versions
    for folder in ("store-logo-originals", "store-logo-uploads"):
        assert {p.stem for p in (data_dir(tmp_path) / folder).glob("*")} == set(refs[1:])


def test_auto_logo_crop_keeps_source_across_link_changes(admin, website, tmp_path):
    result = admin.post("/add_store", data=dict(ajax="1", store_label="Market", homepage_url="https://grocer.org")).json
    ref = result["logos"]["market"]
    endpoint = "/api/stores/logos/"
    admin.get(endpoint + ref)
    original = admin.get(endpoint + ref + "/original").data
    assert Image.open(BytesIO(original)).size == (360, 210)
    result = admin.post("/update_store/market", data=dict(
        ajax="1", homepage_url="https://fresh.org", logo_base=ref, logo_position='{"zoom":120,"x":0,"y":0}',
        store_logo=(BytesIO(padded_artwork(size=(256, 150))), "card.png"))).json
    active = result["logos"]["market"]
    assert admin.get(endpoint + active + "/original").data == original
    assert website == ["https://grocer.org/", "https://grocer.org/brand.png"]
    admin.post("/delete_store/market", data=dict(ajax="1"))
    assert admin.get(endpoint + active + "/original").status_code == 404
    for folder in ("store-logo-originals", "store-logo-uploads"):
        assert not list((data_dir(tmp_path) / folder).glob("*"))


def test_credential_editor_cannot_set_or_clear_upload(viewer):
    for fields in (dict(store_logo=(BytesIO(artwork()), "mark.png")), dict(reset_logo="1"),
                   dict(remove_logo_background="0"), dict(restore_logo="1"), dict(logo_history_id="old"),
                   dict(store_logo_original=(BytesIO(artwork()), "source.png"))):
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
    assert [path.stem for path in (data_dir(tmp_path) / "store-logo-originals").glob("*")] == [ref]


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


def logo_on_paper():
    # The near-white corners remain after rectangular margin trimming.
    image = Image.new("RGB", (240, 180), "#fafbff")
    image.paste("#358650", (45, 29, 165, 89))
    image.paste("#358650", (35, 39, 175, 79))
    image.paste("white", (70, 41, 140, 77))
    return logos._png(image)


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
                              logo=base64.b64encode(artwork()).decode("ascii"),
                              padded=base64.b64encode(logo_on_paper()).decode("ascii")))
    assert report["errors"] == []
    assert website == ["https://fresh.org/", "https://fresh.org/icon.png",
                       "https://grocer.org/", "https://grocer.org/brand.png"]
