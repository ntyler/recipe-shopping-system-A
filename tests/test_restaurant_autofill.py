"""Draft scans in a temporary account, without network, model charges or live restaurant writes."""
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from pypdf import PdfWriter

from PushShoppingList.services import restaurant_autofill_service as draft
from test_recipe_pdf_library import signed_in
from test_restaurant_sources import store_file
from test_restaurant_usage_loading import restaurant_app
from test_cookbook_restaurant_picker import cookbook_client, library, rules_app

API = "/api/recipe/restaurants/autofill"
SITE = "https://basil.example/"
BUSINESS = {
    "@type": "Restaurant", "name": "Basil & Rye", "url": SITE,
    "telephone": "(317) 555-0141", "hasMenu": "/menu",
    "address": {"streetAddress": "25 Market St", "addressLocality": "Indianapolis",
                "addressRegion": "IN", "postalCode": "46204", "addressCountry": "US"},
    "openingHours": ["Mo-Fr 11:00-21:00", "Sa 12:00-22:00", "Su Closed"],
    "aggregateRating": {"ratingValue": "4.6", "reviewCount": "318"},
    "sameAs": ["https://instagram.com/basilrye"],
    "pickupAvailable": True, "deliveryAvailable": False,
}
READING = {
    "restaurant_name": "Basil & Rye", "website_url": SITE, "phone": "3175550141",
    "rewards_promotions": "Earn one point per dollar", "promotions": ["Friday lunch special"],
    "uncertain": ["promotions"], "rating": 4.7, "rating_count": 319,
}


def page(url, **kwargs):
    if "branches" in url:
        data = [BUSINESS, {**BUSINESS, "telephone": "3175550192",
                          "address": {**BUSINESS["address"], "streetAddress": "45 Main St"}}]
    else:
        data = BUSINESS
    return ('<script type="application/ld+json">' + json.dumps(data) + '</script>'
            '<a href="https://www.doordash.com/store/basil-42">Order delivery</a>'), {"url": url}


def png():
    stream = BytesIO()
    Image.new("RGB", (160, 80), "green").save(stream, "PNG")
    stream.seek(0)
    return stream


@pytest.fixture
def sources(monkeypatch):
    paths = []
    def vision(path, prompt, action):
        assert Path(path).read_bytes().startswith(b"\x89PNG")
        assert "Never invent" in prompt and action == "restaurant-autofill"
        paths.append(Path(path))
        return SimpleNamespace(ok=True, text=json.dumps({"locations": [READING]}))
    monkeypatch.setattr(draft.scan, "fetch_public_restaurant_page", page)
    monkeypatch.setattr(draft.extract, "call_openai_vision_image", vision)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return paths


def test_url_and_upload_are_draft_only(restaurant_app, sources):
    client = signed_in(restaurant_app, "user-a")
    saved = store_file().read_bytes()
    result = client.post(API, json={"url": "basil.example"})
    assert result.status_code == 200 and result.cache_control.no_store
    fields, = result.json["locations"]
    assert fields["restaurant_name"]["value"] == "Basil & Rye"
    assert fields["phone"]["value"] == "+13175550141"
    assert fields["city"]["confidence"] == "High"
    assert fields["weekly_hours"]["value"]["sunday"]["closed"]
    assert fields["menu_url"]["value"] == SITE + "menu"
    assert fields["ordering_provider_urls"]["value"][0]["provider"] == "doordash"
    assert fields["social_urls"]["value"] == BUSINESS["sameAs"]
    assert fields["rating"]["value"] == 4.6
    result = client.post(API, data={"file": (png(), "clipboard.png")})
    assert result.status_code == 200, result.json
    fields, = result.json["locations"]
    assert fields["promotions"]["confidence"] == "Low"
    assert fields["rating_count"]["value"] == 319
    assert fields["website_url"]["value"] == SITE
    assert len(sources) == 1 and not sources[0].exists()
    assert store_file().read_bytes() == saved


def test_scoped_duplicates_and_public_rating(restaurant_app):
    client = signed_in(restaurant_app, "user-a")
    original = store_file().read_bytes()
    payload = {"restaurant_name": "Test Restaurant"}
    found = client.post("/api/recipe/restaurants/check-duplicates", json=payload)
    assert found.json["matches"] == ["Test Restaurant"]
    assert store_file().read_bytes() == original
    assert client.post("/api/recipe/restaurants", json=payload).status_code == 409
    payload.update(restaurant_name="Basil & Rye", restaurant_rating="2", restaurant_public_rating="4.7",
                   restaurant_public_rating_count="319")
    response = client.post("/api/recipe/restaurants", json=payload)
    assert response.status_code == 201, response.json
    obj = response.json["restaurant"]
    for key, value in payload.items():
        assert obj[key] == value
    assert client.patch("/api/recipe/restaurants/" + obj["restaurant_id"],
                        json={**payload, "restaurant_public_rating": "6"}).status_code == 400


