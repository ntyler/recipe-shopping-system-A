"""An export is a private file, independent of its source menu and log."""
import os
from contextlib import closing
from io import BytesIO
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


def merge_request(rows, name="Dinner menus"):
    return dict(name=name, sources=[dict(id=row["id"], revision=row["revision"]) for row in rows])


def rename_pdf(client, row, name):
    return client.patch(row["rename"], json=dict(name=name, revision=row["revision"]))


def test_bulk_rename_preserves_order_files_and_menus(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        paths = [write_pdf(folder / name, color) for name, color in
                 (("Lunch.pdf", "green"), ("Remote.pdf", "red"), ("Archive.pdf", "blue"), ("Other.pdf", "white"))]
        originals = {path.name: path.read_bytes() for path in paths}
        menus.record_menu_pdf_generated("lunch", "Lunch", paths[0])
        log = menus.record_menu_pdf_generated("lunch", "Remote", paths[1])
        menus.update_menu_pdf_log(log["id"], cloudflare_pdf_path="menu-pdfs/Remote.pdf", status="uploaded")
        paths[1].unlink()
        before = menus.load_menu_store()
        cookbooks = books.load_cookbooks()
    monkeypatch.setattr(exports.r2, "read_pdf_object_bytes",
                        lambda key, max_bytes: dict(ok=key == "menu-pdfs/Remote.pdf", bytes=originals["Remote.pdf"]))
    url = "/api/menu-exports?viewer_user_id=user-a"
    library = {row["filename"]: row for row in menu_client.get(url).json["exports"]}
    targets = [library[name] for name in ("Archive.pdf", "Remote.pdf", "Lunch.pdf")]
    response = menu_client.patch(url, json=merge_request(targets, " Cafe\u0301 menu.PDF "))
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    updated = response.json["exports"]
    assert [row["name"] for row in updated] == ["Café menu 01", "Café menu 02", "Café menu 03"]
    for old, new in zip(targets, updated, strict=True):
        assert old["revision"] != new["revision"]
        assert new == dict(old, name=new["name"], filename=new["name"] + ".pdf", revision=new["revision"])
        with closing(menu_client.get(old["download"])) as download:
            assert download.data == originals[old["filename"]]
            assert "Caf%C3%A9%20menu%20" in download.headers["Content-Disposition"]
    # Re-number the same files in reverse order, then cross a digit boundary.
    reversed_rows = menu_client.patch(url, json=merge_request(updated[::-1], "Café menu")).json["exports"]
    assert [row["id"] for row in reversed_rows] == [row["id"] for row in targets[::-1]]
    assert [row["name"] for row in reversed_rows] == [row["name"] for row in updated]
    numbered = menu_client.patch(url, json=dict(merge_request(reversed_rows, "Patio"), start=99)).json["exports"]
    assert [row["filename"] for row in numbered] == ["Patio 099.pdf", "Patio 100.pdf", "Patio 101.pdf"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_exports=before["pdf_exports"], pdf_rename_undo=[]) == before
        assert books.load_cookbooks() == cookbooks
        assert all(path.read_bytes() == originals[path.name] for path in (paths[0], paths[2], paths[3]))
        assert not paths[1].exists()
    remove_lunch(menu_client)
    available = menu_client.get(url).json["exports"]
    assert library["Other.pdf"] in available
    assert all(dict(row, linked=False) in available for row in numbered)
    undo = menu_client.get(url).json["undo"]
    assert undo["id"] != response.json["undo"]["id"]
    assert menu_client.post(undo["url"], json={"id": response.json["undo"]["id"]}).status_code == 409
    restored = menu_client.post(undo["url"], json={"id": undo["id"]})
    assert restored.json["exports"] == [dict(row, linked=False) for row in reversed_rows]
    assert menu_client.get(url).json["undo"] == restored.json["undo"]
    assert restored.json["undo"]["id"] != undo["id"]
    assert menu_client.post(undo["url"], json={"id": undo["id"]}).status_code == 409
    redo = restored.json["redo"]
    redone = menu_client.post(redo["url"], json={"id": redo["id"]})
    assert redone.json["exports"] == [dict(row, linked=False) for row in numbered]
    assert menu_client.get(url).json["exports"] == available
    assert not paths[1].exists()


def test_bulk_rename_history_overlapping_ranges_and_branching(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        for title in ("Lunch", "Dinner", "Supper", "Brunch"):
            path = write_pdf(folder / f"{title}_menu.pdf")
            menus.record_menu_pdf_generated("lunch", title, path)
        before = menus.load_menu_store()
        books_before = books.load_cookbooks()
        files = {path: path.read_bytes() for path in folder.glob("*.pdf")}
    url = "/api/menu-exports?viewer_user_id=user-a"
    history_url = "/api/menu-exports/rename-history?viewer_user_id=user-a"

    def library():
        return {row["id"]: row for row in menu_client.get(url).json["exports"]}

    def history():
        result = menu_client.get(history_url)
        assert result.status_code == 200 and result.cache_control.private and result.cache_control.no_store
        return result.json

    def apply(stack, index=0):
        return menu_client.post(stack["url"], json=dict(id=stack["id"], through=stack["steps"][index]["id"]))

    assert history() == {}
    assert menu_client.get("/api/menu-exports/rename-history").status_code == 403
    original = library()
    a, b, c, d = original
    states = [original]
    for label, targets in (("Weekdays", [a, b]), ("Specials", [b, c]), ("Evenings", [c, d])):
        response = menu_client.patch(url, json=merge_request([states[-1][t] for t in targets], label))
        assert response.status_code == 200
        states.append(library())
    prior = history()["undo"]
    assert [step["label"] for step in prior["steps"]] == ["Evenings", "Specials", "Weekdays"]
    assert all(step["created"] and len(step["items"]) == 2 for step in prior["steps"])
    other = rules_app.test_client()
    assert other.get(history_url).status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert other.get(history_url).status_code == 403
    assert other.get(history_url.replace("user-a", "user-b")).json == {}
    assert menu_client.post(prior["url"], json=dict(id=prior["id"], through="invalid")).status_code == 409
    assert library() == states[-1]
    result = apply(prior, 1).json
    assert library() == states[1]
    assert {row["id"]: row for row in result["exports"]} == {t: states[1][t] for t in (b, c, d)}
    assert apply(prior).status_code == 409
    split = history()
    assert [step["label"] for step in split["undo"]["steps"]] == ["Weekdays"]
    assert [step["label"] for step in split["redo"]["steps"]] == ["Specials", "Evenings"]
    assert apply(split["undo"]).status_code == 200
    assert library() == original and "undo" not in history()
    assert apply(history()["redo"], 2).status_code == 200
    assert library() == states[-1] and "redo" not in history()
    assert apply(history()["undo"]).status_code == 200
    assert library() == states[2]
    stale = history()["redo"]
    assert menu_client.patch(url, json=merge_request([states[2][d], states[2][a]], "New")).status_code == 200
    assert "redo" not in history() and apply(stale).status_code == 409
    assert apply(history()["undo"], 2).status_code == 200
    assert library() == original
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_rename_undo=[]) == before
        assert books.load_cookbooks() == books_before
        assert {path: path.read_bytes() for path in folder.glob("*.pdf")} == files


def test_bulk_rename_history_conflicts_roll_back_the_full_range(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for filename in ("A.pdf", "B.pdf", "C.pdf", "D.pdf", "E.pdf"):
            write_pdf(pdf.menu_pdf_storage_dir() / filename)
    url = "/api/menu-exports?viewer_user_id=user-a"
    history_url = "/api/menu-exports/rename-history?viewer_user_id=user-a"
    a, b, c, d, e = menu_client.get(url).json["exports"]
    a = rename_pdf(menu_client, a, "Original").json["export"]
    first = menu_client.patch(url, json=merge_request([a, b], "One")).json
    second = menu_client.patch(url, json=merge_request([c, d], "Two")).json
    assert rename_pdf(menu_client, e, "Original").status_code == 200
    history = menu_client.get(history_url).json
    snapshot = menu_client.get(url).json
    step = history["undo"]
    response = menu_client.post(step["url"], json=dict(id=step["id"], through=step["steps"][1]["id"]))
    assert response.status_code == 409 and "already exists" in response.json["error"]
    assert menu_client.get(url).json == snapshot and menu_client.get(history_url).json == history
    assert confirm_pdf(menu_client, first["exports"][0]).json["ok"]
    remaining = menu_client.get(history_url).json["undo"]
    assert remaining["id"] != step["id"]
    assert [batch["label"] for batch in remaining["steps"]] == ["Two"]
    assert menu_client.post(remaining["url"], json=dict(id=remaining["id"])).json["exports"] == [c, d]
    assert all(row not in menu_client.get(url).json["exports"] for row in second["exports"])


def test_undo_bulk_rename_restores_default_and_custom_names_privately(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        path = write_pdf(folder / "Lunch_export_0123456789ab_menu.pdf")
        menus.record_menu_pdf_generated("lunch", "Lunch specials", path)
        write_pdf(folder / "Winter_Supper_menu.pdf")
        write_pdf(folder / "Other.pdf")
    url = "/api/menu-exports?viewer_user_id=user-a"
    original = {row["name"]: row for row in menu_client.get(url).json["exports"]}
    custom = rename_pdf(menu_client, original["Other"], "Café brunch").json["export"]
    targets = [original["Lunch specials"], original["Winter Supper"], custom]
    before_library = menu_client.get(url).json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = menus.load_menu_store()
    response = menu_client.patch(url, json=merge_request(targets, "Spring"))
    undo = response.json["undo"]
    assert undo == menu_client.get(url).json["undo"]
    assert [item["name"] for item in undo["items"]] == [row["name"] for row in targets]
    payload = dict(id=undo["id"], items=[dict(name="Never use a client-supplied title")])
    other = rules_app.test_client()
    assert other.post(undo["url"], json=payload).status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert "undo" not in other.get(url).json
    assert other.post(undo["url"], json=payload).status_code == 403
    assert other.post(undo["url"].replace("user-a", "user-b"), json=payload).status_code == 409
    assert menu_client.post(undo["url"], json={}).status_code == 400
    result = menu_client.post(undo["url"], json=payload)
    assert result.status_code == 200 and result.cache_control.private and result.cache_control.no_store
    redo = result.json["redo"]
    assert result.json == dict(ok=True, exports=targets, redo=redo)
    assert menu_client.get(url).json == dict(before_library, redo=redo)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_rename_undo=[]) == before
    with closing(menu_client.get(targets[0]["download"])) as download:
        assert path.name in download.headers["Content-Disposition"]
    assert [item["name"] for item in redo["items"]] == ["Spring 01", "Spring 02", "Spring 03"]
    assert redo["id"] != undo["id"] and "redo-rename" in redo["url"]
    payload["id"] = redo["id"]
    assert menu_client.post(undo["url"], json=payload).status_code == 409
    assert other.post(redo["url"], json=payload).status_code == 403
    assert "redo" not in other.get(url).json
    assert menu_client.post(redo["url"], json={}).status_code == 400
    redone = menu_client.post(redo["url"], json=payload)
    assert redone.status_code == 200 and redone.cache_control.private and redone.cache_control.no_store
    assert redone.json["exports"] == response.json["exports"] and "redo" not in redone.json
    assert menu_client.post(redo["url"], json=payload).status_code == 409
    undo_again = redone.json["undo"]
    assert undo_again["id"] != undo["id"] and undo_again["items"] == undo["items"]
    assert menu_client.get(url).json["undo"] == undo_again
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_exports=before["pdf_exports"], pdf_rename_undo=[]) == before
    assert menu_client.post(undo_again["url"], json={"id": undo_again["id"]}).json["exports"] == targets


def test_redo_is_atomic_and_superseded_by_the_next_batch(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for filename in ("One.pdf", "Two.pdf", "Other.pdf"):
            write_pdf(pdf.menu_pdf_storage_dir() / filename)
    url = "/api/menu-exports?viewer_user_id=user-a"
    rows = {row["name"]: row for row in menu_client.get(url).json["exports"]}
    pair = [rows["Two"], rows["One"]]
    batch = menu_client.patch(url, json=merge_request(pair, "Weekend")).json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        # An undo saved before redo was added has no direction field.
        store = menus.load_menu_store()
        store["pdf_rename_undo"][0].pop("action")
        menus.save_menu_store(store)
    undo = menu_client.get(url).json["undo"]
    assert undo == batch["undo"]
    redo = menu_client.post(undo["url"], json={"id": undo["id"]}).json["redo"]

    def reapply():
        return menu_client.post(redo["url"], json={"id": redo["id"]})

    conflict = rename_pdf(menu_client, rows["Other"], "Weekend 02").json["export"]
    snapshot = menu_client.get(url).json
    assert snapshot["redo"] == redo and reapply().status_code == 409
    assert menu_client.get(url).json == snapshot
    assert rename_pdf(menu_client, conflict, "Separate").json["ok"]
    snapshot = menu_client.get(url).json
    with monkeypatch.context() as patch:
        def fail(store):
            raise OSError("Storage unavailable")
        patch.setattr(exports, "save_menu_store", fail)
        assert reapply().status_code == 503
    assert menu_client.get(url).json == snapshot
    new = menu_client.patch(url, json=merge_request(pair, "Evening")).json
    assert "redo" not in new and reapply().status_code == 409
    assert menu_client.get(url).json["undo"] == new["undo"]


def test_redo_cannot_overwrite_a_later_edit_or_deleted_pdf(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for filename in ("First.pdf", "Second.pdf"):
            write_pdf(pdf.menu_pdf_storage_dir() / filename)
    url = "/api/menu-exports?viewer_user_id=user-a"
    for edit in ("rename", "delete"):
        selection = menu_client.get(url).json["exports"]
        undo = menu_client.patch(url, json=merge_request(selection, "Dinner")).json["undo"]
        redo = menu_client.post(undo["url"], json={"id": undo["id"]}).json["redo"]
        if edit == "rename":
            assert rename_pdf(menu_client, selection[0], "Later edit").json["ok"]
        else:
            assert confirm_pdf(menu_client, selection[0]).json["ok"]
        assert menu_client.post(redo["url"], json={"id": redo["id"]}).status_code == 409
        result = menu_client.get(url).json
        assert "redo" not in result and selection[1] in result["exports"]


def test_undo_bulk_rename_is_atomic_when_files_change_or_names_are_taken(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        for filename in ("One.pdf", "Two.pdf", "Three.pdf"):
            write_pdf(folder / filename)
    url = "/api/menu-exports?viewer_user_id=user-a"
    rows = {row["name"]: row for row in menu_client.get(url).json["exports"]}
    prior = rename_pdf(menu_client, rows["One"], "Specials").json["export"]
    batch = menu_client.patch(url, json=merge_request([prior, rows["Two"]])).json
    undo = batch["undo"]

    def restore():
        return menu_client.post(undo["url"], json={"id": undo["id"]})

    unrelated = rename_pdf(menu_client, rows["Three"], "SPECIALS").json["export"]
    snapshot = menu_client.get(url).json
    assert snapshot["undo"] == undo and restore().status_code == 409
    assert menu_client.get(url).json == snapshot
    assert rename_pdf(menu_client, unrelated, "Unrelated").json["ok"]
    snapshot = menu_client.get(url).json
    with monkeypatch.context() as patch:
        def fail(store):
            raise OSError("Storage unavailable")
        patch.setattr(exports, "save_menu_store", fail)
        assert restore().status_code == 503
    assert menu_client.get(url).json == snapshot
    (folder / "Two.pdf").write_bytes((folder / "Two.pdf").read_bytes() + b"\n")
    assert "undo" not in menu_client.get(url).json
    assert menu_client.get("/api/menu-exports/rename-history?viewer_user_id=user-a").json == {"unavailable": True}
    assert restore().status_code == 409
    assert batch["exports"][0] in menu_client.get(url).json["exports"]


def test_edit_or_deletion_of_a_batch_member_invalidates_undo(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for filename in ("Lunch.pdf", "Brunch.pdf"):
            write_pdf(pdf.menu_pdf_storage_dir() / filename)
    url = "/api/menu-exports?viewer_user_id=user-a"
    for edit in ("rename", "delete"):
        selection = menu_client.get(url).json["exports"]
        batch = menu_client.patch(url, json=merge_request(selection, edit)).json
        row, other = batch["exports"]
        undo = batch["undo"]
        if edit == "rename":
            assert rename_pdf(menu_client, row, "Later change").json["ok"]
        else:
            assert confirm_pdf(menu_client, row).json["ok"]
        assert menu_client.post(undo["url"], json={"id": undo["id"]}).status_code == 409
        result = menu_client.get(url).json
        assert "undo" not in result and other in result["exports"]


def test_bulk_rename_rejects_entire_invalid_selection(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        for name in ("One.pdf", "Two.pdf", "Reserved 02.pdf", "Other.pdf"):
            write_pdf(folder / name)
    url = "/api/menu-exports?viewer_user_id=user-a"
    library = {row["filename"]: row for row in menu_client.get(url).json["exports"]}
    targets = [library["Two.pdf"], library["One.pdf"]]
    rename_pdf(menu_client, library["Other.pdf"], "Taken 02")
    before = menu_client.get(url).json
    payload = merge_request(targets, "Dinner")
    other = rules_app.test_client()
    assert other.patch(url, json=payload).status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert other.patch(url, json=payload).status_code == 403
    assert menu_client.patch("/api/menu-exports", json=payload).status_code == 403
    for selection in ([], targets[:1], [targets[0]] * 2, [targets[0], {}]):
        assert menu_client.patch(url, json=dict(payload, sources=selection)).status_code == 400
    for start in (0, -1, 1.5, True, None, "1", 1000000):
        assert menu_client.patch(url, json=dict(payload, start=start)).status_code == 400
    for name in ("", ".pdf", "x" * 98, "../bad"):
        assert menu_client.patch(url, json=dict(payload, name=name)).status_code == 400
    for name in ("reserved", "TAKEN"):
        response = menu_client.patch(url, json=dict(payload, name=name))
        assert response.status_code == 409 and "02.pdf" in response.json["error"]
    for changed, code in ((dict(revision="old"), 409), (dict(id="missing"), 404)):
        sources = [targets[0], dict(targets[1], **changed)]
        assert menu_client.patch(url, json=merge_request(sources)).status_code == code
    assert menu_client.get(url).json == before
    writes = []
    def fail(store):
        writes.append(store["pdf_exports"])
        raise OSError("Storage unavailable")
    monkeypatch.setattr(exports, "save_menu_store", fail)
    assert menu_client.patch(url, json=payload).status_code == 503
    assert len(writes) == 1 and len(writes[0]) == 3
    assert menu_client.get(url).json == before


def test_rename_export_is_independent_of_menu_and_history(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        target = write_pdf(folder / "Lunch_01.pdf", "green")
        other = write_pdf(folder / "Lunch_02.pdf", "red")
        original = target.read_bytes()
        for path in (target, other):
            menus.record_menu_pdf_generated("lunch", "Summer lunch", path)
        before = menus.load_menu_store()
        cookbooks = books.load_cookbooks()
    row, sibling = sorted(menu_client.get("/api/menu-exports").json["exports"], key=lambda r: r["filename"])
    response = rename_pdf(menu_client, row, "  Cafe\u0301 special.PDF  ")
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    renamed = response.json["export"]
    assert renamed["revision"] != row["revision"]
    assert renamed == dict(row, name="Café special", filename="Café special.pdf", revision=renamed["revision"])
    assert sorted(menu_client.get("/api/menu-exports").json["exports"], key=lambda r: r["filename"]) == [renamed, sibling]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_exports=before["pdf_exports"]) == before
        assert books.load_cookbooks() == cookbooks
        assert target.read_bytes() == original
    assert rename_pdf(menu_client, row, "Stale edit").status_code == 409
    assert confirm_pdf(menu_client, row).status_code == 409
    assert rename_pdf(menu_client, sibling, "CAFÉ SPECIAL").status_code == 409
    assert menu_client.post("/api/menu-exports?viewer_user_id=user-a",
                            json=merge_request([renamed, sibling], "Café special")).status_code == 409
    remove_lunch(menu_client)
    assert dict(renamed, linked=False) in menu_client.get("/api/menu-exports").json["exports"]
    for url in [row["download"], row["href"]]:
        with closing(menu_client.get(url)) as response:
            assert "Caf%C3%A9%20special.pdf" in response.headers["Content-Disposition"]
            assert response.data == original
    assert menu_client.get(row["preview"]).json["preview"]["pages"] == 2
    again = rename_pdf(menu_client, renamed, "Archived special").json["export"]
    assert again in menu_client.get("/api/menu-exports").json["exports"]
    assert confirm_pdf(menu_client, again).json["ok"]
    assert not target.exists() and other.exists()


def test_rename_export_requires_valid_name_current_account_and_file(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Winter_Supper_menu.pdf")
        write_pdf(path.parent / "Evening.pdf")
    row = next(r for r in menu_client.get("/api/menu-exports").json["exports"] if r["name"] == "Winter Supper")
    other = rules_app.test_client()
    assert rename_pdf(other, row, "Private").status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert rename_pdf(other, row, "Private").status_code == 403
    assert menu_client.patch(row["rename"], json=dict(name="Missing revision")).status_code == 400
    for bad in ("", ".pdf", "x" * 101, "A/B", "..\\evil", "NUL", "line\nbreak", None, []):
        assert rename_pdf(menu_client, row, bad).status_code == 400
    assert rename_pdf(menu_client, row, "evening").status_code == 409
    with monkeypatch.context() as patch:
        def fail(store):
            raise OSError("Storage unavailable")
        patch.setattr(exports, "save_menu_store", fail)
        assert rename_pdf(menu_client, row, "New name").status_code == 503
    assert row in menu_client.get("/api/menu-exports").json["exports"]
    updated = rename_pdf(menu_client, row, "New name").json["export"]
    assert updated in menu_client.get("/api/menu-exports").json["exports"]
    path.unlink()
    assert rename_pdf(menu_client, updated, "Missing").status_code == 404


def test_rename_cloud_export_keeps_storage_key(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = write_pdf(pdf.menu_pdf_storage_dir() / "Lunch.pdf")
        data = path.read_bytes()
        log = menus.record_menu_pdf_generated("lunch", "Summer lunch", path)
        menus.update_menu_pdf_log(log["id"], cloudflare_pdf_path="menu-pdfs/Lunch.pdf", status="uploaded")
        path.unlink()
    monkeypatch.setattr(exports.r2, "read_pdf_object_bytes",
                        lambda key, max_bytes: dict(ok=key == "menu-pdfs/Lunch.pdf", bytes=data))
    row, = menu_client.get("/api/menu-exports").json["exports"]
    renamed = rename_pdf(menu_client, row, "Patio").json["export"]
    remove_lunch(menu_client)
    assert menu_client.get("/api/menu-exports").json["exports"] == [dict(renamed, linked=False)]
    result = menu_client.get(row["download"])
    assert result.data == data and "filename=Patio.pdf" in result.headers["Content-Disposition"]


def test_saved_merge_is_independent_and_private(menu_client, rules_app, monkeypatch):
    from pypdf import PdfReader

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        local = write_pdf(folder / "Lunch.pdf", "green")
        menus.record_menu_pdf_generated("lunch", "Lunch", local)
        remote = write_pdf(folder / "Remote.pdf", "blue")
        contents = remote.read_bytes()
        log = menus.record_menu_pdf_generated("lunch", "Remote", remote)
        menus.update_menu_pdf_log(log["id"], cloudflare_pdf_path="menu-pdfs/Remote.pdf", status="uploaded")
        remote.unlink()
        before = menus.load_menu_store()
    monkeypatch.setattr(exports.r2, "read_pdf_object_bytes",
                        lambda key, max_bytes: dict(ok=key == "menu-pdfs/Remote.pdf", bytes=contents))
    originals = menu_client.get("/api/menu-exports").json["exports"]
    url = "/api/menu-exports?viewer_user_id=user-a"
    result = menu_client.post(url, json=merge_request(originals, "  Café dinner.PDF  "))
    assert result.status_code == 201 and result.cache_control.private and result.cache_control.no_store
    saved = result.json["export"]
    assert saved["filename"] == "Café dinner.pdf" and saved["name"] == "Café dinner"
    assert not saved["linked"] and not saved["uploaded"] and result.json["pages"] == 4
    assert saved in menu_client.get("/api/menu-exports").json["exports"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        assert dict(store, pdf_exports=before["pdf_exports"]) == before
    data = menu_client.get(saved["download"]).data
    assert PdfReader(BytesIO(data)).metadata.title == saved["name"]
    assert menu_client.post(url, json=merge_request(originals, "CAFÉ DINNER")).status_code == 409
    other = rules_app.test_client()
    assert other.post(url, json=merge_request(originals)).status_code == 401
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    assert other.post(url, json=merge_request(originals)).status_code == 403
    assert other.post("/api/menu-exports?viewer_user_id=user-b", json=merge_request(originals)).status_code == 409
    assert other.get(saved["href"]).status_code == 404
    remove_lunch(menu_client)
    assert confirm_pdf(menu_client, next(row for row in originals if not row["uploaded"])).json["ok"]
    assert menu_client.get(saved["preview"]).json["preview"]["pages"] == 4
    renamed = rename_pdf(menu_client, saved, "Weekend dinner").json["export"]
    assert renamed["filename"] == "Weekend dinner.pdf" and not renamed["linked"]
    assert renamed in menu_client.get("/api/menu-exports").json["exports"]
    with closing(menu_client.get(saved["href"])) as response:
        assert response.data == data
    assert confirm_pdf(menu_client, renamed).json["ok"]
    assert menu_client.get(saved["href"]).status_code == 404


def test_save_merge_rejects_invalid_input_and_rolls_back(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        for name in ("Lunch.pdf", "Dinner.pdf"):
            write_pdf(folder / name)
        before = menus.load_menu_store()
    rows = menu_client.get("/api/menu-exports").json["exports"]
    url = "/api/menu-exports?viewer_user_id=user-a"
    for name in (None, "", ".pdf", "../escape", r"..\escape", "CON", "invalid:name", "x" * 101):
        assert menu_client.post(url, json=merge_request(rows, name)).status_code == 400
    for selection in ([], rows[:1], [rows[0], rows[0]]):
        assert menu_client.post(url, json=merge_request(selection)).status_code == 400
    assert menu_client.post(url, json=merge_request(rows, "lunch")).status_code == 409
    changed = [dict(rows[0], revision="old"), rows[1]]
    assert menu_client.post(url, json=merge_request(changed)).status_code == 409
    with monkeypatch.context() as small:
        small.setattr(exports, "MAX_MERGE_BYTES", rows[0]["size"] + 1)
        assert menu_client.post(url, json=merge_request(rows)).status_code == 400

    def fail_write(store):
        raise OSError("out of space")

    monkeypatch.setattr(exports, "save_menu_store", fail_write)
    assert menu_client.post(url, json=merge_request(rows)).status_code == 503
    assert sorted(path.name for path in folder.iterdir()) == ["Dinner.pdf", "Lunch.pdf"]
    assert menu_client.get("/api/menu-exports").json["exports"] == rows
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert menus.load_menu_store() == before


def test_save_merge_checks_sources_again_before_publishing(menu_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        first = write_pdf(folder / "One.pdf")
        second = write_pdf(folder / "Two.pdf")
    rows = menu_client.get("/api/menu-exports").json["exports"]
    url = "/api/menu-exports?viewer_user_id=user-a"
    merge = exports._merge_document

    def change_during_merge(*args):
        document = merge(*args)
        second.write_bytes(b"%PDF-broken")
        return document

    with monkeypatch.context() as changed:
        changed.setattr(exports, "_merge_document", change_during_merge)
        assert menu_client.post(url, json=merge_request(rows)).status_code == 409
    rows = menu_client.get("/api/menu-exports").json["exports"]
    assert menu_client.post(url, json=merge_request(rows)).status_code == 400
    assert set(folder.iterdir()) == {first, second}
    assert menu_client.get("/api/menu-exports").json["exports"] == rows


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


def rendered_pages(content):
    import pypdfium2 as pdfium

    with closing(pdfium.PdfDocument(content)) as document:
        result = []
        for page in document:
            with closing(page), closing(page.render()) as bitmap:
                result.append((page.get_size(), bitmap.to_pil().tobytes()))
        return result


def test_rename_export_in_browser(menu_client, rules_app, tmp_path):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        originals = {}
        for title, color in (("Evening Specials", "red"), ("Garden Brunch", "green"),
                             ("Summer Lunch", "yellow"), ("Winter Supper", "blue")):
            stem = title.replace(" ", "_").removesuffix("_Specials")
            path = write_pdf(folder / (stem + "_menu.pdf"), color)
            menus.record_menu_pdf_generated("lunch", title, path)
            originals[path] = path.read_bytes()
        before = menus.load_menu_store()
    archive = tmp_path / "renamed.zip"
    numbered = tmp_path / "numbered.zip"
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_exports_rename.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "name": cookie.key, "value": cookie.value, "screens": os.environ.get("EXPORT_PDF_QA"),
        "archive": str(archive), "numbered": str(numbered),
    })
    assert result["errors"] == []
    with ZipFile(archive) as files:
        assert files.namelist() == ["Weekend Dinner.pdf", "Garden_Brunch_menu.pdf"]
        assert files.read("Weekend Dinner.pdf") == originals[folder / "Evening_menu.pdf"]
    with ZipFile(numbered) as files:
        assert len(files.namelist()) == 3
        for i, stem in enumerate(("Garden_Brunch", "Summer_Lunch", "Winter_Supper"), start=7):
            assert files.read(f"Weekend Menus {i:02d}.pdf") == originals[folder / f"{stem}_menu.pdf"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_exports=before["pdf_exports"], pdf_rename_undo=[]) == before
        assert all(path.read_bytes() == data for path, data in originals.items())


def test_save_merged_export_in_browser(menu_client, rules_app):
    from pypdf import PdfReader

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = pdf.menu_pdf_storage_dir()
        first = write_pdf(folder / "Evening_menu.pdf", "red")
        menus.record_menu_pdf_generated("lunch", "Evening Specials", first)
        second = write_pdf(folder / "Garden_Brunch_menu.pdf", "green")
        third = write_pdf(folder / "Winter_Supper_menu.pdf", "blue")
        originals = {path: path.read_bytes() for path in (first, second, third)}
        before = menus.load_menu_store()
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_exports_save.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "name": cookie.key, "value": cookie.value, "screens": os.environ.get("EXPORT_PDF_QA"),
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert dict(menus.load_menu_store(), pdf_exports=before["pdf_exports"]) == before
        assert all(path.read_bytes() == data for path, data in originals.items())
        merged = (folder / "Weekend Menus.pdf").read_bytes()
    assert PdfReader(BytesIO(merged)).metadata.title == "Weekend Menus"
    assert rendered_pages(merged) == [
        page for path in (second, first, third) for page in rendered_pages(originals[path])
    ]


def test_bulk_export_actions_in_browser(menu_client, rules_app, tmp_path):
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
    assert rendered_pages(merged.read_bytes()) == [page for name in order for page in rendered_pages(expected[name])]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        after = menus.load_menu_store()
        assert after == dict(before, pdf_logs=[log for log in before["pdf_logs"] if log["id"] == "l1"])
        assert not list(folder.glob("*.pdf"))
    assert menu_client.get("/api/menu-history?menu_id=lunch").status_code == 200
    assert menu_client.get("/api/menu-history?menu_id=supper").status_code == 200
