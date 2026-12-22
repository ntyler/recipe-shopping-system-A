import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import session

from PushShoppingList.services import pdf_share_migration_service as migration
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services import recipe_url_service as urls
from PushShoppingList.services import recipe_extract_service as extract
from PushShoppingList.services.storage_service import scoped_extractor_data_path
from test_ingredient_image_lightbox import run_browser
from test_pdf_share_migration_service import encryptor, install
from test_rules_editor import rules_app


LIBRARY = "/sections/shared-recipe-pdfs?view=library"
SAMPLE = b"%PDF-1.4\n%%EOF\n"


def signed_in(app, owner):
    browser = app.test_client()
    with browser.session_transaction() as auth:
        auth["user_id"] = owner
    return browser


@pytest.fixture
def library(rules_app, tmp_path, monkeypatch):
    # Restore the app's account-scoped paths within the fixture's temporary user data root.
    monkeypatch.setattr(extract, "PDF_FOLDER", scoped_extractor_data_path("pdf"))
    for module in (edit, extract):
        monkeypatch.setattr(module, "OUTPUT_FOLDER", scoped_extractor_data_path("output"))
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(shares, "PDF_DIR", tmp_path / "legacy")
    monkeypatch.setattr(shares, "PDF_SHARE_LINKS_FILE", tmp_path / "shares.json")
    monkeypatch.setenv(shares.PDF_SHARE_BACKEND_ENV, "json")
    legacy = shares.pdf_storage_dir() / "summer_garden_salad.pdf"
    legacy.write_bytes(SAMPLE)
    shares.create_pdf_share_link(legacy.name, {"user_id": "user-a"})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)
        recipes = []
        for i, title in enumerate(["Lemon Parmesan Orzo", "Honey Garlic Salmon", "Roasted Tomato Soup"]):
            url = f"https://kitchen.example.com/recipes/{i}"
            recipes.append(url)
            urls.save_recipe_url_name(url, title)
            path = edit.generated_recipe_pdf_path(url)
            path.parent.mkdir(parents=True, exist_ok=True)
            if i != 1:
                path.write_bytes(SAMPLE + b"local")
            edit.save_recipe_output(url, {
                "source_url": url, "recipe_title": "Original title", "favorite": i == 0,
                "generated_pdf_path": str(path),
                "generated_cloudflare_pdf_url": f"https://public.example.com/{i}.pdf" if i else "",
                "generated_recipe_pdf_uploaded_at": "2026-07-05T02:35:11Z",
            })
        urls.save_recipe_urls(recipes)
    return signed_in(rules_app, "user-a")


