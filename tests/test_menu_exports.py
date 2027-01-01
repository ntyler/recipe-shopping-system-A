"""An export is a private file, independent of its source menu and log."""
import os
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from flask import session
from PIL import Image

from PushShoppingList.services import cookbook_service as books, menu_export_service as exports
from PushShoppingList.services import menu_pdf_service as pdf, menu_store_service as menus
from PushShoppingList.services import menu_thumbnail_service as thumbs
from test_menu_library import menu_client, rules_app, run_browser


def write_pdf(path, color="white"):
    Image.new("RGB", (240, 320), color).save(
        path, "PDF", save_all=True, append_images=[Image.new("RGB", (240, 320), "grey")])
    return path


def remove_lunch(client):
    menu = next(row for row in client.get("/api/menu-library").json["menus"] if row["id"] == "menu:lunch")
    assert client.delete(menu["delete"], json=dict(confirmed=True, revision=menu["revision"])).json["ok"]


def test_repeated_exports_survive_menu_and_log_deletion(menu_client, rules_app, monkeypatch):
    client = menu_client
    colors = iter(["green", "blue"])
    monkeypatch.setattr(pdf, "write_recipe_page_pdf", lambda url, html, source, path: write_pdf(path, next(colors)))
    assert client.get("/api/menu-exports").json == {"exports": []}
    assert client.get("/menus/exported-pdfs").status_code == 200
    outputs = [client.post("/menus/lunch/export-pdf", headers={"Accept": "application/json"}).json for _ in range(2)]
    paths = [Path(row["local_pdf_path"]) for row in outputs]
    assert paths[0] != paths[1] and paths[0].read_bytes() != paths[1].read_bytes()
    response = client.get("/api/menu-exports")
    assert response.cache_control.private and response.cache_control.no_store
    assert b"local_pdf_path" not in response.data and b"private/local/path" not in response.data
    rows = response.json["exports"]
    assert len(rows) == 2 and all(row["linked"] for row in rows)
    log_id = outputs[0]["pdf_log_id"]
    assert client.post(f"/menus/lunch/pdf-log/{log_id}/delete", headers={"Accept":"application/json"}).json["ok"]
    remove_lunch(client)
    assert client.get("/api/menu-history?menu_id=lunch").status_code == 404
    assert client.get("/api/menu-exports").json["exports"] == [dict(row, linked=False) for row in rows]
    assert {client.get(row["href"]).data for row in rows} == {path.read_bytes() for path in paths}
    row = rows[0]
    view = client.get(row["href"])
    assert view.mimetype == "application/pdf" and view.cache_control.no_store and view.cache_control.private
    assert view.headers["Content-Disposition"].startswith("inline")
    download = client.get(row["download"])
    assert download.headers["Content-Disposition"].startswith("attachment") and download.data == view.data
    preview = client.get(row["preview"]).json["preview"]
    assert preview["pages"] == 2
    page = client.get(row["preview"], query_string=dict(page=2, v=preview["version"], document=preview["document"]))
    assert page.json["page"] == 2
    other = rules_app.test_client()
    assert other.get("/api/menu-exports").status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert other.get("/api/menu-exports").json["exports"] == []
    for url in (row["href"], row["download"], row["preview"]):
        assert other.get(url).status_code == 404


def test_legacy_orphans_and_untrusted_paths(menu_client, rules_app, tmp_path):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        old = write_pdf(folder / "Winter_Supper_rev_0123456789abcdef0123456789abcdef_menu.pdf")
        another = write_pdf(folder / "Lunch_menu.pdf")
        menus.record_menu_pdf_generated("lunch", "Lunch menu", another)
        menus.record_menu_pdf_generated("lunch", "Lunch menu", another)
        write_pdf(folder / ".staged.pdf")
        (folder / "broken.pdf").write_text("not a pdf")
        outside = write_pdf(tmp_path / "outside.pdf")
        menus.record_menu_pdf_generated("lunch", "Not an export", outside)
        try:
            (folder / "link.pdf").symlink_to(outside)
        except OSError:
            pass  # Some Windows installations do not grant symlink creation.
    rows = menu_client.get("/api/menu-exports").json["exports"]
    assert sorted(row["name"] for row in rows) == ["Lunch menu", "Winter Supper"]
    detached = next(row for row in rows if not row["linked"])
    assert menu_client.get(detached["href"]).data == old.read_bytes()
    old.unlink()
    assert menu_client.get(detached["href"]).status_code == 404
    assert menu_client.get("/menus/exported-pdfs/outside.pdf").status_code == 404