def test_branches_are_separate(sources):
    a, b = draft.autofill(url=SITE + "branches")["locations"]
    assert a["phone"]["value"] != b["phone"]["value"]
    assert a["street_address"]["value"] == "25 Market St"
    assert b["street_address"]["value"] == "45 Main St"
    assert "ordering_provider_urls" not in b


def cartana_source(url, **kwargs):
    if url.endswith("getCompanyInfo_home.action"):
        assert kwargs["public_json"]
        def branch(key, name, address):
            return {
                "restaurantId": key,
                "resObj": {
                    "restaurant": {"name": name, "restaurantId": key, "addr1": address, "addr2": "Suite A",
                                   "city": "Portland", "state": "OR", "zip": "97201", "countryCd": "US"},
                    "restaurantDetail": {
                        "phone": "5035550132", "pickup": True, "delivery": False, "iconImage": "1",
                        "dinnerHours": [
                            {"operationDay": day, "status": status,
                             "startTime": {"hour": 12, "minute": 0, "amOrPm": "pm"},
                             "endTime": {"hour": 9, "minute": 30, "amOrPm": "pm"}}
                            for day, status in (("Mon", "opens"), ("Sun", "closed"))
                        ],
                    },
                    "useDeliveryService": "Y", "useOnlineOrderService": "Y", "useIPayService": "Y",
                    "useCRMService": "Y",
                },
                "globalDeliveryInfo": {"deliveryPosOnly": "N"},
                "resReward": {"status": "ACTIVE", "packageData": {"earningRate": 4, "minimumPurchase": 20}},
            }
        return json.dumps({
            "hostName": "basil.example",
            "restaurantList": [branch("RES11", "North", "8 Fir St"), branch("RES12", "South", "19 Pine St")],
            "websiteConfigList": [{"websiteData": {"websiteFeatureConfig": {"deliveryOrderAvailable": False}}}],
        }), {"url": url}
    return ('<script>showHeaderAndFooter("null"); var list = companyInfo.restaurantList;</script>'
            '<div id="termsModal">Delivery available. Cartana rewards terms and conditions.</div>'), {"url": url}


def test_dynamic_location_and_refresh_use_the_same_public_record(monkeypatch):
    monkeypatch.setattr(draft.scan, "fetch_public_restaurant_page", cartana_source)
    monkeypatch.setattr(draft, "send_menu_fact_prompt_to_openai", lambda *a: pytest.fail("No AI needed"))
    url = SITE + "rs/menu_home.action?resInput=RES12"
    fields, = draft.autofill(url=url)["locations"]
    assert fields["restaurant_name"]["value"] == "South"
    assert fields["street_address"]["value"] == "19 Pine St Suite A"
    assert fields["country"]["value"] == "US"
    assert fields["phone"]["value"] == "+15035550132"
    assert fields["menu_url"]["value"] == url
    hours = fields["weekly_hours"]["value"]
    assert hours["monday"]["ranges"] == [{"opens": "12:00", "closes": "21:30"}]
    assert hours["sunday"] == {"closed": True, "ranges": []}
    assert fields["delivery"]["confidence"] == "Low"
    assert fields["pickup"]["value"] and fields["online_payment"]["value"]
    assert "4%" in fields["rewards_promotions"]["value"]
    assert "Cartana" not in fields["rewards_promotions"]["value"]
    assert fields["ordering_provider_urls"]["value"][0]["url"] == url
    assert fields["image_url"]["value"].startswith(SITE + "rs/imageDownloadAction.action?")
    result = draft.scan.scan_restaurant_information({"restaurant_name": "South", "source_menu_url": url})
    assert result["fields"]["city"]["recommended"]["value"] == "Portland"
    assert len(draft.autofill(url=SITE + "rs/index_home.action")["locations"]) == 2
    with pytest.raises(draft.scan.RestaurantFetchError, match="location"):
        draft.autofill(url=SITE + "rs/menu_home.action?resInput=RES999")


def test_sparse_menu_checks_same_site_contact_and_ignores_terms(monkeypatch):
    seen = []
    def sparse(url, **kwargs):
        seen.append(url)
        if url == SITE + "contact":
            return page(url)
        return ('<a href="https://other.example/hours">Hours</a><a href="/contact">Contact</a>'
                '<div id="termsModal">Rewards terms and conditions apply</div>'), {"url": url}
    monkeypatch.setattr(draft.scan, "fetch_public_restaurant_page", sparse)
    fields, = draft.autofill(url=SITE + "menu")["locations"]
    assert seen == [SITE + "menu", SITE + "contact"]
    assert fields["restaurant_name"]["value"] == "Basil & Rye"
    assert fields["phone"]["source"] == SITE + "contact"
    assert "rewards_promotions" not in fields


def test_contact_page_does_not_cross_locations(monkeypatch):
    def sparse(url, **kwargs):
        if url == SITE + "contact":
            return page(url)
        return '<a href="tel:5035550100">Call</a><a href="/contact">Contact</a>', {"url": url}
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(draft.scan, "fetch_public_restaurant_page", sparse)
    fields, = draft.autofill(url=SITE + "menu")["locations"]
    assert fields["phone"]["value"] == "+15035550100"
    assert "street_address" not in fields


