"""Store selection operates on an isolated catalog, shopping list and saved offers."""
import json
from pathlib import Path

import pytest
from flask import session

from test_price_comparison import (
    prices,
    shop,
    packages,
    kitchen,
    studio,
    wheat_recipe,
    reviewed,
    recipe_client,
    rules_app,
    run_browser,
    post,
    history,
    pc,
    API,
    index,
    products,
)
from test_purchase_history_selection import HEAD
from PushShoppingList.services import store_settings_service as settings, store_directory_service as directory

BULK = "/api/stores/bulk-enabled"
CATALOG = "/api/stores/catalog"


@pytest.fixture
def directory_shop(prices, monkeypatch):
    stores = {
        key: dict(label=key.title(), url="https://example.org/search?q=")
        for key in ("market", "grocer", "orchard", "farm")
    }
    stores["farm"]["url"] = ""
    stores.update({f"s{i}": dict(label=f"Market {i:04}", url="https://example.org") for i in range(996)})
    with prices.app.test_request_context("/"):
        session["user_id"] = "user-a"
        settings.save_store_settings(dict(stores=stores, enabled_stores=["market", "orchard"]))
    monkeypatch.setattr(pc.shop, "load_store_settings", settings.load_store_settings)
    monkeypatch.setattr(
        products, "grab_best_products", lambda **kw: pytest.fail("Unexpected provider request")
    )
    return prices


def test_store_batch(directory_shop):
    c = directory_shop.client
    before = c.get(CATALOG).json
    payload = dict(keys=["market", "grocer", "farm"], previously_enabled=["market"], enabled=True)
    assert c.post(BULK, json=payload).status_code == 403
    assert c.post(BULK + "?viewer_user_id=someone-else", headers=HEAD, json=payload).status_code in (403, 409)
    for invalid in [
        dict(keys=[]),
        dict(keys=["market", "market"]),
        dict(enabled=1),
        dict(previously_enabled=["other"]),
        dict(keys=[{}]),
    ]:
        assert c.post(BULK, headers=HEAD, json={**payload, **invalid}).status_code == 400
    for stale in [dict(keys=["market", "deleted"]), dict(previously_enabled=[])]:
        assert c.post(BULK, headers=HEAD, json={**payload, **stale}).status_code == 409
    assert c.get(CATALOG).json == before
    resp = c.post(BULK, headers=HEAD, json=payload)
    assert resp.status_code == 200, resp.data
    assert resp.json["enabled"] == ["market", "orchard", "grocer", "farm"]
    history(c, resp, "undo")
    assert c.get(CATALOG).json == before
    history(c, resp, "redo")
    assert c.get(CATALOG).json["enabled"] == resp.json["enabled"]
    res = c.post(BULK, headers=HEAD, json=dict(payload, previously_enabled=payload["keys"], enabled=False))
    assert res.json["enabled"] == ["orchard"]
    assert c.get(CATALOG).json["rows"] == before["rows"]


def test_shortcuts(directory_shop, monkeypatch):
    monkeypatch.setattr(directory, "load_home_address", lambda: dict(full_address="Here"))
    monkeypatch.setattr(
        directory,
        "load_nearest_store_results",
        lambda: dict(
            home_address="Here",
            search_radius_miles=4,
            store_locations={
                "market": dict(
                    distance_miles=6, nearby_locations=[dict(distance_miles=3, pickup_enabled=True)]
                ),
                "grocer": dict(
                    distance_miles=7,
                    delivery_available=True,
                    pickup_enabled=True,
                    pickup_status="Assumed pickup-capable",
                ),
            },
        ),
    )
    data = directory_shop.client.get("/api/stores/selection-info").json
    assert data["radius"] == 4
    assert data["flags"]["market"] == dict(nearby=True, pickup=True, priced=True)
    assert data["flags"]["grocer"] == dict(nearby=False, delivery=True, priced=True)
    assert data["flags"]["farm"] == dict(priced=False)
    monkeypatch.setattr(directory, "load_home_address", lambda: dict(full_address="Elsewhere"))
    assert directory_shop.client.get("/api/stores/selection-info").json["flags"]["market"] == dict(
        priced=True
    )


