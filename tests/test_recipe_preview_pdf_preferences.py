from flask import Flask

from PushShoppingList.routes.account_routes import account_bp
from PushShoppingList.services import account_runtime_storage_service as runtime
from PushShoppingList.services import user_account_service as accounts


URL = "/api/account/recipe-pdf-preferences?viewer_user_id="
DEFAULTS = dict(show_image=True, show_nutrition=True, print_bundle_info=True, print_substitutes=False, print_notes=False,
                show_favorites_rating=True, combine_ingredients=False)


def test_pdf_preferences_are_private_and_versioned(monkeypatch, tmp_path):
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "json")
    monkeypatch.setattr(accounts, "USERS_FILE", tmp_path / "accounts.json")
    accounts.save_users({"users": [{"user_id": "a"}, {"user_id": "b"}]})
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(account_bp)
    phone, desktop = app.test_client(), app.test_client()
    patch = {"revision": 0, "changes": {"print_bundle_info": False, "print_notes": True,
                                        "show_favorites_rating": False, "combine_ingredients": True}}
    assert phone.get(URL + "a").status_code == 401
    with phone.session_transaction() as session:
        session.update(user_id="a", is_guest=True)
    assert phone.patch(URL + "a", json=patch).status_code == 401
    for client in (phone, desktop):
        with client.session_transaction() as session:
            session.update(user_id="a", is_guest=False)
        assert client.get(URL + "a").json == dict(ok=True, revision=0, preferences=DEFAULTS)
    assert phone.patch(URL + "b", json=patch).status_code == 403
    for invalid in ([], {}, {"revision": True, "changes": patch["changes"]},
                    {"revision": 0, "changes": {"show_image": "false"}},
                    {"revision": 0, "changes": {"scale": 2}}, {**patch, "user_id": "b"}):
        assert phone.patch(URL + "a", json=invalid).status_code == 400

    expected = dict(ok=True, revision=1, preferences={**DEFAULTS, **patch["changes"]})
    assert phone.patch(URL + "a", json=patch).json == expected
    assert desktop.get(URL + "a").json == expected
    stale = desktop.patch(URL + "a", json={"revision": 0, "changes": {"print_bundle_info": True}})
    assert stale.status_code == 409
    assert stale.json == {**expected, "ok": False}
    assert desktop.patch(URL + "a", json={"revision": 1, "changes": {"show_image": False}}).status_code == 200
    assert phone.get(URL + "a").json == dict(
        ok=True, revision=2, preferences={**expected["preferences"], "show_image": False})
    with desktop.session_transaction() as session:
        session["user_id"] = "b"
    assert desktop.get(URL + "a").status_code == 403
    assert desktop.get(URL + "b").json == dict(ok=True, revision=0, preferences=DEFAULTS)
