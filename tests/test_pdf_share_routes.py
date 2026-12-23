from urllib.parse import urlparse

from app import app
import PushShoppingList.app as app_module
from PushShoppingList.routes import pdf_routes
from PushShoppingList.routes import recipe_routes
from PushShoppingList.services import admin_support_service
from PushShoppingList.services import pdf_share_service
from PushShoppingList.services import request_security_service


def configure_pdf_share_routes(monkeypatch, tmp_path, current_user=None):
    pdf_dir = tmp_path / "pdf"
    metadata_file = tmp_path / "pdf_share_links.json"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    (pdf_dir / "route-sample.pdf").write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    monkeypatch.setattr(pdf_share_service, "PDF_DIR", pdf_dir)
    monkeypatch.setattr(pdf_share_service, "PDF_SHARE_LINKS_FILE", metadata_file)
    monkeypatch.setattr(
        pdf_routes,
        "current_public_user",
        lambda: current_user,
    )
    app.config["TESTING"] = True
    return pdf_dir, metadata_file


def test_pdf_share_routes_create_serve_and_revoke(monkeypatch, tmp_path):
    _pdf_dir, metadata_file = configure_pdf_share_routes(
        monkeypatch,
        tmp_path,
        current_user={
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )
    monkeypatch.setattr(
        app_module,
        "current_user",
        lambda: {
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )

    with app.test_client() as client:
        create_response = client.post("/pdfs/share", json={"pdf_filename": "route-sample.pdf"})
        create_data = create_response.get_json()

        assert create_response.status_code == 200
        assert create_data["success"] is True
        assert "/share/pdf/" in create_data["share_url"]

        share_path = urlparse(create_data["share_url"]).path
        public_response = client.get(share_path)

        assert public_response.status_code == 200
        assert public_response.mimetype == "application/pdf"
        assert public_response.data.startswith(b"%PDF")
        assert "viewer_user_id" not in create_data["share_url"]
        assert public_response.headers["Cache-Control"] == "private, no-store"
        assert public_response.headers["Pragma"] == "no-cache"

        stored_record = pdf_share_service.find_share_record(create_data["token"])
        assert stored_record["access_count"] == 1
        assert stored_record["last_accessed_at"]

        revoke_response = client.post("/pdfs/share/revoke", json={"token": create_data["token"]})
        revoked_response = client.get(share_path)

        assert revoke_response.status_code == 200
        assert revoke_response.get_json()["success"] is True
        assert revoked_response.status_code == 410
        assert metadata_file.exists()


def test_pdf_share_create_requires_signed_in_user(monkeypatch, tmp_path):
    configure_pdf_share_routes(monkeypatch, tmp_path, current_user=None)
    monkeypatch.setattr(app_module, "current_user", lambda: None)

    with app.test_client() as client:
        response = client.post(
            "/pdfs/share",
            json={"pdf_filename": "route-sample.pdf"},
            headers={"X-Requested-With": "fetch"},
        )

    assert response.status_code == 401
    assert response.get_json()["success"] is False


def test_authenticated_pdf_view_rejects_traversal(monkeypatch, tmp_path):
    configure_pdf_share_routes(
        monkeypatch,
        tmp_path,
        current_user={
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )
    monkeypatch.setattr(
        app_module,
        "current_user",
        lambda: {
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )

    with app.test_client() as client:
        response = client.get("/pdfs/view/../route-sample.pdf")

    assert response.status_code == 404


def test_pdf_cloudflare_upload_route_returns_public_url(monkeypatch, tmp_path):
    configure_pdf_share_routes(
        monkeypatch,
        tmp_path,
        current_user={
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )
    monkeypatch.setattr(
        app_module,
        "current_user",
        lambda: {
            "user_id": "user-1",
            "email": "admin@example.com",
        },
    )
    monkeypatch.setattr(pdf_routes, "recipe_url_for_pdf_filename", lambda filename: "manual://recipe/test")
    monkeypatch.setattr(
        pdf_routes,
        "upload_local_pdf_path_to_cloudflare",
        lambda pdf_path, url="", pdf_kind="", *, keep_local: {
            "ok": keep_local,
            "success": True,
            "url": url,
            "pdf_path": str(pdf_path),
            "pdf_public_url": f"https://public.example.com/recipe-pdfs/{pdf_path.name}",
            "pdf_object_key": f"recipe-pdfs/{pdf_path.name}",
            "pdf_available": True,
            "pdf_local_available": True,
        },
    )

    with app.test_client() as client:
        response = client.post("/pdfs/cloudflare_upload", json={"pdf_filename": "route-sample.pdf"})

    data = response.get_json()
    assert response.status_code == 200
    assert data["success"] is True
    assert data["pdf_public_url"] == "https://public.example.com/recipe-pdfs/route-sample.pdf"
    assert data["pdf_object_key"] == "recipe-pdfs/route-sample.pdf"


def test_cloudflare_unlinked_pdf_routes_require_admin(monkeypatch, tmp_path):
    configure_pdf_share_routes(
        monkeypatch,
        tmp_path,
        current_user={
            "user_id": "user-1",
            "email": "cook@example.com",
        },
    )
    monkeypatch.setattr(
        app_module,
        "current_user",
        lambda: {
            "user_id": "user-1",
            "email": "cook@example.com",
        },
    )

    with app.test_client() as client:
        response = client.get("/pdfs/cloudflare_unlinked", headers={"X-Requested-With": "fetch"})

    assert response.status_code == 403
    assert response.get_json()["success"] is False


def test_cloudflare_unlinked_pdf_routes_scan_for_admin_and_delete_selected(monkeypatch, tmp_path):
    admin_user = {
        "user_id": "admin-1",
        "email": "admin@example.com",
        "is_admin": True,
    }
    configure_pdf_share_routes(monkeypatch, tmp_path, current_user=admin_user)
    monkeypatch.setattr(app_module, "current_user", lambda: admin_user)
    monkeypatch.setattr(
        pdf_routes,
        "scan_unlinked_cloudflare_pdfs",
        lambda: {
            "ok": True,
            "success": True,
            "unlinked_pdf_count": 1,
            "unlinked_pdfs": [
                {"object_key": "recipe-pdfs/unlinked.pdf"},
            ],
        },
    )
    requested_keys = []
    monkeypatch.setattr(
        pdf_routes,
        "delete_unlinked_cloudflare_pdfs",
        lambda object_keys: requested_keys.extend(object_keys) or {
            "ok": True,
            "success": True,
            "deleted_count": 1,
            "failed_count": 0,
            "skipped_count": 0,
            "unlinked_pdf_count": 0,
            "unlinked_pdfs": [],
            "orphaned_pdf_count": 0,
            "orphaned_pdfs": [],
        },
    )

    with app.test_client() as client:
        monkeypatch.setattr(admin_support_service, "ADMIN_SUPPORT_AUDIT_FILE", tmp_path / "audit.json")
        with client.session_transaction() as state:
            state["admin_csrf"] = "test-token"
        headers = {"X-Requested-With": "fetch", "X-CSRF-Token": "test-token"}
        assert client.post("/pdfs/cloudflare_unlinked/delete", json={}).status_code == 403
        scan_response = client.get("/pdfs/cloudflare_unlinked", headers=headers)
        alias_response = client.get("/pdfs/cloudflare_orphans", headers=headers)
        delete_response = client.post(
            "/pdfs/cloudflare_unlinked/delete",
            json={"object_keys": ["recipe-pdfs/unlinked.pdf"]},
            headers=headers,
        )
        alias_delete_response = client.post(
            "/pdfs/cloudflare_orphans/delete",
            json={"object_keys": ["recipe-pdfs/legacy-alias.pdf"]},
            headers=headers,
        )

    history = admin_support_service.maintenance_history(admin_user)
    assert [event["group"] for event in history] == ["pdf"] * 4
    assert history[0]["unlinked"] == 0 and "1 deleted" in history[0]["counts"]
    assert "unlinked.pdf" not in (tmp_path / "audit.json").read_text()
    assert scan_response.status_code == 200
    assert scan_response.get_json()["unlinked_pdfs"][0]["object_key"] == "recipe-pdfs/unlinked.pdf"
    assert alias_response.status_code == 200
    assert delete_response.status_code == 200
    assert delete_response.get_json()["deleted_count"] == 1
    assert alias_delete_response.status_code == 200
    assert requested_keys == ["recipe-pdfs/unlinked.pdf", "recipe-pdfs/legacy-alias.pdf"]


def test_local_recipe_pdf_download_requires_admin(monkeypatch, tmp_path):
    pdf_path = tmp_path / "local-recipe.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    monkeypatch.setattr(recipe_routes, "recipe_archive_pdf_path", lambda url: pdf_path)
    user = {"user_id": "cook-user", "email": "cook@example.com"}
    monkeypatch.setattr(app_module, "current_user", lambda: user)
    monkeypatch.setattr(request_security_service, "current_user", lambda: user)
    monkeypatch.setattr(recipe_routes, "current_user", lambda: user)
    monkeypatch.setattr(recipe_routes, "is_admin_user", lambda user: False)

    with app.test_client() as client:
        response = client.get(
            "/recipe_archive_pdf?viewer_user_id=cook-user&url=manual%3A%2F%2Frecipe%2Ftest&download=1"
        )

    assert response.status_code == 403


def test_admin_can_download_local_recipe_pdf(monkeypatch, tmp_path):
    pdf_path = tmp_path / "local-recipe.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    monkeypatch.setattr(recipe_routes, "recipe_pdf_path", lambda url, kind="": pdf_path)
    user = {"user_id": "admin-user", "email": "admin@example.com"}
    monkeypatch.setattr(app_module, "current_user", lambda: user)
    monkeypatch.setattr(request_security_service, "current_user", lambda: user)
    monkeypatch.setattr(recipe_routes, "current_user", lambda: user)
    monkeypatch.setattr(recipe_routes, "is_admin_user", lambda user: True)

    with app.test_client() as client:
        response = client.get(
            "/recipe_archive_pdf?viewer_user_id=admin-user&url=manual%3A%2F%2Frecipe%2Ftest&download=1"
        )

    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.headers["Content-Disposition"].startswith("attachment;")
    assert response.data.startswith(b"%PDF")
