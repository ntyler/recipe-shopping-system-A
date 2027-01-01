"""Regression coverage for cookbook identity, AI suggestions and editable studio saves."""
import json
from io import BytesIO

import pytest

from PushShoppingList.app import create_app
from PushShoppingList.services import menu_studio_service as studio, menu_studio_sources as sources
from PushShoppingList.services import menu_store_service as menus, cookbook_service as books
from PushShoppingList.services import user_account_service as users, storage_service


@pytest.fixture
def book():
    return dict(id="vel", name="Vel-Asian-Cuisine", menu_section_order=["Dinner", "Lunch"],
                recipes=[dict(name="Curry", menu_price="$12", menu_section="Lunch", url="https://example.org/a"),
                         dict(name="Curry", menu_price="$17", menu_section="Dinner", url="https://example.org/b"),
                         dict(name="Sushi", menu_section="Dinner", url="https://example.org/c")])


@pytest.fixture
def client(book, monkeypatch, tmp_path):
    monkeypatch.setattr(books, "COOKBOOKS_FILE", tmp_path / "cookbooks.json")
    monkeypatch.setattr(menus, "MENU_STORE_FILE", tmp_path / "menus.json")
    monkeypatch.setattr(users, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    books.save_cookbooks(dict(cookbooks=[book, dict(book, id="other")]))
    users.save_users({"users": [dict(user_id="studio", email="studio@example.org",
                                     username="studio", account_status="active")]})
    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as session_client:
        with session_client.session_transaction() as state:
            state["user_id"] = "studio"
        session_client.environ_base["HTTP_X_REQUESTED_WITH"] = "fetch"
        yield session_client


def test_curation_checks_membership_and_source_prices(book, monkeypatch):
    rows = studio.catalog(book)
    result = dict(theme="midnight", paper="#000000", dishes=[
        dict(recipe=2, estimate="$90", name="Invented"), dict(recipe=3, estimate="$19")])
    monkeypatch.setattr(studio, "complete", lambda *args: result)
    draft = studio.compose(book, rows, dict(mode="design", theme="forest"))
    assert draft["theme"] == "forest" and not draft["paper"]
    assert [(d["name"], d["price"], d["origin"]) for d in draft["dishes"]] == [
        ("Curry", "$17", "source"), ("Sushi", "$19", "estimate")]
    result.update(dishes=[dict(recipe=4)])
    with pytest.raises(ValueError):
        studio.compose(book, rows, dict(mode="surprise"))
    with pytest.raises(ValueError):
        studio.compose(book, rows, dict(mode="design", selection=["unknown"]))
    result.update(dishes=[dict(recipe=1)])
    draft = studio.compose(book, rows, dict(mode="design", selection=[list(rows)[2]]))
    assert draft["dishes"][0]["name"] == "Sushi"


def test_suggest_experience_uses_current_cookbook_and_selection(client, book, monkeypatch):
    path = "/cookbooks/vel/menu-builder/studio/suggest"
    requests = []

    def suggest(action, system, body):
        assert action == "suggest"
        requests.append(json.loads(body))
        return {"brief": "Serve [[1]] by candlelight."}

    monkeypatch.setattr(studio, "complete", suggest)
    page = client.get("/cookbooks/vel/menu-builder?from=linked").get_data(as_text=True)
    assert "Suggest a dining experience" in page and "in Vel Asian Cuisine" in page
    response = client.post(path, json={"selection": None})
    assert response.get_json() == {"brief": "Serve Curry by candlelight."}
    assert response.cache_control.private and response.cache_control.no_store
    assert requests[0]["cookbook"] == "Vel Asian Cuisine"
    assert [row[1] for row in requests[0]["catalog"]] == ["Curry", "Curry", "Sushi"]
    sushi = list(studio.catalog(book))[2]
    response = client.post(path, json={"selection": [sushi, sushi], "catalog": [["Unrelated dish"]]})
    assert response.get_json() == {"brief": "Serve Sushi by candlelight."}
    assert requests[1]["catalog"] == [[1, "Sushi", "Dinner", "", ""]]
    assert requests[1]["selected"] and not requests[0]["selected"]
    assert not menus.load_menu_store()["menus"]

    for selection in (["unknown"], [sushi, "unknown"], [], "invalid", [None]):
        assert client.post(path, json={"selection": selection}).status_code == 400
    assert client.post(path, json={}, headers={"X-Requested-With": ""}).status_code == 403
    assert client.post(path.replace("/vel/", "/missing/"), json={}).status_code == 404
    assert len(requests) == 2


def test_experience_checks_ingredients_and_model_references(book, monkeypatch):
    book["recipes"][2].update(description="Hand rolled", sections={"Filling": [{"name": "cucumber"}]})
    rows = studio.catalog(book)
    data = {"selection": [list(rows)[2]]}
    result = {}

    def suggest(action, system, body):
        assert json.loads(body)["catalog"] == [[1, "Sushi", "Dinner", "Hand rolled", "cucumber"]]
        return result

    monkeypatch.setattr(studio, "complete", suggest)
    for text in (None, 123, "", "Try something.", "[[0]]", "[[2]]", "[[1]] [[x]]", "[[1]]" + "x" * 2400):
        result["brief"] = text
        with pytest.raises(ValueError):
            studio.suggest_experience(book, rows, data)
    with pytest.raises(ValueError, match="Add recipes"):
        studio.suggest_experience(book, {}, {})


def test_original_price_and_name_ties(book):
    rows = studio.catalog(book)
    original = studio.from_cookbook(book, rows)
    assert [d["price"] for d in original["dishes"]] == ["$17", "", "$12"]
    data = dict(dishes=[dict(section="Mains", name="Curry", price="$17.00"),
                        dict(section="Sides", name="Curry"), dict(name="Missing item", price="€7")])
    first, ambiguous, missing = studio.match_original(data, book, rows)["dishes"]
    assert first["recipe"] == list(rows)[1] and first["price"] == "$17.00"
    assert not ambiguous["recipe"] and not ambiguous["price"]
    assert not missing["recipe"] and missing["price"] == "€7" and missing["check"]


def test_import_skips_empty_dividers_only(book):
    dishes = [dict(name="   --", price=0.0), dict(name=" — ", price="$0.00"), dict(name="- -"),
              dict(name="Sushi", price="$0.00"), dict(name="Stir-fry", price=""),
              dict(name="--", description="Special of the day"), dict(name="--", price="$8")]
    draft = studio.match_original(dict(dishes=dishes), book, studio.catalog(book))
    assert [row["name"] for row in draft["dishes"]] == ["Sushi", "Stir-fry", "--", "--"]
    assert draft["dishes"][0]["recipe"]
    with pytest.raises(ValueError, match="No dishes"):
        studio.match_original(dict(dishes=dishes[:3]), book, studio.catalog(book))
    book["recipes"].append(dict(name="--", menu_price="0", menu_section="Lunch", url="https://example.org/d"))
    assert len(studio.catalog(book)) == 3


def test_cartana_reconstruction_drops_dividers_before_linking(monkeypatch, book):
    url = "https://example.org/rs/menu_home.action?resInput=RES4902"
    feed = [{"menu": {"menuId": "MEN1", "menuData": {"enMenuTitle": "Dinner"}},
             "itemList": [{"menuItemData": {"enItemTitle": name}, "price": price}
                          for name, price in [("Curry", 17), ("   --", 0.0), ("   --", 0.0), ("Sushi", 0.0)]]}]

    feed[0]["menu"]["menuData"]["enMenuText"] = "Served with rice."
    first = feed[0]["itemList"][0]
    first.update(menuItemId="MIT1", isSpicy=True)
    first["menuItemData"]["itemLabel"] = "D1"

    def fetch(url, *, post=None):
        if post:
            return url, "application/json", json.dumps(feed).encode()
        return url, "text/html", b"<h1>Menu</h1>"

    monkeypatch.setattr(sources, "fetch", fetch)
    monkeypatch.setattr(sources.branding, "analyze_website",
                        lambda *args: dict(brand=studio.identity.profile(dict(columns=2))))
    recipes = studio.catalog(book)
    draft = sources.reconstruct(book, recipes, url, [])
    assert [(item["name"], item["recipe"]) for item in draft["dishes"]] == [
        ("Curry", list(recipes)[1]), ("Sushi", list(recipes)[2])]
    assert draft["sectionDetails"] == [dict(name="Dinner", note="Served with rice.", image="")]
    curry, sushi = draft["dishes"]
    assert curry["spicy"] and curry["code"] == "D1" and not curry["breakBefore"]
    assert sushi["breakBefore"] and not sushi["spicy"] and not sushi["code"]


def test_refinement_keeps_source_and_unmentioned_dishes(book, monkeypatch):
    rows = studio.catalog(book)
    before = studio.from_cookbook(book, rows)
    patch = dict(accent="#9e4328", changes=[dict(dish=1, description="Ginger curry", estimate="$70")])
    monkeypatch.setattr(studio, "complete", lambda *args: patch)
    after = studio.compose(book, rows, dict(mode="refine", brief="Red accent and shorter copy", draft=before))
    assert after["accent"] == "#9e4328"
    assert after["dishes"][0]["price"] == "$17"
    assert after["dishes"][0]["description"] == "Ginger curry"
    assert after["dishes"][1:] == before["dishes"][1:]


def test_save_reopen_ownership_conflict_and_import_permissions(client):
    path = "/cookbooks/vel/menu-builder/studio/"
    for action in ("import", "artwork", "brand"):
        assert client.post(path + action, data={"photos": (BytesIO(b"test"), "photo.jpg")}).status_code == 403
    draft = client.post(path + "original", json={}).get_json()["draft"]
    draft["dishes"][1].update(price="$8", origin="estimate", code="D2", spicy=True, breakBefore=True)
    draft.update(address="Main Street", phone="555-0100", cuisine="Japanese",
                 sectionDetails=[dict(name="Dinner", note="Served with rice.", image="")])
    draft.update(width=11.81102, height=7.87402, unit="mm")
    studio.identity.apply_profile(draft, studio.identity.profile(dict(body="Verdana", columns=2, flow="rows")))
    saved = client.post(path + "save", json={"draft": draft}).get_json()
    detail = menus.get_menu(saved["id"])
    assert studio.saved_draft(detail) == draft
    assert len({r["recipe_url"] for r in detail["items"]}) == 3
    assert client.get("/menus/" + saved["id"] + "/edit").location.endswith("menu=" + saved["id"])
    payload = dict(saved, draft=dict(draft, title="Dinner"))
    assert client.post("/cookbooks/other/menu-builder/studio/save", json=payload).status_code == 400
    assert client.post(path + "save", json=payload).status_code == 200
    assert client.post(path + "save", json=payload).status_code == 400
    assert len(menus.load_menu_store()["menus"]) == 1
    draft["dishes"][0]["recipe"] = "forged"
    assert client.post(path + "save", json={"draft": draft}).status_code == 400
    assert client.get("/cookbooks/other/menu-builder?menu=" + saved["id"]).status_code == 404
    assert client.get("/cookbooks/vel/menu-builder?menu=" + saved["id"]).status_code == 200


def test_source_reading_follows_menu_and_rejects_private_targets(monkeypatch, book):
    with pytest.raises(ValueError):
        sources.fetch("http://127.0.0.1/")
    with pytest.raises(ValueError):
        sources.attachment(b"not a valid image")
    pages = {"https://example.org": b'<a href="/menu">Our menu</a>',
             "https://example.org/menu": b'<h1>Dinner Menu</h1><p>House curry $17</p>'}
    monkeypatch.setattr(sources, "fetch", lambda url: (url, "text/html", pages[url]))

    def read(action, system, body):
        assert "House curry" in body
        return dict(dishes=[dict(name="Curry", section="Dinner", price="$17")])
    monkeypatch.setattr(studio, "complete", read)
    draft = sources.reconstruct(book, studio.catalog(book), "https://example.org", [])
    assert draft["dishes"][0]["recipe"] == list(studio.catalog(book))[1]