def test_direct_menu_image_uses_bounded_reader_and_never_caches_it(monkeypatch):
    image = png().getvalue()
    class Response:
        url = SITE + "menu.png"
        headers = {"content-type": "image/png"}
        is_redirect = is_permanent_redirect = False
        status_code = 200
        def raise_for_status(self): pass
        def close(self): pass
        def iter_content(self, **kwargs): yield image
    monkeypatch.setattr(draft.scan, "_public_http_url", lambda url: url)
    monkeypatch.setattr(draft.scan, "_robots_allowed", lambda url: True)
    monkeypatch.setattr(draft.scan.requests, "get", lambda *args, **kwargs: Response())
    monkeypatch.setattr(draft, "_read_document", lambda data: json.dumps({"locations": [READING]}) if data == image else "")
    fields, = draft.autofill(url=Response.url)["locations"]
    assert fields["menu_url"]["value"] == Response.url
    assert fields["restaurant_name"]["value"] == READING["restaurant_name"]
    assert Response.url not in draft.scan._PAGE_CACHE


def test_plain_pages_and_missing_ai(sources, monkeypatch):
    html = '<h1>Thyme Kitchen</h1><a href="tel:3175550155">Phone</a><p>Fresh lunch served daily.</p>'
    monkeypatch.setattr(draft.scan, "fetch_public_restaurant_page", lambda url, **kwargs: (html, {"url": url}))
    fields, = draft.autofill(url=SITE)["locations"]
    assert fields["phone"]["value"] == "+13175550155"
    assert fields["restaurant_name"]["confidence"] == "Medium"
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setattr(draft, "send_menu_fact_prompt_to_openai", lambda *args: json.dumps({
        "locations": [{"restaurant_name": "Thyme Kitchen", "pickup": True, "phone": "3175550110"}],
    }))
    fields, = draft.autofill(url=SITE)["locations"]
    assert fields["pickup"]["value"] is True
    assert fields["phone"]["value"] == "+13175550155"


def test_failed_image_reader_is_cleaned_up(restaurant_app, monkeypatch):
    paths = []
    def fail(path, *_):
        paths.append(path)
        raise RuntimeError("private provider diagnostics")
    monkeypatch.setattr(draft.extract, "call_openai_vision_image", fail)
    response = signed_in(restaurant_app, "user-a").post(API, data={"file": (png(), "screenshot.png")})
    assert response.status_code == 422 and "private provider" not in response.json["error"]
    assert len(paths) == 1 and not paths[0].exists()


def test_pdf_and_untrusted_results(restaurant_app, monkeypatch):
    seen = []
    def reader(prompt, path, mime, filename, profile):
        seen.append(Path(path))
        assert profile == "facts" and mime == "application/pdf"
        return json.dumps({"locations": [{"restaurant_name": "Pesto", "website_url": "javascript:void(1)",
                                        "pickup": False, "rating": 9, "rating_count": -42,
                                        "restaurant_rating": 5, "ordering_provider_urls": ["file:///tmp/foo"]}]})
    monkeypatch.setattr(draft.extract, "send_menu_file_prompt_to_openai", reader)
    pdf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(pdf)
    pdf.seek(0)
    client = signed_in(restaurant_app, "user-a")
    result = client.post(API, data={"file": (pdf, "a.pdf")})
    fields, = result.json["locations"]
    assert set(fields) == {"restaurant_name", "pickup"}
    assert fields["pickup"]["value"] is False
    assert not seen[0].exists()


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost/", "data:text/plain,hello", "https://me:p@site.test"])
def test_bad_sources(restaurant_app, url):
    client = signed_in(restaurant_app, "user-a")
    assert client.post(API, json={"url": url}).status_code == 422
    assert client.post(API, data={"file": (BytesIO(b"bad"), "menu.png")}).status_code == 422


def test_autofill_in_browser(restaurant_app, sources):
    from test_ingredient_image_lightbox import run_browser
    client = signed_in(restaurant_app, "user-a")
    cookie = client.get_cookie(restaurant_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "restaurant_autofill.cjs"
    result = run_browser(restaurant_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value},
    })
    assert result["errors"] == []
    assert len(sources) == 1 and not sources[0].exists()
    stored = json.loads(store_file().read_text())["restaurants"]
    assert len(stored) == 3
    assert stored[-1]["public_rating"] == "4.7"
    assert stored[-1]["restaurant_name"] == "Basil & Rye"


def test_autofill_from_cookbooks(library, rules_app, sources):
    from test_ingredient_image_lightbox import run_browser
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "restaurant_autofill.cjs"
    original = store_file().read_bytes()
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value}, "cookbooks": True,
    })
    assert result["errors"] == []
    assert store_file().read_bytes() == original