@pytest.mark.parametrize("backend", ["json", "db_only"])
def test_library_links_and_access(library, rules_app, monkeypatch, tmp_path, backend):
    if backend == "db_only":
        database = tmp_path / "application.sqlite3"
        install(database)
        source = shares.PDF_SHARE_LINKS_FILE
        migration.apply_pdf_share_migration(
            migration.preview_pdf_share_migration(source), source, database, encryptor(),
            approval=migration.APPLY_APPROVAL_PHRASE,
        )
        monkeypatch.setenv(shares.PDF_SHARE_BACKEND_ENV, backend)
        monkeypatch.setattr(shares, "PDF_SHARE_DB_PATH", database)
        monkeypatch.setattr(shares, "pdf_share_encryptor", encryptor)

    member = signed_in(rules_app, "user-b")
    assert b'id="recipePdfs"' not in member.get("/").data
    assert member.get(LIBRARY).status_code == 204
    assert member.get("/pdfs").status_code == 403
    assert library.get("/pdfs").location.endswith("/#recipePdfs")
    assert library.get("/sections/shared-recipe-pdfs").location.endswith("/#recipePdfs")
    response = library.get(LIBRARY)
    assert response.cache_control.no_store
    assert b"pdf_path" not in response.data and b"created_by_email" not in response.data
    data = {r["title"]: r for r in response.json["pdfs"]}
    assert data["Honey Garlic Salmon"]["storage"] == "cloud"
    assert data["Roasted Tomato Soup"]["public_url"]
    assert data["Summer Garden Salad"]["link"]
    row = data["Lemon Parmesan Orzo"]
    assert not row["public_url"] and row["storage"] == "workspace"
    form = {"pdf_filename": row["filename"], "storage": "workspace"}
    assert library.post("/pdfs/share", json={**form, "expires_days": -1}).status_code == 400
    result = library.post("/pdfs/share", json={**form, "expires_days": 7, "allow_download": False}).json
    assert result["created"]
    assert not library.post("/pdfs/share", json=form).json["created"]
    public = rules_app.test_client()
    path = urlsplit(result["share_url"]).path
    assert public.get(path).data == SAMPLE + b"local"
    assert public.get(path + "/download").status_code == 403
    assert library.get(row["view"] + "&download=1").headers["Content-Disposition"].startswith("attachment")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-b@example.com"})
    assert member.get(LIBRARY).json["pdfs"] == []
    assert member.get(row["view"]).status_code == 404
    assert member.post("/pdfs/share/revoke", json={"token": result["token"]}).status_code == 404
    folder = shares.workspace_pdf_dir("user-b")
    folder.mkdir(exist_ok=True, parents=True)
    (folder / row["filename"]).write_bytes(SAMPLE + b"other")
    second = member.post("/pdfs/share", json=form).json
    assert second["token"] != result["token"]
    assert public.get(urlsplit(second["share_url"]).path).data == SAMPLE + b"other"
    assert public.get(path).data == SAMPLE + b"local"
    assert library.post("/pdfs/share/revoke", json={"token": result["token"]}).json["ok"]
    assert public.get(path).status_code == 410


def test_expired_pdf_links_are_hidden_and_can_be_replaced(library, rules_app):
    data = shares.load_share_links()
    original = data["links"][0]
    original["expires_at"] = "2000-01-01T00:00:00Z"
    shares.save_share_links(data)
    response = library.get(LIBRARY)
    row = next(row for row in response.json["pdfs"] if row["storage"] == "legacy")
    assert row["expired"] and row["link"] is None
    assert original["token"].encode() not in response.data
    assert rules_app.test_client().get("/share/pdf/" + original["token"]).status_code == 410
    new = library.post("/pdfs/share", json={"pdf_filename": row["filename"], "expires_days": 1})
    assert new.json["created"] and new.json["token"] != original["token"]


def test_publish_keeps_existing_share_working(library, rules_app, monkeypatch):
    # Even when recipe generation removes local copies, library links still need them.
    monkeypatch.setattr(edit.cloudflare_r2_storage, "delete_local_pdf_after_upload", lambda: True)
    monkeypatch.setattr(edit.cloudflare_r2_storage, "upload_pdf", lambda path, **kwargs: {
        "ok": True, "public_url": "https://public.example.com/orzo.pdf",
        "object_key": "recipe-pdfs/orzo.pdf", "uploaded_at": "2026-07-06T03:00:00Z",
    })
    monkeypatch.setattr(edit, "validate_recipe_pdf_for_cloudflare_upload", lambda *args, **kwargs: {"ok": True})
    row = next(row for row in library.get(LIBRARY).json["pdfs"] if row["title"] == "Lemon Parmesan Orzo")
    form = {"pdf_filename": row["filename"], "storage": "workspace"}
    token = library.post("/pdfs/share", json=form).json["token"]
    uploaded = library.post("/pdfs/cloudflare_upload", json=form)
    assert uploaded.json["ok"], uploaded.json
    assert "pdf_path" not in uploaded.json
    assert rules_app.test_client().get("/share/pdf/" + token).data == SAMPLE + b"local"
    row = next(row for row in library.get(LIBRARY).json["pdfs"] if row["title"] == "Lemon Parmesan Orzo")
    assert row["public_url"] == uploaded.json["pdf_public_url"]
    assert row["link"]["token"] == token


def test_pdf_browser(library, rules_app):
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_pdfs.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
