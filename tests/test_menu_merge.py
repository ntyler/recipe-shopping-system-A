"""Selective merges use saved identities and never edit source versions or PDF history."""
import json
from pathlib import Path

from flask import session
import pytest

from PushShoppingList.services import menu_merge_service as merge, menu_comparison_service as diff
from PushShoppingList.services import menu_store_service as menus, menu_studio_service as studio
from PushShoppingList.services.menu_library_service import set_menu_link
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_comparison import versions
from test_menu_thumbnails import HEADERS, card
from test_mobile_cookbooks import cookbook_client, rules_app


def read(app, mid=None):
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        return studio.saved_draft(menus.get_menu(mid)) if mid else menus.load_menu_store()


def plan(client, pair, monkeypatch):
    monkeypatch.setattr(diff, "_positions", lambda *args: [])
    left, right = (card(client, mid) for mid in pair)
    stamps = [c["preview"].split("v=")[1] for c in (left, right)]
    response = client.get(left["compare"], query_string=dict(other=pair[1], v=stamps[0], other_v=stamps[1]))
    assert response.status_code == 200
    data = response.json
    by_kind = {c["kind"]: c["id"] for c in data["changes"]}
    def submit(*kinds, **overrides):
        body = dict(action="preview", selected=[by_kind[k] for k in kinds], other=pair[1],
                    versions=stamps, source="right", snapshot=data["snapshot"])
        return client.post(data["merge"], json={**body, **overrides}, headers=HEADERS)
    return submit


def test_copy_and_reverse(menu_client, rules_app, monkeypatch):
    first, second = versions(menu_client, rules_app)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        set_menu_link("bread", "menu:" + first, True)
    send = plan(menu_client, (first, second), monkeypatch)
    original = read(rules_app)
    price = send("increase", "description", "added")
    assert price.status_code == 200, price.json
    draft = price.json["draft"]
    assert draft["theme"] == "midnight"
    assert draft["dishes"][0]["name"] != "House potatoes" and "Yellow" in draft["dishes"][0]["description"]
    assert draft["dishes"][-2]["price"] == "$35" and draft["dishes"][-1]["name"] == "Mushroom pie"
    reverse = send("increase", "added", "design", source="left")
    assert reverse.json["removals"] == ["Mushroom pie"]
    assert reverse.json["draft"]["theme"] == "midnight"
    assert any(r["name"] == "Sea bass" and r["price"] == "$28" for r in reverse.json["draft"]["dishes"])
    assert send("added", source="left", action="copy").status_code == 400
    assert send("increase", selected=[-1]).status_code == 400
    assert send("increase", versions=["bad","bad"]).status_code == 409
    assert read(rules_app) == original
    saved = send("increase", "description", "added", action="copy", name="Spring menu")
    assert saved.status_code == 200, saved.json
    mid = saved.json["id"]
    assert read(rules_app, mid) == draft
    row = card(menu_client, mid)
    assert row["versionName"] == "Spring menu" and set(row["books"]) == {"Breads", "Supper Club"}
    current = read(rules_app)
    assert current["pdf_logs"] == original["pdf_logs"]
    for key in ("menus", "sections", "items"):
        assert all(x in current[key] for x in original[key])


def test_update_requires_confirmation_and_creates_restorable_backup(menu_client, rules_app, monkeypatch):
    pair = versions(menu_client, rules_app)
    send = plan(menu_client, pair, monkeypatch)
    old = read(rules_app, pair[0])
    assert send("removed", action="update", confirmRemovals=True).status_code == 400
    assert send("removed", action="update", confirmUpdate=True).status_code == 400
    response = send("removed", "renamed", "design", action="update", confirmRemovals=True, confirmUpdate=True)
    assert response.status_code == 200, response.json
    assert response.json["id"] == pair[0]
    assert read(rules_app, response.json["backup"]) == old
    updated = read(rules_app, pair[0])
    assert updated["theme"] == "parchment" and updated["dishes"][0]["name"] == "House potatoes"
    assert updated["dishes"][0]["recipe"] == old["dishes"][0]["recipe"]
    assert updated["dishes"][0]["description"] == old["dishes"][0]["description"]
    assert all(r["name"] != "Leek soup" for r in updated["dishes"])
    assert send("added", action="copy").status_code == 409
    assert len(read(rules_app)["menus"]) == 3


def test_duplicate_guard():
    a = dict(name="Soup", section="Mains", recipe="r")
    merge._check_duplicates([a], [a, dict(a, section="Lunch")])
    with pytest.raises(ValueError, match="duplicated"):
        merge._check_duplicates([a], [a, dict(a, name="Other name")])


def test_explicit_review_and_section_changes(menu_client, rules_app, monkeypatch):
    first, second = versions(menu_client, rules_app)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        payload = menus.load_menu_store()
        row = next(r for r in payload["items"] if r["menu_id"] == second and r["item_name"] == "Garden salad")
        row["item_name"] = "Garden salads"
        menus.find_menu(payload, second)["studio"]["sectionDetails"] = [
            {"name":"Starters", "note":"Available all day", "image":""}]
        menus.save_menu_store(payload)
    send = plan(menu_client, (first,second),monkeypatch)
    assert send("review",action="copy").status_code == 400
    result = send("review", "category", "details")
    assert result.json["reviews"] == ["Garden salad"]
    assert result.json["draft"]["sectionDetails"][0]["note"] == "Available all day"
    assert next(row for row in result.json["draft"]["dishes"] if row["name"] == "Roasted squash")["section"] == "Mains"
    assert send("review", "details", action="copy", confirmMatches=True).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.rename_menu_version(second, "Renamed elsewhere")
    assert send("design",action="copy").status_code == 409


def test_merge_browser(menu_client, rules_app):
    versions(menu_client, rules_app)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_merge.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=420)
    assert result["errors"] == []
    saved = [m.get("version_name") for m in read(rules_app)["menus"]]
    assert "Spring menu" in saved and "Studio merge" in saved
    assert any(name.startswith("Backup · Original") for name in saved)
