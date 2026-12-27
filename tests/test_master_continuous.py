"""The initial registry and its later batches share the same visibility rules."""

import json
from pathlib import Path

from bs4 import BeautifulSoup
import pytest

from PushShoppingList.services import recipe_master_data_service as md
from test_ingredient_image_lightbox import run_browser
from test_recipe_master_data_routes import configure_master_data_app, sign_in


@pytest.fixture(params=["ingredients", "equipment"])
def registry(request, monkeypatch, tmp_path):
    app, _, _ = configure_master_data_app(monkeypatch, tmp_path)
    table = request.param
    with md.recipe_master_connection() as db:
        ids = [str(md.upsert_master_record(db, table, "user-a", f"Sample {i:03d}")["id"])
               for i in range(55)]
        other = str(md.upsert_master_record(db, table, "user-b", "Private item")["id"])
    client = app.test_client()
    sign_in(client, "user-a")
    return client, "/admin/master-data/" + table, ids, other


def records(response):
    assert response.status_code == 200
    return BeautifulSoup(response.data, "html.parser")


def row_ids(page):
    return [row["data-master-record-id"] for row in page.select("[data-master-record-id]")]


def test_continuous_manifest_and_filtered_batches(registry):
    client, path, ids, other = registry
    page = records(client.get(path + "?sort=name_asc"))
    slots = [row["data-master-slot"] for row in page.select("[data-master-slot]")]
    assert slots and row_ids(page) and row_ids(page) + slots == ids
    assert page.select_one("[data-library-status]")["data-total"] == str(len(ids))
    assert page.select_one("[data-master-pagination]").has_attr("hidden")
    assert not page.select_one("[data-master-slot] :is(button, input, select)")

    header = {"X-Master-Row-Ids": ",".join(slots + [other])}
    response = client.get(path + "?limit=all&sort=name_asc", headers=header)
    fragment = records(response)
    assert not fragment.select("html, [data-master-slot]")
    assert response.cache_control.private and response.cache_control.no_store
    assert row_ids(fragment) == slots
    assert b"Private item" not in response.data
    assert row_ids(records(client.get(path + "?search=054", headers=header))) == [ids[-1]]
    assert row_ids(records(client.get(path + "?search=054"))) == [ids[-1]]


def test_continuous_preserves_pages_and_exact_links(registry):
    client, path, ids, _ = registry
    query = "?sort=name_asc&limit=50&page=2"
    page = records(client.get(path + query))
    assert row_ids(page) == ids[50:]
    assert not page.select("[data-master-slot]")
    assert not page.select_one("[data-master-pagination]").has_attr("hidden")
    param = "edit_equipment_id" if path.endswith("equipment") else "edit_ingredient_id"
    assert row_ids(records(client.get(path + "?" + param + "=" + ids[-1]))) == [ids[-1]]
    for invalid in ("", "1,1", "a", "-2", "9223372036854775808", ",".join(ids)):
        assert client.get(path, headers={"X-Master-Row-Ids": invalid}).status_code == 400


def test_continuous_browser(monkeypatch, tmp_path):
    app, _, _ = configure_master_data_app(monkeypatch, tmp_path)
    with md.recipe_master_connection() as db:
        for table in ("ingredients", "equipment"):
            for i in range(113):
                md.upsert_master_record(db, table, "user-a", f"Sample {i:03d}")
    client = app.test_client()
    sign_in(client, "user-a")
    cookie = client.get_cookie(app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "master_continuous.cjs"
    result = run_browser(app, f"require({json.dumps(str(script.resolve()))})",
                         dict(name=cookie.key, value=cookie.value))
    assert result["errors"] == []
