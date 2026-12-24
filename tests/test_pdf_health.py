import json
from pathlib import Path

import pytest
import requests
from flask import session

from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_repair_service as repairs
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import recipe_extract_service as extract
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services import cloudflare_r2_storage as r2
from test_ingredient_image_lightbox import run_browser
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_pdf_library import LIBRARY, library, rules_app, signed_in

ENDPOINT = "/pdfs/health"
URL = "https://kitchen.example.com/recipes/0"
BASE = "https://public.example.com"
RECIPE = {"source_url": URL, "recipe_title": "Lemon Parmesan Orzo",
          "ingredients": ["fresh lemons"], "instructions": ["Boil water"]}
GOOD = one_page_text_pdf("Lemon Parmesan Orzo. Ingredients: fresh lemons. Boil water.")
BAD = one_page_text_pdf("Your file couldn't be accessed. ERR_FILE_NOT_FOUND")
USER = {"user_id": "user-a"}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", BASE)
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected cloud or rendering call")
    for name in ("head_pdf_object", "read_pdf_object_bytes", "upload_pdf"):
        monkeypatch.setattr(r2, name, unexpected)
    monkeypatch.setattr(requests.Session, "get", unexpected)
    monkeypatch.setattr(extract, "write_recipe_page_pdf", unexpected)


@pytest.fixture
def damaged(library, rules_app, monkeypatch, tmp_path):
    monkeypatch.setattr(extract, "RAW_FOLDER", tmp_path)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(edit.generated_recipe_pdf_path(URL))
        edit.save_recipe_output(URL, {**RECIPE, "generated_pdf_path": str(path)})
        path.write_bytes(BAD)
    def print_pdf(url, html, source, dest, **kwargs):
        assert url == URL and "Content-Security-Policy" in html and "Lemon Parmesan Orzo" in html
        dest.write_bytes(GOOD)
    monkeypatch.setattr(extract, "write_recipe_page_pdf", print_pdf)
    return path


def row_for(client, title="Lemon Parmesan Orzo"):
    return next(row for row in client.get(LIBRARY).json["pdfs"] if row["title"] == title)


def post(client, action, **kwargs):
    token = client.get(LIBRARY).json["csrf"]
    return client.post(ENDPOINT, json={"action": action, **kwargs}, headers={"X-CSRF-Token": token})


def events(response):
    assert response.status_code == 200
    lines = [json.loads(line) for line in response.data.splitlines()]
    assert lines[0]["event"] == "start" and lines[-1]["event"] == "finish"
    return [line["health"] for line in lines if line["event"] == "result"]


def scan(client, row):
    return events(post(client, "scan", ids=[row["id"]]))[0]


def preview(client, row):
    return post(client, "preview", ids=[row["id"]]).json["plans"][0]


def apply(client, plan):
    key = plan["id"]
    return events(post(client, "repair", ids=[key], approvals={key: plan["approval"]}, confirm=True))[0]


@pytest.mark.parametrize("content,status", [
    (GOOD, "healthy"), (BAD, "invalid"), (one_page_text_pdf("404 Not Found"), "invalid"),
    (None, "missing"), (b"", "corrupted"), (b"%PDF-1.7\nbad", "corrupted"),
    (b"<!DOCTYPE html>", "invalid"), (one_page_text_pdf("Soup with tomatoes"), "invalid"),
    (one_page_text_pdf(""), "unverified"),
], ids=["recipe", "browser-error", "404", "missing", "empty", "truncated", "html", "mismatch", "image"])
def test_document_inspection(tmp_path, content, status):
    path = tmp_path / "test.pdf"
    if content is not None:
        path.write_bytes(content)
    pdf = {"info": {"pdf_kind": health.GENERATED}}
    result = health.inspect_file(path, pdf, RECIPE)
    assert result["status"] == status, result
    if content == BAD:
        assert result["code"] == "ERR_FILE_NOT_FOUND"