def test_temporary_store_prices(directory_shop, monkeypatch):
    c = directory_shop.client
    normal = index(c)
    assert [s["key"] for s in normal["stores"]] == ["market", "orchard"]
    for invalid in [[], ["market", "market"], ["invalid"], "market", None, [{}]]:
        post(c, dict(action="price_index", store_keys=invalid), 400)
    keys = ["grocer", "farm"]
    result = post(c, dict(action="price_index", store_keys=keys)).json
    assert result["scoped"] and all(not s["enabled"] for s in result["stores"])
    assert result["stores"][0]["refreshable"] and not result["stores"][1]["refreshable"]
    assert all(v["store"] == "grocer" for r in result["items"] for v in r["offers"])
    rows = {r["name"]: r for r in result["items"]}
    assert rows["Flour"]["manual"] and rows["Sugar"]["covered"]
    row = rows["Rice"]
    other = next(r for r in normal["items"] if r["name"] == "Rice")
    entry = dict(key=row["key"], offer=row["offers"][0]["id"], count=1)
    body = dict(
        action="price_review",
        list=result["active"],
        version=result["version"],
        store_keys=keys,
        entries=[entry],
    )
    post(c, dict(body, entries=[dict(entry, offer=other["offers"][0]["id"])]), 400)
    post(c, dict(body, store_keys=["market"]), 409)
    review = post(c, body).json
    assert review["total"] == 550
    assert c.get(CATALOG).json["enabled"] == ["market", "orchard"]
    post(c, dict(body, action="price_apply", token=review["token"]))
    saved = [b["pick"] for b in c.get(API + "&view=cart").json["balances"] if "pick" in b]
    assert [(p["name"], p["store"]) for p in saved] == [("Rice", "grocer")]
    current = post(c, dict(action="price_index", store_keys=keys)).json
    called = []

    def refresh(items, *, comparison_only, store_keys):
        assert comparison_only
        called.append((items, store_keys))
        return dict(results=[])

    monkeypatch.setattr(products, "grab_best_products", refresh)
    lookup = dict(
        action="price_refresh",
        keys=[row["key"]],
        list=result["active"],
        store_keys=keys,
        version=current["version"],
    )
    post(c, lookup, 400)
    assert not called
    post(c, dict(lookup, confirm=True))
    assert called == [(["Rice"], ["grocer"])]
    assert c.get(CATALOG).json["enabled"] == ["market", "orchard"]


def test_refresh_downloads_only_selected_store(prices, monkeypatch):
    """Stop at the real download plan, before any geocoding or network calls."""
    stores = {key: dict(label=key, url="https://example.org/?q=") for key in ("market", "grocer")}
    monkeypatch.setattr(
        products, "load_store_settings", lambda: dict(stores=stores, enabled_stores=["market"])
    )
    build = products.build_product_download_plan
    planned = []

    class PlanReady(Exception):
        pass

    def inspect_plan(*args, **kwargs):
        planned.extend(build(*args, **kwargs))
        raise PlanReady

    monkeypatch.setattr(products, "build_product_download_plan", inspect_plan)
    with prices.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with pytest.raises(ValueError):
            products.grab_best_products(items=["Rice"], store_keys=["grocer"])
        with pytest.raises(PlanReady):
            products.grab_best_products(items=["Rice"], comparison_only=True, store_keys=["grocer"])
    assert {job["store_key"] for job in planned} == {"grocer"}


def test_directory_selection_browser(directory_shop):
    cookie = directory_shop.client.get_cookie(directory_shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "store_selection.cjs"
    result = run_browser(
        directory_shop.app,
        f"require({json.dumps(str(script.resolve()))})",
        dict(cookie=dict(name=cookie.key, value=cookie.value)),
    )
    assert result["errors"] == []
