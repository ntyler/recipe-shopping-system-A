"""An export is a private file, independent of its source menu and log."""
import os
from pathlib import Path

from flask import session
from PIL import Image

from PushShoppingList.services import menu_pdf_service as pdf, menu_store_service as menus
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


def test_export_library_in_browser(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        menus.record_menu_pdf_generated("lunch", "Summer Lunch", write_pdf(folder / "Summer_Lunch_menu.pdf"))
        write_pdf(folder / "Winter_Supper_menu.pdf")
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_exports.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "name": cookie.key, "value": cookie.value, "screens": os.environ.get("EXPORT_PDF_QA"),
    })
    if result["diagnostics"]:
        print("Browser diagnostics", result["diagnostics"])
    assert result["errors"] == []
