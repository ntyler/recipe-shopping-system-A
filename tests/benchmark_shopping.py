"""Opt-in local performance probes. Run from the repo root with pytest -s."""
import json
import subprocess
import threading
from pathlib import Path
from time import perf_counter

from flask import session
import pytest

from browser_queue import browser_env, browser_scenario
from PushShoppingList.services import recipe_edit_service as editor, recipe_url_service
from PushShoppingList.services import shopping_estimate_ai, recipe_quantity_service
from test_shopping_estimates import (ENDPOINT, shop, packages, kitchen, studio, wheat_recipe,
                                     rules_app, reviewed, recipe_client, shopping, run_browser)
from test_shopping_workspace import API, URL, ingredients
from test_ingredient_image_lightbox import playwright_runtime


def stage(shop, monkeypatch, count, size, *, browser=False):
    monkeypatch.setattr(shopping_estimate_ai, "suggest", lambda pending: ({}, ""))
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = editor.load_recipe_output(URL)
        records, names = {}, []
        for i in range(count):
            url = URL if i == 0 else f"https://example.com/dish{i}"
            title = ("Passion Fruit (Pitcher)", "Inca Kola")[i] if i < 2 else f"Dish {i}"
            parts = []
            if i < 2:
                parts.append(dict(ingredient="Lemon-lime soda", quantity="2" if i else "1",
                                  unit="" if i else "bottle", preparation="chilled", recipe_ingredient_id="soda"))
            for j in range(8):
                k = (i * 8 + j) % (size - 1)
                parts.append(dict(ingredient=f"Ingredient {k}", quantity=str(1 + k % 3),
                                  unit="" if k % 5 == 2 else ("cup" if k % 2 else "oz"),
                                  recipe_ingredient_id=f"ingredient-{k}"))
            data = dict(source_url=url, recipe_title=title, recipe_id=f"dish-{i}", ingredients=parts)
            if browser or i < 2:
                editor.save_recipe_output(url, dict(original, **data))
            else:
                # Model legacy JSON alongside editable records in the temporary workspace.
                path = recipe_quantity_service.OUTPUT_FOLDER / f"bench-{i}.json"
                path.write_text(json.dumps(data), encoding="utf-8")
            items = [part["ingredient"] for part in parts]
            names.extend(items)
            records[url] = dict(name=title, url=url, ingredients=items)
        recipe_url_service.save_recipe_urls(list(records))
        ingredients.save_recipe_ingredients(records)
        shopping.save_items(list(dict.fromkeys(names)))


@pytest.mark.parametrize("count", [9, 36, 72])
@browser_scenario()
def test_fresh_recipe_preview(shop, monkeypatch, count):
    """Three new Chrome processes per size. Report timings, don't gate CI on host speed."""
    from waitress.server import create_server
    from PushShoppingList.services.static_asset_service import warm_startup_resources

    stage(shop, monkeypatch, 82, 220, browser=True)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        url = "https://example.com/dish3"
        recipe = editor.load_recipe_output(url)
        rows = [dict(ingredient=f"Medium test ingredient {i}", quantity="3", unit="cup",
                     recipe_ingredient_id=f"part-{i}") for i in range(count)]
        editor.save_recipe_output(url, dict(recipe, ingredients=rows, cuisine_tags=["Peruvian"], meal_type="Dinner"))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    node, module = playwright_runtime()
    scenario = Path(__file__).with_name("browser").joinpath("fresh_recipe.cjs")
    warm_startup_resources(shop.app)
    server = create_server(shop.app, host="127.0.0.1", port=0, threads=8, map={})
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        result = subprocess.run(
            [node, str(scenario), module, f"http://127.0.0.1:{server.effective_port}"],
            env=browser_env(),
            input=json.dumps(dict(cookie=dict(name=cookie.key, value=cookie.value), url=url, count=count)),
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        print("Fresh Chrome ms", count, "ingredients", json.loads(result.stdout))
    finally:
        server.close()
        thread.join(timeout=5)


@pytest.mark.parametrize("repeat", range(6))
def test_browser(shop, monkeypatch, repeat):
    stage(shop, monkeypatch, 82, 220, browser=True)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser").joinpath("shopping_workspace.cjs").resolve()
    result = run_browser(shop.app, f"require({json.dumps(str(script))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="performance"))
    assert not result["errors"]
    print("Browser ms", repeat + 1, result["timings"])


@pytest.mark.parametrize("count,size", [(82, 220), (250, 500), (1000, 2000), (5000, 5000)])
def test_scale(shop, monkeypatch, count, size):
    stage(shop, monkeypatch, count, size)

    def measure(label, request):
        start = perf_counter()
        response = request()
        print("Server ms", count, size, label, round((perf_counter() - start) * 1000), "bytes", len(response.data))
        assert response.status_code == 200
        return response.json

    def cart():
        return shop.client.get(API + "&view=cart")

    first = measure("first cart", cart)
    assert len(first["rows"]) == size
    assert measure("repeat cart", cart)["rows"] == first["rows"]
    row = next(r for r in first["rows"] if r["name"].lower() == "lemon-lime soda")
    headers = {"X-CSRF-Token": first["csrf"]}
    target = dict(id=row["quantity_id"], version=row["quantity_version"], source=1, url=row["sources"][1]["url"])
    for action in ("locate", "locate", "review"):
        payload = dict(list="current", action=action, **(target if action == "locate" else {}))
        measure(action, lambda: shop.client.post(ENDPOINT, json=payload, headers=headers))