def public_stub(monkeypatch, code, data):
    def fetch(client, url, **kwargs):
        assert url.startswith(BASE + "/recipe-pdfs/") and not client.trust_env
        assert not kwargs["allow_redirects"] and kwargs["timeout"] and kwargs["stream"]
        response = requests.Response()
        response.status_code = code
        response._content = data()
        response._content_consumed = True
        return response
    monkeypatch.setattr(requests.Session, "get", fetch)


@pytest.mark.parametrize("code,data,status", [
    (200, BAD, "invalid"), (200, GOOD, "healthy"), (404, b"", "missing"), (403, b"", "denied"),
    (429, b"", "temporary"), (503, b"", "temporary"), (302, b"", "broken"),
])
def test_public_copy(monkeypatch, code, data, status):
    key = "recipe-pdfs/orzo.pdf"
    pdf = {"r2_object_key": key, "r2_public_url": BASE + "/" + key, "info": {"pdf_kind": health.GENERATED}}
    public_stub(monkeypatch, code, lambda: data)
    assert health.public_check(pdf, RECIPE, {})["status"] == status
    pdf["r2_public_url"] = "https://unapproved.example/other"
    assert health.public_check(pdf, RECIPE, {})["status"] == "broken"


def test_health_route_permissions(library, rules_app):
    key = row_for(library)["id"]
    assert library.post(ENDPOINT, json={"action": "scan"}).status_code == 403
    member = signed_in(rules_app, "user-b")
    assert member.post(ENDPOINT, json={"action": "scan"}).status_code == 403
    assert post(library, "scan", ids=["../file.pdf"]).status_code == 404
    assert post(library, "repair", ids=[key]).status_code == 400
    assert library.post(ENDPOINT, json={"action": "scan"}, headers={
        "Origin": "https://other.example", "X-CSRF-Token": library.get(LIBRARY).json["csrf"]
    }).status_code == 403


