"""Restaurant identity, cover choices and cookbook usage before the first import."""
from io import BytesIO
import json
from pathlib import Path

from flask import session
from PIL import Image
import pytest

from PushShoppingList.routes import main_routes as routes
from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from PushShoppingList.services import restaurant_details_fetch_service as fetch
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, cover_provider, rules_app


DETAIL = "/sections/cookbooks?view=cards&id=vel-asian-cuisine"
USAGE = "/api/recipe/restaurant-usage?restaurant_id=vel&progressive=1"
SITE = "https://example.test/"


@pytest.fixture
def vel(cookbook_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({
            "restaurants": [dict(id="vel", restaurant_name="Vel Asian Cuisine",
                                 restaurant_website_url=SITE, city="Indianapolis", state="IN",
                                 cuisine_tags=["Asian"], phone="3175550101",
                                 ordering_links=[{"provider": "other", "url": SITE + "order"}])],
            "menus": [dict(id="lunch", restaurant_id="vel", menu_title="Lunch specials")],
            "sections": [dict(id="main", menu_id="lunch", section_name="Mains")],
            "items": [dict(id="soup", menu_id="lunch", menu_section_id="main", item_name="Tom yum")],
        })
        catalog = books.load_cookbooks()
        catalog["cookbooks"].append(dict(id="vel-asian-cuisine", name="Vel-Asian-Cuisine",
                                         restaurant_id="vel", recipes=[]))
        books.save_cookbooks(catalog)

    def public_page(url, **kwargs):
        if url == SITE:
            return ('<meta property="og:image" content="/dish.jpg">'
                    '<img src="logo.png"><img src="dinner.jpg">'), {"url": SITE}
        assert url in (SITE + "dish.jpg", SITE + "dinner.jpg") and kwargs["document_limit"]
        image = BytesIO()
        Image.new("RGB", (640, 200), "navy" if "dish" in url else "green").save(image, "JPEG")
        return image.getvalue(), {"url": url}

    monkeypatch.setattr(fetch, "fetch_public_restaurant_page", public_page)
    return cookbook_client


def test_empty_book_uses_direct_link_and_private_cover_previews(vel, cover_provider):
    detail = vel.get(DETAIL).json
    assert not detail["book"]["menu"] and detail["cards"] == []
    assert detail["restaurant"]["name"] == "Vel Asian Cuisine"
    usage = vel.get(USAGE).json
    assert usage["recipe_count"] == 0 and usage["cookbook_count"] == 1
    banner = detail["banner"]
    preview = vel.post(banner["generate"], json={})
    assert preview.status_code == 200 and preview.cache_control.no_store
    prompt = cover_provider[0][1]
    assert "Vel Asian Cuisine, Asian" in prompt
    assert "317555" not in prompt and "example.test" not in prompt and "Indianapolis" not in prompt
    assert vel.post(banner["website"].replace("user-a", "user-b"), json={}).status_code == 403
    assert vel.post(banner["website"], json={"start": -1}).status_code == 400
    first = vel.post(banner["website"], json={"url": "https://unrelated.test/"})
    assert first.mimetype == "image/webp" and first.cache_control.no_store
    assert first.headers["X-Next-Image"] == "1"
    second = vel.post(banner["website"], json={"start": 1})
    assert second.mimetype == "image/webp" and second.data != first.data and "X-Next-Image" not in second.headers
    assert not vel.get(DETAIL).json["banner"]["cover"]
    assert vel.delete(banner["restaurantUrl"], json={"previous_id": "vel"}).status_code == 200
    assert vel.get(USAGE).json["cookbook_count"] == 0


def test_cover_uses_selected_menu_before_recipes_exist(vel, cover_provider):
    assert vel.put("/api/cookbooks/vel-asian-cuisine/restaurant-menu?viewer_user_id=user-a",
                   json=dict(menu_id="menu:lunch", previous_id=None)).status_code == 200
    data = vel.get(DETAIL).json
    assert not data["cards"] and data["book"]["menu"]
    assert vel.post(data["banner"]["generate"], json={}).status_code == 200
    assert "Tom yum" in cover_provider[0][1]


@pytest.fixture
def gallery(vel, monkeypatch):
    redirect = '<meta http-equiv="refresh" content="2; URL=../rs/index_home.action?pageType=D">'
    branches = [dict(restaurantId="RES12", resObj={
        "restaurant": {"name": "Vel Asian Cuisine"},
        "restaurantDetail": {"iconImage": "1", "imageList": ["1", "2", "2", "unsafe/id"]},
    })]
    original = fetch.fetch_public_restaurant_page

    def dynamic_site(url, **kwargs):
        if url == SITE:
            return redirect, {"url": SITE}
        if url == SITE + "rs/getCompanyInfo_home.action":
            assert kwargs["public_json"]
            return json.dumps({"restaurantList": branches}), {"url": url}
        for key, photo in (("2", "dish.jpg"), ("1", "dinner.jpg")):
            if url == SITE + f"rs/imageDownloadAction.action?imagesListIdIn={key}&restaurantIdIn=RES12&imageSize=large":
                return original(SITE + photo, **kwargs)
        pytest.fail(f"Unexpected gallery request {url}")

    monkeypatch.setattr(fetch, "fetch_public_restaurant_page", dynamic_site)
    return branches, redirect


def test_website_cover_matches_only_one_branch(vel, gallery):
    branches, redirect = gallery
    url = vel.get(DETAIL).json["banner"]["website"]
    first = vel.post(url, json={})
    assert first.mimetype == "image/webp" and first.headers["X-Next-Image"] == "1"
    assert vel.post(url, json={"start": 1}).mimetype == "image/webp"
    branches.append(dict(branches[0], restaurantId="RES13"))
    assert vel.post(url, json={}).status_code == 422
    assert not fetch.cartana_cover_urls(redirect, SITE, "https://other.test/rs/menu_home.action?resInput=RES12")
    photos = fetch.cartana_cover_urls(redirect, SITE, SITE + "rs/menu_home.action?resInput=RES12")
    assert len(photos) == 2 and "imagesListIdIn=2&restaurantIdIn=RES12" in photos[0]
    assert not vel.get(DETAIL).json["banner"]["cover"]


def test_zero_recipe_restaurant_in_browser(vel, rules_app, cover_provider, monkeypatch, gallery):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(routes, "cookbook_thumbnail", lambda *args: {"src": "/static/images/ai-pantry-home-hero__card.webp"})
    cookie = vel.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "empty_restaurant_cookbook.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["errors"] == []
    assert len(cover_provider) == 1
    usage = vel.get(USAGE).json
    assert usage["recipe_count"] == 1 and usage["cookbook_count"] == 1