def test_uploaded_export_without_a_local_copy(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Lunch.pdf")
        content = path.read_bytes()
        log = menus.record_menu_pdf_generated("lunch", "Summer lunch", path)
        menus.update_menu_pdf_log(log["id"], cloudflare_pdf_path="menu-pdfs/Lunch.pdf", status="uploaded")
        path.unlink()
    def read(key, max_bytes):
        assert key == "menu-pdfs/Lunch.pdf"
        return {"ok": True, "bytes": content}
    monkeypatch.setattr(pdf.cloudflare_r2_storage, "read_pdf_object_bytes", read)
    remove_lunch(menu_client)
    row, = menu_client.get("/api/menu-exports").json["exports"]
    assert not row["linked"] and menu_client.get(row["href"]).data == content
    assert menu_client.get(row["preview"]).json["preview"]["pages"] == 2


def confirm_pdf(client, row):
    return client.delete(row["delete"], json={"confirmed": True, "revision": row["revision"]})


def test_delete_one_export_keeps_the_menu_other_exports_and_cookbooks(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        selected = write_pdf(folder / "Selected_menu.pdf")
        other = write_pdf(folder / "Other_menu.pdf", "blue")
        first = menus.record_menu_pdf_generated("lunch", "Selected", selected)
        second = menus.record_menu_pdf_generated("lunch", "Selected", selected)
        kept = menus.record_menu_pdf_generated("lunch", "Other", other)
        original = menus.load_menu_store()
        catalog = books.load_cookbooks()
        books.find_cookbook(catalog, "dinner")["menu_link"] = "pdf:" + first["id"]
        books.find_cookbook(catalog, "other")["menu_link"] = "pdf:" + kept["id"]
        books.save_cookbooks(catalog)
    rows = {r["name"]: r for r in menu_client.get("/api/menu-exports").json["exports"]}
    target = rows["Selected"]
    assert menu_client.get(target["preview"]).json["preview"]["pages"] == 2
    assert confirm_pdf(menu_client, target).json["ok"]
    assert not selected.exists() and other.exists()
    assert confirm_pdf(menu_client, target).status_code == 404
    for key in ("href", "download", "preview"):
        assert menu_client.get(target[key]).status_code == 404
    assert menu_client.get("/api/menu-exports").json["exports"] == [rows["Other"]]
    assert menu_client.get(rows["Other"]["href"]).data == other.read_bytes()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not thumbs._cache_path("export:" + target["id"]).exists()
        remaining = menus.load_menu_store()
        assert remaining == dict(original, pdf_logs=[log for log in original["pdf_logs"] if log not in (first, second)])
        updated = books.load_cookbooks()
        assert books.find_cookbook(updated, "dinner")["menu_link"] == "menu:lunch"
        assert books.find_cookbook(updated, "other")["menu_link"] == "pdf:" + kept["id"]
    assert menu_client.get("/api/menu-history?menu_id=lunch").status_code == 200
    remove_lunch(menu_client)
    row, = menu_client.get("/api/menu-exports").json["exports"]
    assert confirm_pdf(menu_client, row).json["ok"]
    assert not other.exists() and not menu_client.get("/api/menu-exports").json["exports"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not menus.load_menu_store()["pdf_exports"]


def test_pdf_deletion_requires_current_owner_and_unchanged_file(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Orphan.pdf")
    row, = menu_client.get("/api/menu-exports").json["exports"]
    other = rules_app.test_client()
    assert confirm_pdf(other, row).status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert confirm_pdf(other, row).status_code == 403
    assert confirm_pdf(other, dict(row, delete=row["delete"].replace("user-a", "user-b"))).status_code == 404
    for data in ({}, {"confirmed": False, "revision": row["revision"]}, {"confirmed": True}):
        assert menu_client.delete(row["delete"], json=data).status_code == 400
    assert confirm_pdf(menu_client, dict(row, delete=row["delete"] + "&viewer_user_id=user-a")).status_code == 403
    assert path.is_file()
    write_pdf(path, "blue")
    assert confirm_pdf(menu_client, row).status_code == 409
    assert path.exists()
    fresh, = menu_client.get("/api/menu-exports").json["exports"]
    assert confirm_pdf(menu_client, fresh).json["ok"]
    assert not path.exists()


def test_delete_export_restores_file_and_references_on_failure(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Lunch.pdf")
        log = menus.record_menu_pdf_generated("lunch", "Lunch", path)
        catalog = books.load_cookbooks()
        books.find_cookbook(catalog, "dinner")["menu_link"] = "pdf:" + log["id"]
        books.save_cookbooks(catalog)
    row, = menu_client.get("/api/menu-exports").json["exports"]
    def fail(payload):
        raise OSError("simulated storage failure")
    monkeypatch.setattr(exports, "save_menu_store", fail)
    assert confirm_pdf(menu_client, row).status_code == 503
    assert path.is_file() and menu_client.get("/api/menu-exports").json["exports"] == [row]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert books.find_cookbook(books.load_cookbooks(), "dinner")["menu_link"] == "pdf:" + log["id"]


def test_cloud_failure_rolls_back_and_retry_checks_the_object_version(menu_client, rules_app, monkeypatch):
    key = "menu-pdfs/Lunch.pdf"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Lunch.pdf")
        log = menus.record_menu_pdf_generated("lunch", "Lunch", path)
        menus.update_menu_pdf_log(log["id"], cloudflare_pdf_path=key, status="uploaded")
        menus.record_menu_pdf_generated("lunch", "Lunch reprint", path)
    row, = menu_client.get("/api/menu-exports").json["exports"]
    assert row["uploaded"]
    calls = []
    def remove(object_key, *, expected_etag):
        calls.append((object_key, expected_etag))
        return {"ok": len(calls) > 1}
    monkeypatch.setattr(exports.storage, "PACKAGE_DIR", path.parent)
    monkeypatch.setattr(exports.r2, "head_pdf_object", lambda k: dict(ok=True, exists=True, etag="current"))
    monkeypatch.setattr(exports.r2, "delete_pdf_object", remove)
    assert confirm_pdf(menu_client, row).status_code == 409
    assert path.exists() and menu_client.get("/api/menu-exports").json["exports"] == [row]
    assert confirm_pdf(menu_client, row).json["ok"]
    assert calls == [(key, "current")] * 2
    assert not path.exists() and not menu_client.get("/api/menu-exports").json["exports"]


def test_cloud_only_export_keeps_shared_object(menu_client, rules_app, monkeypatch):
    key = "menu-pdfs/Lunch.pdf"
    with rules_app.test_request_context("/"):
        for owner in ("user-a", "user-b"):
            session["user_id"] = owner
            data = menus.load_menu_store()
            data["pdf_exports"] = [dict(filename="Lunch.pdf", cloudflare_pdf_path=key, generated_at="2026-01-01")]
            menus.save_menu_store(data)
    monkeypatch.setattr(exports.storage, "PACKAGE_DIR", exports.storage.USER_DATA_DIR)
    def unexpected(*args, **kwargs):
        raise AssertionError("No remote mutation is needed for a shared file")
    monkeypatch.setattr(exports.r2, "head_pdf_object", unexpected)
    monkeypatch.setattr(exports.r2, "delete_pdf_object", unexpected)
    row, = menu_client.get("/api/menu-exports").json["exports"]
    assert confirm_pdf(menu_client, row).json == {"ok": True, "shared": True}
    assert not menu_client.get("/api/menu-exports").json["exports"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert menus.load_menu_store()["pdf_exports"][0]["cloudflare_pdf_path"] == key


def test_export_library_in_browser(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        menus.record_menu_pdf_generated("lunch", "Summer Lunch", write_pdf(folder / "Summer_Lunch_menu.pdf"))
        menus.record_menu_pdf_generated("lunch", "Evening Specials", write_pdf(folder / "Evening_menu.pdf"))
        write_pdf(folder / "Winter_Supper_menu.pdf")
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_exports.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "name": cookie.key, "value": cookie.value, "screens": os.environ.get("EXPORT_PDF_QA"),
    })
    if result["diagnostics"]:
        print("Browser diagnostics", result["diagnostics"])
    assert result["errors"] == []


def test_bulk_export_actions_in_browser(menu_client, rules_app, tmp_path):
    import pypdfium2 as pdfium

    def pages(content):
        with closing(pdfium.PdfDocument(content)) as document:
            result = []
            for page in document:
                with closing(page), closing(page.render()) as bitmap:
                    result.append((page.get_size(), bitmap.to_pil().tobytes()))
            return result

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"].append(dict(id="supper", menu_title="Winter Supper"))
        menus.save_menu_store(store)
        folder = pdf.menu_pdf_storage_dir()
        for mid, title, filename, color in [
            ("lunch", "Summer Lunch", "Summer_Lunch_menu.pdf", "yellow"),
            ("lunch", "Evening Specials", "Evening_menu.pdf", "red"),
            ("supper", "Winter Supper", "Winter_Supper_menu.pdf", "blue"),
        ]:
            menus.record_menu_pdf_generated(mid, title, write_pdf(folder / filename, color))
        write_pdf(folder / "Garden_Brunch_menu.pdf")
        expected = {name: (folder / name).read_bytes() for name in
                    ("Evening_menu.pdf", "Winter_Supper_menu.pdf", "Garden_Brunch_menu.pdf")}
        before = menus.load_menu_store()
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_exports_bulk.cjs"
    archive = tmp_path / "exports.zip"
    merged = tmp_path / "merged.pdf"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "name": cookie.key, "value": cookie.value, "screens": os.environ.get("EXPORT_PDF_QA"),
        "archive": str(archive), "merged": str(merged),
    }, timeout=300)
    assert result["errors"] == []
    with ZipFile(archive) as bundle:
        assert bundle.namelist() == list(expected)
        for name, content in expected.items():
            assert bundle.read(name) == content
    order = ["Winter_Supper_menu.pdf", "Evening_menu.pdf", "Garden_Brunch_menu.pdf"]
    assert pages(merged.read_bytes()) == [page for name in order for page in pages(expected[name])]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        after = menus.load_menu_store()
        assert after == dict(before, pdf_logs=[log for log in before["pdf_logs"] if log["id"] == "l1"])
        assert not list(folder.glob("*.pdf"))
    assert menu_client.get("/api/menu-history?menu_id=lunch").status_code == 200
    assert menu_client.get("/api/menu-history?menu_id=supper").status_code == 200