def test_other_admin_cannot_scan(library, rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-b@example.com"})
    admin = signed_in(rules_app, "user-b")
    assert post(admin, "scan", ids=[row_for(library)["id"]]).status_code == 404


def test_scan_cancel_and_duplicate(library, rules_app):
    stream = post(library, "scan")
    try:
        job = json.loads(next(iter(stream.response)))["job"]
        client = signed_in(rules_app, "user-a")
        assert post(client, "scan").status_code == 409
        assert post(client, "cancel", job=job).status_code == 200
        assert json.loads(list(stream.response)[-1])["cancelled"]
    finally:
        stream.close()
    assert not library.get(LIBRARY).json["last_scan"]


def test_confirm_and_repair_preserves_shares_and_history(damaged, library):
    row = row_for(library)
    share = library.post("/pdfs/share", json={"pdf_filename": row["filename"], "storage": "workspace"}).json
    links = shares.load_share_links()
    report = scan(library, row)
    assert report["steps"] == ["regenerate", "local"]
    assert report["checks"]["app"]["status"] == "invalid"
    assert row_for(library)["health"] == report
    plan = preview(library, row)
    assert plan["app_link"] and not plan["public"]
    assert damaged.read_bytes() == BAD and shares.load_share_links() == links
    result = apply(library, plan)
    assert result["repair"]["outcome"] == "successful", result
    assert result["status"] == result["checks"]["app"]["status"] == "healthy"
    assert damaged.read_bytes() == GOOD and result["last_success"]
    assert row_for(library)["link"]["token"] == share["token"]
    assert shares.load_share_links() == links
    assert [r["status"] for r in result["history"]] == ["healthy", "invalid"]
    assert post(library, "preview", ids=[row["id"]]).json["skipped"] == 1
    root = health.cache_path(USER).parent
    assert next(root.glob("recovery/*/*-local.pdf")).read_bytes() == BAD


def test_stale_consent_and_failed_validation_preserve_pdf(damaged, library, monkeypatch):
    row = row_for(library)
    scan(library, row)
    plan = preview(library, row)
    damaged.write_bytes(BAD + b"\n")
    assert "status" not in row_for(library)["health"]
    result = apply(library, plan)
    assert result["repair"]["outcome"] == "failed"
    assert "changed" in result["repair"]["message"]
    monkeypatch.setattr(repairs, "render", lambda pdf, saved, dest: dest.write_bytes(BAD))
    result = apply(library, preview(library, row))
    assert result["repair"]["outcome"] == "failed" and "validation" in result["repair"]["message"]
    assert damaged.read_bytes() == BAD + b"\n"


def test_missing_document(damaged, library):
    row = row_for(library)
    damaged.unlink()
    assert scan(library, row)["status"] == "missing"
    assert apply(library, preview(library, row))["status"] == "healthy"
    assert damaged.read_bytes() == GOOD


def test_expired_link_does_not_mark_pdf_broken(library):
    data = shares.load_share_links()
    link = data["links"][0]
    link["expires_at"] = "2000-01-01T00:00:00Z"
    shares.save_share_links(data)
    (shares.pdf_storage_dir() / link["pdf_filename"]).write_bytes(GOOD)
    result = scan(library, row_for(library, "Summer Garden Salad"))
    assert result["status"] == "healthy" and result["checks"]["app"]["status"] == "expired"
    assert not result["steps"]


def test_partial_repair_has_accurate_status(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    row = row_for(library)
    scan(library, row)
    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok": False})
    result = apply(library, preview(library, row))
    assert result["repair"]["outcome"] == "partial" and result["steps"] == ["upload"]
    assert damaged.read_bytes() == GOOD and cloud["data"] == BAD


def test_scan_mixed_results_and_no_writes(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, GOOD)
    monkeypatch.setattr(r2, "head_pdf_object", lambda key: {"ok": False, "code": "access_denied"})
    row = row_for(library)
    def timeout(*args, **kwargs):
        raise requests.Timeout()
    monkeypatch.setattr(requests.Session, "get", timeout)
    damaged.write_bytes(GOOD)
    result = scan(library, row)
    assert result["status"] == "denied" and not result["steps"]
    assert result["checks"]["public"]["status"] == "temporary"
    assert result["checks"]["local"]["status"] == "healthy"
    assert not cloud["uploads"] and damaged.read_bytes() == GOOD


def test_repair_preview_skips_shared_key(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    row = row_for(library)
    scan(library, row)
    folder = shares.workspace_pdf_dir("user-b").parent / "output"
    folder.mkdir(exist_ok=True, parents=True)
    (folder / "duplicate.json").write_text(json.dumps({"generated_cloudflare_pdf_url": row["public_url"]}))
    result = post(library, "preview", ids=[row["id"]]).json
    assert not result["plans"] and result["skipped"] == 1
    assert not cloud["uploads"] and damaged.read_bytes() == BAD


def test_bulk_repairs_and_history_are_independent(damaged, library, rules_app, tmp_path):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = Path(edit.recipe_pdf_path(URL, health.SOURCE))
        original.write_bytes(BAD)
    (tmp_path / (extract.safe_filename(URL) + "_PAGE_HTML.html")).write_text(
        "<html><body>Lemon Parmesan Orzo</body></html>", encoding="utf-8"
    )
    keys = [r["id"] for r in library.get(LIBRARY).json["pdfs"] if r["recipe"] == URL]
    results = events(post(library, "scan", ids=keys))
    assert len(results) == 2 and all(r["status"] == "invalid" for r in results)
    plans = post(library, "preview", ids=keys).json["plans"]
    approvals = {p["id"]: p["approval"] for p in plans}
    results = events(post(library, "repair", ids=keys, approvals=approvals, confirm=True))
    assert len(results) == 2 and all(r["status"] == "healthy" for r in results)
    assert damaged.read_bytes() == original.read_bytes() == GOOD


def mock_cloud(rules_app, damaged, monkeypatch, initial):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        key = edit.stable_recipe_pdf_r2_object_key(URL, health.GENERATED)
        meta = {"object_key": key, "public_url": BASE + "/" + key}
        assert edit.save_recipe_pdf_storage_metadata(URL, meta, damaged, health.GENERATED)["ok"]
    cloud = {"data": initial, "etag": "first", "uploads": 0}
    def head(request_key):
        assert request_key == key
        if cloud["data"] is None:
            return {"ok": True, "exists": False, "code": "not_found"}
        return {**meta, "ok": True, "exists": True, "etag": cloud["etag"], "size_bytes": len(cloud["data"])}
    def read(request_key, limit, expected_etag):
        assert request_key == key and expected_etag == cloud["etag"]
        return {"ok": True, "bytes": cloud["data"][:limit]}
    def upload(path, **kwargs):
        assert kwargs["object_key"] == key and kwargs["validation"]["ok"] and kwargs["validated"]
        assert kwargs["overwrite"] is (cloud["data"] is not None)
        assert kwargs["expected_etag"] == (cloud["etag"] if cloud["data"] is not None else None)
        cloud.update(data=path.read_bytes(), etag="second" if not cloud["uploads"] else str(cloud["uploads"] + 2),
                     uploads=cloud["uploads"] + 1)
        return {**head(key), "verified": True}
    monkeypatch.setattr(r2, "head_pdf_object", head)
    monkeypatch.setattr(r2, "read_pdf_object_bytes", read)
    monkeypatch.setattr(r2, "upload_pdf", upload)
    public_stub(monkeypatch, 200, lambda: cloud["data"] or b"")
    return cloud


@pytest.mark.parametrize("initial", [BAD, GOOD, None, b""], ids=["replace", "restore", "missing", "empty"])
def test_verified_repair_and_cloud_preconditions(damaged, library, rules_app, monkeypatch, initial):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, initial)
    row = row_for(library)
    report = scan(library, row)
    assert set(report["checks"]) == {"local", "cloud", "public"}
    plan = preview(library, row)
    assert plan["public"] == (initial != GOOD)
    assert not cloud["uploads"] and cloud["data"] == initial
    result = apply(library, plan)
    assert result["repair"]["outcome"] == "successful", result["repair"]
    assert result["status"] == "healthy"
    assert cloud["data"] == damaged.read_bytes() == GOOD
    assert cloud["uploads"] == int(initial != GOOD)
    assert row_for(library)["public_url"] == row["public_url"]
    if initial == BAD:
        assert next(health.cache_path(USER).parent.glob("recovery/*/*-cloud.pdf")).read_bytes() == BAD


def test_cloud_failure_does_not_damage_local_file(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    damaged.write_bytes(GOOD)
    row = row_for(library)
    assert scan(library, row)["steps"] == ["upload"]
    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok": False})
    result = apply(library, preview(library, row))
    assert result["repair"]["outcome"] == "failed" and result["status"] == "invalid"
    assert damaged.read_bytes() == GOOD and cloud["data"] == BAD


def test_original_requires_saved_page(damaged, library, rules_app, tmp_path):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = Path(edit.recipe_pdf_path(URL, health.SOURCE))
        original.write_bytes(BAD)
    row = next(r for r in library.get(LIBRARY).json["pdfs"] if r["filename"] == original.name)
    assert scan(library, row)["steps"] == []
    (tmp_path / (extract.safe_filename(URL) + "_PAGE_HTML.html")).write_text(
        "<html><body><h1>Lemon Parmesan Orzo</h1></body></html>", encoding="utf-8"
    )
    assert scan(library, row)["steps"] == ["recapture", "local"]
    assert apply(library, preview(library, row))["status"] == "healthy"
    assert original.read_bytes() == GOOD and damaged.read_bytes() == BAD


def test_browser_health(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    (shares.pdf_storage_dir() / "summer_garden_salad.pdf").write_bytes(one_page_text_pdf("Summer Garden Salad"))
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pdf_health.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    assert damaged.read_bytes() == cloud["data"] == GOOD and cloud["uploads"] == 1
