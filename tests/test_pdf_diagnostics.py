"""Generated recipe diagnostics must not regenerate, publish or update status caches."""
import json

import pytest
from flask import session

from PushShoppingList.services import pdf_diagnostics_service as diagnostics
from PushShoppingList.services import pdf_management_service as management
from PushShoppingList.services import pdf_publication_service as publication
from PushShoppingList.services import pdf_trash_service as trash
from test_pdf_health import (BAD, GOOD, RECIPE, URL, USER, accounts, damaged, edit, health,
                             isolate, library, rules_app, shares, signed_in)


def snapshot(folder):
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) if p.is_file() else None for p in folder.rglob("*")}


def test_offline_report(damaged, rules_app, tmp_path, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = USER["user_id"]
        url = "https://another.example.test/recipe?secret=never-expose"
        edit.save_recipe_output(url, {**RECIPE, "source_url": url})
        monkeypatch.setattr(shares, "PDF_DIR", tmp_path / "no-legacy")
        before = snapshot(tmp_path)
        data = diagnostics.report(USER)
        assert snapshot(tmp_path) == before
        assert data["scanned"] == 4
        assert data["counts"]["missing"] == 1
        assert data["counts"]["metadata"] >= 1
        assert data["counts"]["invalid"] >= 1
        missing = next(row for row in data["items"] if row["site"] == "another.example.test")
        assert missing["id"] == "" and missing["issues"] == ["missing"]
        invalid = next(row for row in data["items"] if row["title"] == "Lemon Parmesan Orzo"
                       and row["site"] == "kitchen.example.com")
        assert invalid["id"] and "invalid" in invalid["issues"]
        assert any("error page" in reason for reason in invalid["reasons"])
        rendered = json.dumps(data)
        assert "never-expose" not in rendered and str(tmp_path.name) not in rendered
        assert damaged.read_bytes() == BAD


def test_journal_findings_and_exclusions(damaged, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = USER["user_id"]
        damaged.write_bytes(GOOD)
        pdf = next(p for p in management.documents(USER, trash.load(USER)).values() if p["recipe_url"] == URL)
        key = health.identity(USER, pdf)
        assert all(row["id"] != key for row in diagnostics.report(USER)["items"])
        journal = publication.journal(USER, pdf)
        journal.parent.mkdir(parents=True)
        message = "Cloudflare could not verify the new PDF."
        journal.write_text(json.dumps({"status": "failed", "revision": "old", "message": message}), encoding="utf-8")
        matches = [row for row in diagnostics.report(USER)["items"] if row["id"] == key]
        assert len(matches) == 1 and set(matches[0]["issues"]) == {"failed", "outdated"}
        assert message in matches[0]["reasons"]
        (trash.root(USER) / "management.json").write_text(json.dumps({
            "names": {}, "trash": {key: {"recipe": URL, "kind": health.GENERATED}},
        }), encoding="utf-8")
        assert diagnostics.report(USER)["scanned"] == 2


def test_conflicting_legacy_aliases_and_failed_first_generation(damaged, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = USER["user_id"]
        damaged.write_bytes(GOOD)
        edit.save_recipe_output(URL, {**RECIPE, "generated_pdf_path": str(damaged),
                                      "pdf_generation": {"generated_pdf_path": "different_generated_recipe.pdf"}})
        other = "https://another.example.test/first"
        edit.save_recipe_output(other, {**RECIPE, "source_url": other})
        missing = {"recipe_url": other, "pdf_filename": edit.generated_recipe_pdf_path(other).name,
                   "storage": "workspace", "info": {"pdf_kind": health.GENERATED}}
        journal = publication.journal(USER, missing)
        journal.parent.mkdir(parents=True)
        journal.write_text(json.dumps({"status": "failed"}), encoding="utf-8")
        items = diagnostics.report(USER)["items"]
        rows = [row for row in items if row["title"] == "Lemon Parmesan Orzo"]
        assert len(rows) == 2
        assert next(row["issues"] for row in rows if row["id"]) == ["metadata"]
        assert set(next(row["issues"] for row in rows if not row["id"])) == {"missing", "failed"}


def test_diagnostics_scope(library, rules_app):
    with rules_app.test_request_context("/"):
        with pytest.raises(trash.Conflict):
            diagnostics.report(USER)
        session["user_id"] = "user-b"
        with pytest.raises(trash.Conflict):
            diagnostics.report(USER)
        assert diagnostics.report({"user_id": "user-b"})["scanned"] == 0


def test_diagnostics_endpoint(damaged, library, rules_app, monkeypatch):
    url = "/pdfs/diagnostics"
    assert rules_app.test_client().get(url, headers={"X-Requested-With": "fetch"}).status_code == 401
    assert signed_in(rules_app, "user-b").get(url).status_code == 403
    response = library.get(url)
    assert response.status_code == 200
    assert response.cache_control.private and response.cache_control.no_store
    assert response.json["scanned"] == 3 and response.json["counts"]["invalid"]
    assert b"object_key" not in response.data and b"token" not in response.data
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-b@example.com"})
    assert signed_in(rules_app, "user-b").get(url).json["items"] == []
