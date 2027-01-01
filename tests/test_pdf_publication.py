import os
from pathlib import Path

import pytest
from flask import session
from browser_queue import browser_scenario
from PushShoppingList.services import pdf_publication_service as publication
import test_pdf_health as checks
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_preview_quick_edit import run_quick_edit

from test_pdf_health import (URL, LIBRARY, BASE, BAD, GOOD, RECIPE, damaged, isolate, library, rules_app,
                            row_for, r2, edit, health, mock_cloud, public_stub, extract)

ENDPOINT = "/pdfs/publication"


def post(client, **body):
    csrf = client.get(LIBRARY).json["csrf"]
    return client.post(ENDPOINT, json=body, headers={"X-CSRF-Token": csrf})


@pytest.fixture(autouse=True)
def configured(isolate, monkeypatch):
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)


def test_publish_repair_reopen(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    first = post(library, url=URL)
    assert first.status_code == 200, first.json
    assert first.json["public_url"].startswith(BASE + "/recipe-pdfs/")
    assert damaged.read_bytes() == GOOD
    assert row_for(library)["cloud_state"] == "synced"
    second = post(library, url=URL)
    assert second.json["cached"], second.json
    assert second.json["public_url"] == first.json["public_url"] and cloud["uploads"] == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert publication.verified_preview_link(checks.USER, URL) == first.json["public_url"]
        assert not publication.verified_preview_link({"user_id": "user-b"}, URL)
        saved = edit.load_recipe_output_metadata(URL)
        edit.save_recipe_output(URL, {**saved, "ingredients": ["something else"]})
        assert not publication.verified_preview_link(checks.USER, URL)


def test_link_metadata_preserves_authored_ingredients(damaged, library, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output_metadata(URL)
        monkeypatch.setattr(edit, "load_recipe_output", lambda url: {**original, "ingredients": ["editor-only row"]})
        meta = {"public_url": BASE + "/recipe-pdfs/test.pdf", "object_key": "recipe-pdfs/test.pdf"}
        assert edit.save_recipe_pdf_storage_metadata(URL, meta, damaged, health.GENERATED)["ok"]
        assert edit.recipe_pdf_revision(edit.load_recipe_output_metadata(URL)) == edit.recipe_pdf_revision(original)


def test_concurrent_edit_cannot_be_marked_published(damaged, library, rules_app, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    upload = publication.repairs.upload

    def edit_after_upload(*args, **kwargs):
        result = upload(*args, **kwargs)
        saved = edit.load_recipe_output_metadata(URL)
        edit.save_recipe_output(URL, {**saved, "description": "A newer edit"})
        return result

    monkeypatch.setattr(publication.repairs, "upload", edit_after_upload)
    response = post(library, url=URL)
    assert response.status_code == 409 and "recipe changed" in response.json["error"]
    assert row_for(library)["cloud_state"] == "failed"


def test_pdf_settings_are_guarded_and_consent_is_per_recipe(damaged, library, rules_app, monkeypatch):
    from PushShoppingList.services import recipe_pdf_settings as settings
    from PushShoppingList.services.recipe_preview_service import preview_options
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved.update(recipe_notes=["Private note"], rating=2, favorite=True)
        edit.save_recipe_output(URL, saved)
        revision = settings.revision(saved)
    headers = {"X-CSRF-Token": library.get(LIBRARY).json["csrf"], "X-Viewer-User-Id": "user-a"}
    options = preview_options({"print_notes": True, "text_size": "larger", "scale": 2})
    body = dict(revision=revision, options=options, ingredient_option_selections={},
                approved=["print_notes", "show_favorites_rating"])

    def save(data, auth=headers):
        return library.post(ENDPOINT + "/settings", json={"url":URL, "settings":data}, headers=auth)

    assert save(body, {}).status_code == 403
    assert save(body, {**headers, "X-Viewer-User-Id":"user-b"}).status_code == 403
    assert post(library, url=URL, settings=body).status_code == 400
    for changes in ({"approved":[]}, {"approved":["print_notes"]}, {"recipe":{"description":"draft"}},
                    {"options":{**options, "scale":False}}, {"options":{**options, "print_notes":"yes"}},
                    {"options":{**options, "url":URL}}, {"options":{**options, "nutrition_mode":[]}},
                    {"options":{**options, "print_substitutes":"yes"}}):
        assert save({**body, **changes}).status_code == 400
    assert save({**body, "ingredient_option_selections":{"fake":"bad"}}).status_code == 409
    assert not cloud["uploads"] and damaged.read_bytes() == BAD
    published = save(body)
    assert published.status_code == 200, published.json
    assert save(body).status_code == 409  # a second tab still holds the pre-approval revision
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current = edit.load_recipe_output_metadata(URL)
        assert settings.saved_settings(current)["options"] == options
        legacy = {**current[settings.FIELD], "options":dict(options)}
        assert legacy["options"].pop("print_substitutes") is False
        assert settings.saved_settings({**current, settings.FIELD:legacy})["options"] == options
        assert "print_substitutes" not in legacy["options"]
        assert settings.saved_settings({**current, "source_url":"https://different.example"}) is None
        assert edit.recipe_edit_revision(current) == edit.recipe_edit_revision(saved)
        rev = edit.generated_pdf_content_revision(current)
        for key, value in (("recipe_notes", ["Updated"]), ("favorite", False), ("rating", 5)):
            assert rev != edit.generated_pdf_content_revision({**current, key:value})
        body.update(revision=settings.revision(current), approved=[])
        session["user_id"] = "user-b"
        assert settings.saved_settings(current) is None
    assert save(body).json["reused"] and cloud["uploads"] == 1
    body["options"] = {**options, "print_notes":False, "show_favorites_rating":False}
    assert not save(body).json["reused"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current = edit.load_recipe_output_metadata(URL)
        assert settings.saved_settings(current)["options"] == body["options"]
        edit.save_recipe_output(URL, {**current, "rating":5, "recipe_notes":["Do not share"]})
        assert publication.verified_preview_link(checks.USER, URL) == published.json["public_url"]
        body.update(revision=settings.revision(current), options=options)
    assert save(body).status_code == 400  # re-enabling personal fields requires approval again


def test_five_opens_are_read_only_even_after_a_non_printed_edit(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    link = post(library, url=URL).json["public_url"]
    row = row_for(library)
    headers = {"X-CSRF-Token": library.get(LIBRARY).json["csrf"], "X-Viewer-User-Id": "user-a"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        edit.save_recipe_output(URL, {**saved, "recipe_notes": ["For me only"], "favorite": True,
                                     "_editor_version": "new", "updated_at": "later"})
        files = [damaged, edit.recipe_output_json_path(URL, output_folder=edit.OUTPUT_FOLDER),
                 health.cache_path(checks.USER), publication.trash.root(checks.USER) / "publication" / (row["id"] + ".json")]

    def snapshot():
        return [(path.stat().st_mtime_ns, path.read_bytes()) for path in files]

    def unexpected(*args, **kwargs):
        pytest.fail("Reading the saved PDF should not publish, scan, write, render or reverify")

    before = snapshot()
    for module, names in [
        (publication, ["publish", "atomic_write_json"]), (publication.library, ["documents"]),
        (health, ["check", "cloud_check", "inspect_file", "remember"]),
        (publication.repairs, ["render", "verify_public"]), (edit, ["save_recipe_output", "recipe_output_index"]),
        (r2, ["head_pdf_object", "read_pdf_object_bytes", "upload_pdf"]),
    ]:
        for name in names:
            monkeypatch.setattr(module, name, unexpected)
    for i in range(5):
        body = {"url": URL, "id": row["id"]} if i % 2 else {"url": URL}
        response = library.post(ENDPOINT + "/link", json=body, headers=headers)
        assert response.cache_control.no_store
        assert response.json == {"ok": True, "reused": True, "public_url": link}
    # A second tab may already have completed a publication after a lookup miss.
    assert library.post(ENDPOINT, json={"url": URL}, headers=headers).json["reused"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert publication.background(URL)["reused"]
        assert publication.existing_link(checks.USER, URL)["public_url"] == link
    assert before == snapshot() and cloud["uploads"] == 1


def test_lookup_requires_current_account_and_document(damaged, library, rules_app, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    link = post(library, url=URL).json["public_url"]
    headers = {"X-CSRF-Token": library.get(LIBRARY).json["csrf"], "X-Viewer-User-Id": "user-a"}
    endpoint = ENDPOINT + "/link"
    assert library.post(endpoint, json={"url": URL}).status_code == 403
    assert library.post(endpoint, json={"url": URL}, headers={**headers, "X-Viewer-User-Id": "user-b"}).status_code == 403
    assert library.post(endpoint, json={"url": URL, "action": "verify"}, headers=headers).status_code == 400
    assert rules_app.test_client().post(endpoint, json={"url": URL}, headers={**headers, "Accept": "application/json"}).status_code == 401

    def lookup(**kwargs):
        response = library.post(endpoint, json={"url": URL, **kwargs}, headers=headers)
        assert response.status_code == 200
        return response.json["public_url"]

    assert lookup() == link and not lookup(id="another-document")
    key = row_for(library)["id"]
    for field in ("trash", "pending_cloud_trash"):
        with monkeypatch.context() as scoped:
            scoped.setattr(publication.trash, "load", lambda user: {"trash": {}, field: {key: {}}})
            assert not lookup()
    for status in ("missing", "invalid", "denied", "corrupted"):
        with monkeypatch.context() as scoped:
            history = health.history(checks.USER)
            history["documents"][key]["checks"]["public"]["status"] = status
            scoped.setattr(health, "history", lambda user: history)
            assert not lookup()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
    for changes in ({"generated_pdf_private": True}, {"generated_pdf_detached": True},
                    {"generated_cloudflare_pdf_url": "https://another.example.com/not-mine.pdf"}):
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            edit.save_recipe_output(URL, {**saved, **changes})
        assert not lookup()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, {**saved, "ingredients": ["chopped fresh lemons"]})
    assert library.post(endpoint, json={"url":URL}, headers=headers).json == {
        "ok":True, "reused":True, "outdated":True, "public_url":link}


@pytest.mark.parametrize("visible,rating,favorite,needs_update", [
    (True, 0, True, True), (True, 2, False, True), (True, 0, False, True),
    (True, 2, True, False), (False, 0, False, False),
])
def test_outline_refresh_only_for_affected_publications(
        damaged, library, rules_app, monkeypatch, visible, rating, favorite, needs_update):
    from PushShoppingList.services import recipe_pdf_settings as settings
    from PushShoppingList.services.recipe_preview_service import preview_options

    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved.update(favorite=favorite, rating=rating)
        saved[settings.FIELD] = settings.validate_save(saved, saved, {
            "revision": settings.revision(saved), "ingredient_option_selections": {},
            "options": preview_options({"show_favorites_rating": visible}),
            "approved": ["show_favorites_rating"] if visible else [],
        })
        edit.save_recipe_output(URL, saved)

    # Simulate the publication fingerprint stored before empty indicators were printed.
    fields = settings.print_fields
    with monkeypatch.context() as legacy:
        legacy.setattr(settings, "print_fields", lambda value: {
            key: digest for key, digest in fields(value).items() if key != "PDF layout"
        })
        link = post(library, url=URL).json["public_url"]

    renders = []
    def render(pdf, saved, destination):
        renders.append(pdf["recipe_url"])
        destination.write_bytes(GOOD)

    monkeypatch.setattr(publication.repairs, "render", render)
    assert row_for(library)["cloud_state"] == ("outdated" if needs_update else "synced")
    assert not renders
    assert post(library, url=URL).json["public_url"] == link
    assert post(library, url=URL).json["reused"]
    assert renders == ([URL] if needs_update else [])


@pytest.mark.parametrize("combined,bundle", [(True, True), (True, False), (False, True), (False, False)])
def test_combined_layout_refresh_preserves_link_and_reuses_new_copy(
        damaged, library, rules_app, monkeypatch, combined, bundle):
    from PushShoppingList.services import recipe_pdf_settings as settings
    from PushShoppingList.services.recipe_preview_service import preview_options

    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved[settings.FIELD] = settings.validate_save(saved, saved, {
            "revision": settings.revision(saved), "ingredient_option_selections": {}, "approved": [],
            "options": preview_options({"combine_ingredients": combined, "print_bundle_info": bundle,
                                        "show_favorites_rating": False}),
        })
        edit.save_recipe_output(URL, saved)

    def status():
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            return publication.preview_status(checks.USER, URL, edit.load_recipe_output_metadata(URL))

    fields = settings.print_fields
    with monkeypatch.context() as legacy:
        legacy.setattr(settings, "print_fields", lambda value: {
            key: digest for key, digest in fields(value).items() if key != "Combined ingredient layout"
        })
        link = post(library, url=URL).json["public_url"]
        assert status()["status"] == "current"

    affected = combined and bundle
    assert status()["status"] == ("outdated" if affected else "current")
    assert status()["reasons"] == (["Combined ingredient layout updated"] if affected else [])
    assert row_for(library)["cloud_state"] == ("outdated" if affected else "synced")
    assert cloud["uploads"] == 1
    if affected:
        updated = one_page_text_pdf("Lemon Parmesan Orzo. Fresh lemons. Boil water. Combined totals.")
        monkeypatch.setattr(publication.repairs, "render", lambda pdf, saved, path: path.write_bytes(updated))
        with monkeypatch.context() as denied:
            denied.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok": False, "code": "upload_denied"})
            assert post(library, url=URL).status_code == 409
        assert cloud["data"] == damaged.read_bytes() == GOOD
        assert status()["public_url"] == link
        assert post(library, url=URL).json["public_url"] == link
        assert cloud["data"] == updated
    assert status()["status"] == "current"
    assert post(library, url=URL).json["reused"]
    assert cloud["uploads"] == 1 + int(affected)


def test_layout_update_renders_once_then_reuses(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    link = post(library, url=URL).json["public_url"]
    monkeypatch.setattr(publication, "LAYOUT", publication.LAYOUT + 1)
    renders = []

    def render(pdf, saved, destination):
        renders.append(pdf["recipe_url"])
        destination.write_bytes(GOOD)

    monkeypatch.setattr(publication.repairs, "render", render)
    assert row_for(library)["cloud_state"] == "outdated"
    assert post(library, url=URL).json["public_url"] == link
    assert post(library, url=URL).json["reused"]
    assert renders == [URL] and cloud["uploads"] == 1


def test_health_check_invalidates_disappeared_link_and_recovers_without_rendering(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, None)
    link = post(library, url=URL).json["public_url"]
    row = row_for(library)
    stamp = damaged.stat().st_mtime_ns
    monkeypatch.setattr(publication.repairs, "render", lambda *args: pytest.fail("Local PDF is still current"))
    cloud["data"] = None
    with monkeypatch.context() as offline:
        public_stub(offline, 404, lambda: b"")
        assert checks.scan(library, row)["checks"]["public"]["status"] == "missing"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not publication.verified_preview_link(checks.USER, URL)
    assert post(library, url=URL).json["public_url"] == link
    assert post(library, url=URL).json["reused"]
    assert cloud["uploads"] == 2 and damaged.stat().st_mtime_ns == stamp
    # The explicit library verification action must still check the remote copy.
    assert not post(library, id=row["id"], action="verify").json["reused"]
    assert cloud["uploads"] == 2


def test_two_tabs_cannot_publish_twice(damaged, library, rules_app, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    entered, release = Event(), Event()
    original = publication.publish

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(publication, "publish", pause)
    headers = {"X-CSRF-Token": library.get(LIBRARY).json["csrf"]}
    other = rules_app.test_client()
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    other.set_cookie(cookie.key, cookie.value)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(other.post, ENDPOINT, json={"url": URL}, headers=headers)
        try:
            assert entered.wait(10)
            assert library.post(ENDPOINT, json={"url": URL}, headers=headers).status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 200
    assert library.post(ENDPOINT, json={"url": URL}, headers=headers).json["reused"]
    assert cloud["uploads"] == 1


MENU_URL = "https://menu.example.com/Menu.html?menu_item=menu-item-1-Papa_Potato_a_la_huancaina"
MENU_STUB = {"source_url": MENU_URL, "recipe_title": "Papas a la Huancaína",
             "menu_item_name": "Papas a la Huancaína", "recipe_status": "stub",
             "ingredients": [], "instructions": []}
MENU_TEXT = f"""AI-Inferred Papa a la Huancaina
Source: {MENU_URL.replace('.com', ' .com')}
Recipe Amount: 4 servings
Restaurant / Menu Source
MENU ITEM NAME Papa Potato a la Huancaina
Ingredients
AMOUNT INGREDIENT PREP
4 potatoes peeled
1 cup cream
Instructions
1. Boil the potatoes in salted water for 10 minutes.
2. Serve with the prepared sauce."""


@pytest.mark.parametrize("text", [
    MENU_TEXT.replace("menu-item-1-", "menu-item-2-"),
    MENU_TEXT.replace("menu.example", "another.example"),
    MENU_TEXT.replace("NAME Papa", "NAME Other"),
    MENU_TEXT.replace("AI-Inferred Papa", "AI-Inferred Other"),
    MENU_TEXT.replace("Instructions", "Missing"),
    MENU_TEXT.replace("4 potatoes", "no potatoes").replace("1 cup", "one cup"),
    MENU_TEXT + "\nPrivate notes: do not publish",
    MENU_TEXT + "\nERR_FILE_NOT_FOUND",
])
def test_menu_stub_rejects_unrelated_or_incomplete_export(tmp_path, text):
    path = tmp_path / "old.pdf"
    path.write_bytes(one_page_text_pdf(text))
    assert not extract.validate_generated_recipe_pdf(
        path, MENU_STUB, require_recipe_evidence=True, allow_menu_archive=True)["ok"]


def test_open_menu_export_publishes_once_without_prompt(library, rules_app, monkeypatch):
    data = one_page_text_pdf(MENU_TEXT)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(edit.recipe_pdf_path(MENU_URL, health.GENERATED))
        path.write_bytes(data)
        edit.save_recipe_output(MENU_URL, {**MENU_STUB, "generated_pdf_path": str(path)})
        assert not publication.background(MENU_URL)["ok"]
        assert not extract.validate_generated_recipe_pdf(path, MENU_STUB, require_recipe_evidence=True)["ok"]
    item = row_for(library, MENU_STUB["recipe_title"])["id"]
    proposal = post(library, id=item, action="review").json["confirmation"]
    assert proposal["existing_export"] and proposal["new_public"]
    assert all(item["id"] != proposal["id"] for item in post(library, plan="missing").json["items"])
    payload = {"id": proposal["id"], "approval": proposal["approval"]}
    path.write_bytes(one_page_text_pdf(MENU_TEXT.replace("10 minutes", "20 minutes")))
    assert post(library, **payload).status_code == 409
    path.write_bytes(data)
    uploads = []

    def upload(file, **kwargs):
        assert not kwargs["overwrite"] and Path(file).read_bytes() == data
        uploads.append(kwargs["object_key"])
        return {"ok": True, "verified": True, "etag": "published"}

    monkeypatch.setattr(r2, "head_pdf_object", lambda key: {
        "ok": True, "exists": bool(uploads), "etag": "published", "size_bytes": len(data)})
    monkeypatch.setattr(r2, "upload_pdf", upload)
    monkeypatch.setattr(r2, "read_pdf_object_bytes", lambda *a, **kw: {"ok": True, "bytes": data})
    public_stub(monkeypatch, 200, lambda: data)
    first = post(library, id=item)
    assert first.status_code == 200, first.json
    assert "confirmation" not in first.json and first.json["public_url"].startswith(BASE)
    again = post(library, url=MENU_URL)
    assert again.json["cached"] and again.json["public_url"] == first.json["public_url"]
    assert len(uploads) == 1 and path.read_bytes() == data
    assert row_for(library, MENU_STUB["recipe_title"])["cloud_state"] == "synced"


@pytest.mark.parametrize(("code", "message"), [
    ("conditional_upload_unsupported", "updated Cloudflare client"),
    ("upload_denied", "denied write access"),
    ("overwrite_precondition_failed", "cloud PDF changed"),
    ("upload_outcome_unknown", "did not confirm"),
    ("upload_verification_failed", "verification failed"),
])
def test_publication_reports_safe_failure_reason(damaged, library, rules_app, monkeypatch, code, message):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **k: {"ok": False, "code": code, "error": "sensitive-sdk-error"})
    result = post(library, url=URL)
    assert result.status_code == 409 and message in result.json["error"]
    report = library.get("/pdfs/diagnostics").get_data(as_text=True)
    assert message in report and "sensitive-sdk-error" not in report + result.get_data(as_text=True)
    assert cloud["data"] == BAD and damaged.read_bytes() == GOOD


def test_repair_clears_failed_publication_without_another_upload(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with monkeypatch.context() as denied:
        denied.setattr(r2, "head_pdf_object", lambda key: {"ok": False, "code": "access_denied"})
        assert post(library, url=URL).status_code == 409
    row = row_for(library)
    assert row["cloud_state"] == "failed"
    assert "denied access" in str(library.get("/pdfs/diagnostics").json)
    assert damaged.read_bytes() == GOOD and cloud["data"] == BAD
    assert checks.scan(library, row)["steps"] == ["upload"]
    repaired = checks.apply(library, checks.preview(library, row))
    assert repaired["repair"]["outcome"] == "successful"
    final = row_for(library)
    assert final["cloud_state"] == "synced" and final["id"] == row["id"]
    assert final["public_url"] == row["public_url"] and final["health"]["status"] == "healthy"
    monkeypatch.setattr(extract, "write_recipe_page_pdf", lambda *a, **k: pytest.fail("unexpected reprint"))
    assert post(library, id=row["id"]).json["cached"] and cloud["uploads"] == 1


@pytest.mark.parametrize("partial", ["fresh lemons", "Boil water"])
def test_incomplete_render_cannot_replace_existing_copies(damaged, library, rules_app, monkeypatch, partial):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, GOOD)
    damaged.write_bytes(GOOD)
    def render(url, html, source, dest, **kwargs):
        dest.write_bytes(one_page_text_pdf("Lemon Parmesan Orzo. " + partial))
    monkeypatch.setattr(extract, "write_recipe_page_pdf", render)
    response = post(library, url=URL)
    assert response.status_code == 409 and "validation" in response.json["error"]
    assert damaged.read_bytes() == cloud["data"] == GOOD and cloud["uploads"] == 0


def test_conflicting_legacy_path_requires_review(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved["pdf_generation"] = {"generated_pdf_path": "another_recipe.pdf"}
        edit.save_recipe_output(URL, saved)
    response = post(library, url=URL)
    assert response.status_code == 409 and "conflicting" in response.json["error"]
    assert damaged.read_bytes() == cloud["data"] == BAD and cloud["uploads"] == 0


def test_original_and_generated_point_to_same_file(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved.update(source_pdf_path=str(damaged), webpage_backup_pdf_path=str(damaged))
        edit.save_recipe_output(URL, saved)
    response = post(library, url=URL)
    assert response.status_code == 409 and "same file" in response.json["error"]
    report = library.get("/pdfs/diagnostics").json
    assert any("metadata" in row["issues"] and response.json["error"] in row["reasons"]
               for row in report["items"])
    assert damaged.read_bytes() == cloud["data"] == BAD and cloud["uploads"] == 0


def test_legacy_missing_flags_are_updated_after_publication(damaged, library, rules_app, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        saved.update(generated_pdf_available=False, generated_recipe_pdf_available=False,
                     generated_recipe_pdf_local_available=False, generated_recipe_pdf_status="Missing",
                     pdf_generation={"status":"not_generated"})
        edit.save_recipe_output(URL, saved)
    assert post(library, url=URL).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        assert saved["generated_recipe_pdf_status"] == "Uploaded"
        assert saved["generated_recipe_pdf_available"] and saved["generated_pdf_available"]
        assert saved["generated_recipe_pdf_local_available"] and saved["generated_pdf_local_available"]
        assert saved["pdf_generation"]["status"] == "generated"


@pytest.mark.parametrize("existing", [True, False])
def test_first_publication(damaged, library, monkeypatch, rules_app, existing):
    monkeypatch.setattr(r2, "delete_local_pdf_after_upload", lambda: True)
    damaged.write_bytes(GOOD)
    if existing:
        row = row_for(library)
        token = library.post("/pdfs/share", json={"pdf_filename": row["filename"], "storage": "workspace"}).json["token"]
        plan = post(library, plan="missing").json
        assert plan["counts"]["new_public"] == 1, plan
        assert post(library, id=row["id"], action="review").json["confirmation"]["new_public"]
        payload = {"id":row["id"], "approval":plan["items"][0]["approval"]}
    else:
        damaged.unlink()
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            edit.save_recipe_output(URL, RECIPE.copy())
        assert not damaged.exists()
        payload = {"url": URL}
    assert post(library, url=URL, approval="tampered").status_code == 409
    heads = iter([{"ok": True, "exists": False},
                  {"ok": True, "exists": True, "etag": "published", "size_bytes": len(GOOD)}])
    monkeypatch.setattr(r2, "head_pdf_object", lambda key: next(heads))
    def upload(path, **kw):
        assert not kw["overwrite"] and kw["object_key"].count("/") == 2
        return {"ok": True, "verified": True, "etag": "published"}
    monkeypatch.setattr(r2, "upload_pdf", upload)
    monkeypatch.setattr(r2, "read_pdf_object_bytes", lambda *a, **kw: {"ok": True, "bytes": GOOD})
    public_stub(monkeypatch, 200, lambda: GOOD)
    response = post(library, **payload)
    assert response.status_code == 200, response.json
    assert "confirmation" not in response.json and response.json["public_url"].startswith(BASE)
    assert "pdf_path" not in response.json
    if existing:
        assert rules_app.test_client().get("/share/pdf/" + token).data == GOOD
        assert row_for(library)["link"]["token"] == token
    assert row_for(library)["cloud_state"] == "synced"


def test_invalid_public_response_retries_without_overwriting_twice(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    public_stub(monkeypatch, 200, lambda: BAD)
    response = post(library, url=URL)
    assert response.status_code == 409 and "public link" in response.json["error"]
    assert damaged.read_bytes() == GOOD and cloud["data"] == GOOD
    assert row_for(library)["cloud_state"] == "failed"
    public_stub(monkeypatch, 200, lambda: GOOD)
    result = post(library, url=URL)
    assert result.json["cached"] and cloud["uploads"] == 1


def test_worker_publishes_on_creation_and_reuses_saved_link(damaged, library, rules_app, monkeypatch):
    damaged.unlink()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, RECIPE.copy())
        state = {"data": None, "uploads": 0}
        def head(key):
            if not state["uploads"]:
                return {"ok": True, "exists": False}
            return {"ok": True, "exists": True, "etag": "new", "size_bytes": len(GOOD)}
        def upload(path, **kwargs):
            assert not kwargs["overwrite"]
            state.update(data=path.read_bytes(), uploads=state["uploads"] + 1)
            return {"ok": True, "verified": True, "etag": "new"}
        monkeypatch.setattr(r2, "head_pdf_object", head)
        monkeypatch.setattr(r2, "upload_pdf", upload)
        monkeypatch.setattr(r2, "read_pdf_object_bytes", lambda *a, **kw: {"ok":True, "bytes":state["data"]})
        public_stub(monkeypatch, 200, lambda:state["data"])
        created = edit.generate_editable_recipe_pdf_file(URL)
        assert created["ok"] and damaged.read_bytes() == GOOD
        assert created["public_url"].startswith(BASE) and state["uploads"] == 1
        assert publication.verified_preview_link(checks.USER, URL) == created["public_url"]
        result = edit.upload_recipe_pdf_to_cloudflare(URL, health.GENERATED)
        assert result["cached"] and result["public_url"] == created["public_url"], result
        again = edit.create_editable_recipe_pdf(URL)
        assert again["cached"] and state["uploads"] == 1
    assert row_for(library)["cloud_state"] == "synced"


def test_publication_failure_preserves_existing_cloud_and_local(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok":False, "code":"overwrite_precondition_failed"})
    result = post(library, url=URL)
    assert result.status_code == 409 and "public_url" not in result.json
    assert damaged.read_bytes() == GOOD and cloud["data"] == BAD
    assert row_for(library)["cloud_state"] == "failed"


def test_last_verified_copy_survives_failed_update_and_retry(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    link = post(library, url=URL).json["public_url"]
    updated = one_page_text_pdf("Lemon Parmesan Orzo. Fresh lemons. Boil water. New description.")

    def status():
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            return publication.preview_status(checks.USER, URL, edit.load_recipe_output_metadata(URL))

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(URL)
        edit.save_recipe_output(URL, {**saved, "reflection_notes":["Private"], "shopping_checked":True})
    assert status()["status"] == "current"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, {**saved, "description":"New description"})
    assert status()["status"] == "outdated" and status()["public_url"] == link
    monkeypatch.setattr(publication.repairs, "render", lambda pdf, saved, path: path.write_bytes(updated))
    with monkeypatch.context() as denied:
        denied.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok":False, "code":"upload_denied"})
        assert post(library, url=URL).status_code == 409
    assert cloud["data"] == damaged.read_bytes() == GOOD
    assert status()["status"] == "failed" and status()["public_url"] == link
    assert post(library, url=URL).json["public_url"] == link
    assert cloud["data"] == updated and cloud["uploads"] == 2
    assert status()["status"] == "current"


def test_outdated_and_stale_plan(damaged, library, rules_app, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    assert post(library, url=URL).status_code == 200
    def change(description):
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            saved = edit.load_recipe_output_metadata(URL)
            edit.save_recipe_output(URL, {**saved, "description": description})
    change("New version")
    assert row_for(library)["cloud_state"] == "outdated"
    plan = post(library, plan="outdated").json
    assert plan["counts"]["outdated"] == 1 and plan["counts"]["new_public"] == 0
    change("Newer version")
    assert post(library, id=plan["items"][0]["id"], approval=plan["items"][0]["approval"]).status_code == 409


def test_private_and_approval_boundaries(damaged, library):
    damaged.write_bytes(GOOD)
    assert library.post(ENDPOINT, json={"url": URL}).status_code == 403
    assert post(library, url=URL, recipe={"title": "draft"}).status_code == 400
    assert post(library, url=URL, object_key="recipe-pdfs/custom.pdf").status_code == 400
    assert post(library, id="other").status_code == 409
    item = row_for(library)["id"]
    assert post(library, id=item, preference="private").json["ok"]
    assert row_for(library)["cloud_state"] == "private"
    assert post(library, id=item).status_code == 409
    assert post(library, url=URL).status_code == 409
    assert post(library, plan="missing").json["counts"]["private"] == 1
    assert post(library, id=item, preference="manual").json["ok"]
    assert post(library, id=item, action="review").json["confirmation"]["new_public"]
    assert post(library, id=item, action="unknown").status_code == 400


def test_same_name_distinct_recipes_and_originals(library, rules_app, monkeypatch):
    title = "Papas a la Huancaína"
    url = "https://fromtherestaurant.com/menu/123#category=1&menu_item=14"
    other = "https://piscomarindy.com/menu/123#category=1&menu_item=14"
    good = one_page_text_pdf("Papas a la Huancaina. Ingredients: medium potatoes. Boil the potatoes.")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        source = Path(edit.recipe_pdf_path(url, health.SOURCE))
        generated = Path(edit.recipe_pdf_path(url, health.GENERATED))
        private = Path(edit.recipe_pdf_path(other, health.GENERATED))
        source.write_bytes(good)
        generated.write_bytes(BAD)
        private.write_bytes(good)
        edit.save_recipe_output(other, {"source_url":other, "recipe_title":title,
            "generated_pdf_path":str(private), "ingredients":[], "instructions":[]})
        edit.save_recipe_output(url, {"source_url":url, "recipe_title":title,
            "generated_pdf_path":str(generated), "source_pdf_path":str(source),
            "ingredients":["medium potatoes"] * 9, "instructions":["Boil the potatoes"] * 4,
            "recipe_notes":["do not publish"]})
        for kind,path in [(health.SOURCE,source),(health.GENERATED,generated)]:
            key = edit.stable_recipe_pdf_r2_object_key(url, kind)
            assert edit.save_recipe_pdf_storage_metadata(url, {"object_key":key, "public_url":BASE+"/"+key},path,kind)["ok"]
    remote = {"data":BAD, "etag":"first"}
    def render(actual, html, _, destination, **kwargs):
        assert url == actual and "recipe_notes" not in kwargs["expected_recipe"]
        assert "recipe-preview-card" in html
        destination.write_bytes(good)
    def head(target):
        assert target == key
        return {"ok":True, "exists":True, "size_bytes":len(remote["data"]), "etag":remote["etag"]}
    def upload(path, **kw):
        assert kw["expected_etag"] == "first" and kw["object_key"] == key
        remote.update(data=path.read_bytes(), etag="second")
        return {**head(key), "verified":True}
    monkeypatch.setattr(extract,"write_recipe_page_pdf",render)
    monkeypatch.setattr(r2,"head_pdf_object",head)
    monkeypatch.setattr(r2,"read_pdf_object_bytes",lambda *a, **kw: {"ok":True, "bytes":remote["data"]})
    monkeypatch.setattr(r2,"upload_pdf",upload)
    public_stub(monkeypatch,200,lambda:remote["data"])
    assert post(library,url=other).status_code == 409
    response = post(library,url=url)
    assert response.status_code == 200, response.json
    assert response.json["public_url"] == BASE+"/"+key
    assert generated.read_bytes() == source.read_bytes() == private.read_bytes() == good
    rows = [r for r in library.get(LIBRARY).json["pdfs"] if r["recipe"] in (url,other)]
    assert len(rows) == 3 and len({r["recipe_group"] for r in rows}) == 2
    assert not next(r for r in rows if r["recipe"] == other)["public_url"]


def test_missing_pdf_offers_creation_without_publishing(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        const payloads = [];
        await page.route(base + '/pdfs/publication', route => {
            assert(route.request().headers()['x-csrf-token']);
            payloads.push(route.request().postDataJSON());
            return route.fulfill({json:{ok:true,public_url:'https://public.example.com/test.pdf'}});
        });
        await page.context().route('https://public.example.com/test.pdf',
            route => route.fulfill({contentType:'text/plain',body:'Mock publication'}));
        const button = name => preview.getByRole('button',{name,exact:true});
        const toggle = button('PDF actions');
        const menu = preview.getByRole('menu',{name:'Recipe PDF'});
        const item = name => menu.getByRole('menuitem',{name,exact:true});
        assert(await button('Preview PDF').isVisible());
        const requests = [];
        await page.route(base + '/api/recipe_preview/pdf', route => {
            requests.push(route.request().postDataJSON());
            return route.fulfill({contentType:'application/pdf',body:'%PDF-test'});
        });
        await toggle.press('ArrowDown');
        assert(await item('Preview current recipe').evaluate(el => el === document.activeElement));
        assert(await item('Open shared PDF').isDisabled());
        assert(await item('Copy PDF link').isDisabled());
        await page.keyboard.press('End');
        assert(await item('Create shared PDF').evaluate(el => el === document.activeElement));
        await page.keyboard.press('ArrowUp');
        assert(await item('Download PDF').evaluate(el => el === document.activeElement));
        const [file] = await Promise.all([page.waitForEvent('download'),page.keyboard.press('Enter')]);
        assert.equal(file.suggestedFilename(),'Corn Spoon Bread - AI Pantry.pdf');
        assert.equal(requests.length,1);
        assert.equal(requests[0].options.scale,2);
        assert.equal(requests[0].recipe.description,'Earlier editor draft');
        assert(await menu.isHidden());
        await toggle.click();
        await preview.locator('[data-pdf-state]').click();
        assert(await menu.isHidden());
        await toggle.click();
        await item('Create shared PDF').click();
        const confirm = page.locator('dialog.recipe-pdf-consent');
        await confirm.getByRole('heading',{name:'Create a shared PDF?'}).waitFor();
        await confirm.getByRole('button',{name:'Cancel'}).click();
        await confirm.waitFor({state:'hidden'});
        assert.equal(payloads.length,0);
        assert(await preview.locator('[data-pdf-state=missing]').isVisible());
        assert.equal(saves,0);
    """)


@pytest.mark.skipif(os.getenv("AI_PANTRY_TEST_PDF") != "1", reason="Requires the Chrome PDF renderer")
@browser_scenario()
def test_print_saved_layout(monkeypatch, tmp_path, rules_app):
    from PushShoppingList.services.recipe_preview_service import render_saved_recipe_pdf
    from pypdf import PdfReader
    monkeypatch.setattr(extract, "write_recipe_page_pdf", PRINT)
    monkeypatch.setenv("RECIPE_PDF_TEMP_DIR", str(tmp_path))
    path = tmp_path / "print.pdf"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        render_saved_recipe_pdf(URL, {**RECIPE, "recipe_notes":["Private note"], "rating":5}, path)
    assert extract.validate_generated_recipe_pdf(path, RECIPE, require_recipe_evidence=True)["ok"]
    assert "Private note" not in PdfReader(str(path)).pages[0].extract_text()


PRINT = extract.write_recipe_page_pdf
