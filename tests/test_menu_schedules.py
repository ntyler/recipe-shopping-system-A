"""Restaurant-local recurrence, schedule protections and real library interactions."""
import json
from pathlib import Path

import pytest

from PushShoppingList.services import menu_schedule as clock, menu_store_service as menus
from test_active_menus import change, detail, price, check
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_comparison import versions
from test_menu_thumbnails import card, HEADERS, LINKED
from test_menu_versions import prepare
from test_mobile_cookbooks import cookbook_client, rules_app

API = "/api/menu-schedules?viewer_user_id=user-a"
ZONE = "America/Indianapolis"


def window(label, start, end, target=None, days=range(7), **fields):
    return dict(label=label, days=list(days), start=start, end=end, target=target, **fields)


def plan(*rows, fallback=None):
    return dict(zone=ZONE, rules=list(rows), fallback=fallback)


def test_midnight_seasonal_overlap_and_exceptions():
    night = window("Supper", "20:00", "02:00", "night", [6], through="2027-01-03")
    early = window("Breakfast", "01:00", "09:00", "early", [0])
    with pytest.raises(ValueError, match="overlap"):
        clock.validate(plan(night, early), str)
    special = window("Holiday", "00:00", "00:00", date="2027-01-04")
    spec = clock.validate(plan(night, dict(early, **{"from": "2027-01-11"}), special), lambda r:r)
    sunday = clock.outlook(spec, clock.instant("2027-01-04T04:59:00Z"))
    assert sunday["target"] == "night" and sunday["until"] == "2027-01-04T05:00:00Z"
    assert sunday["next"]["kind"] == "exception" and sunday["next"]["target"] is None
    assert sunday["opening"]["at"] == "2027-01-11T06:00:00Z"
    with pytest.raises(ValueError, match="overlap"):
        clock.validate(plan(special, special), str)


def test_dst_skipped_and_repeated_boundaries():
    spec = clock.validate(plan(window("Brunch", "02:30", "04:00", "special")), str)
    assert clock.service(spec, clock.instant("2027-03-14T06:55:00Z"))["until"] == "2027-03-14T07:00:00Z"
    with pytest.raises(ValueError, match="skipped"):
        clock.local_input("2027-03-14T02:30", clock.zone(ZONE))
    spec = clock.validate(plan(window("Late", "01:30", "02:00", "special")), str)
    assert clock.service(spec, clock.instant("2027-11-07T06:15:00Z"))["target"] == "special"


def get(client, book="supper"):
    result = client.get(API + "&book=" + book)
    assert result.status_code == 200 and result.cache_control.no_store, result.json
    return result.json


def post(client, action, book="supper", expected=200, **params):
    if "token" not in params:
        params["token"] = get(client, book)["token"]
    result = client.post(API, json=dict(action=action, book=book, **params), headers=HEADERS)
    assert result.status_code == expected, result.json
    return result.json


def example(client, app):
    first, second = versions(client, app)
    breakfast = dict(id="menu:" + first, key=check(client, first)[0]["selected"]["key"], mode="fixed")
    lunch = dict(id="menu:" + second, mode="auto")
    return first, second, plan(window("Breakfast", "07:00", "11:00", breakfast, range(5)),
                               window("Lunch", "11:00", "16:00", lunch),
                               window("Dinner", "16:00", "23:00", breakfast))


def test_publication_and_protections(menu_client, rules_app, monkeypatch):
    client = menu_client
    first, second, spec = example(client, rules_app)
    now = "2027-01-04T14:00:00Z"
    monkeypatch.setattr(menus, "utc_now_iso", lambda: now)
    before = get(client)
    simulation = post(client, "preview", plan=spec, at="2027-01-04T11:00")
    assert simulation["result"]["target"]["id"] == "menu:" + second
    assert len(simulation["week"]) == 7 and not get(client)["plan"]
    post(client, "save", plan=spec)
    assert price(client) == "$28" and not get(client, "bread")["plan"]
    post(client, "save", plan=spec, expected=409, token=before["token"])
    current = detail(client)["book"]["publication"]["schedule"]
    assert current["label"] == "Breakfast" and current["next"]["label"] == "Lunch"
    assert current["until"] == "2027-01-04T16:00:00Z"
    row = card(client, second)
    assert row["activations"][0]["at"] == current["until"]
    assert client.delete(LINKED, json={"menu_id":"menu:"+second}).status_code == 409
    assert client.delete(row["delete"],json=dict(confirmed=True,revision=row["revision"]),headers=HEADERS).status_code == 409
    change(client, second)
    assert price(client) == "$35"
    assert detail(client)["book"]["publication"]["schedule"]["kind"] == "override"
    now = "2027-01-04T16:00:00Z"
    assert price(client) == "$35" and detail(client)["book"]["publication"]["schedule"]["label"] == "Lunch"
    change(client, first, until="2027-01-04T12:00")
    assert price(client) == "$28"
    post(client, "end_override")
    assert price(client) == "$35"
    now = "2027-01-04T21:00:00Z"
    assert price(client) == "$28"
    post(client, "pause")
    now = "2027-01-05T05:00:00Z"
    assert price(client) == "$28"
    post(client, "resume")
    state = detail(client)
    assert state["book"]["menu"] and state["book"]["publication"]["closed"]
    assert state["menuRows"] == [] and not state["links"]
    now = "2027-01-06T02:00:00Z"
    events = client.get(row["history"]).json["events"]
    assert {"automatic","override","schedule_created","pause","resume"} <= {r["kind"] for r in events}
    assert any(e["at"] == "2027-01-05T16:00:00Z" and e["mid"] == second and e["kind"] == "automatic" for e in events)
    post(client, "remove")
    assert not get(client)["plan"] and price(client) == "$28"


def test_scope_validation_and_fallback(menu_client, rules_app):
    client = menu_client
    first, second, spec = example(client, rules_app)
    for url in (API.split("?")[0], API.replace("user-a", "user-b")):
        assert client.get(url).status_code == 403
        assert client.post(url, json={}, headers=HEADERS).status_code == 403
    assert client.post(API, json={}).status_code == 403
    for invalid in (dict(spec, zone="../test"), plan(window("A", "24:00", "10:00")),
                    plan(window("B", "20:00", "17:00", days=[])), plan(*spec["rules"], spec["rules"][0])):
        post(client, "save", plan=invalid, expected=409)
    fake = dict(spec["rules"][0]["target"], id="menu:" + second)
    post(client, "save", plan=dict(spec, fallback=fake), expected=404)
    assert not get(client)["plan"]
    fallback = dict(spec, fallback=spec["rules"][1]["target"])
    result = post(client, "preview", plan=fallback, at="2027-01-10T09:00")
    assert result["result"]["target"]["id"] == "menu:" + second
    post(client, "save", "bread", plan=spec)
    assert not get(client)["plan"]
    assert any(a["book"] == "bread" for a in card(client, first)["activations"])


def test_revision_pinning_for_different_services(menu_client, rules_app, monkeypatch):
    client = menu_client
    first, _ = prepare(client, rules_app)
    menu = next(m for m in get(client)["menus"] if m["id"] == "menu:" + first)
    latest, original = menu["versions"]
    fixed = dict(id=menu["id"], mode="fixed", key=original["key"])
    follow = dict(id=menu["id"], mode="auto")
    spec = plan(window("Breakfast", "06:00", "12:00", fixed), window("Lunch", "12:00", "16:00", follow))
    now = "2027-01-11T15:59:59Z"
    monkeypatch.setattr(menus, "utc_now_iso", lambda: now)
    post(client, "save", plan=spec)
    assert price(client) == "$28"
    upcoming = detail(client)["book"]["publication"]["schedule"]["next"]
    assert upcoming["target"]["key"] == latest["key"]
    now = "2027-01-11T17:00:00Z"
    assert price(client) == "$30"
    events = client.get(card(client, first)["history"]).json["events"]
    assert [e["base"] for e in events if e["kind"] == "automatic"] == [original["key"], latest["key"]]


def test_first_import_can_be_scheduled_without_editing(menu_client, monkeypatch):
    client = menu_client
    monkeypatch.setattr(menus, "utc_now_iso", lambda: "2027-05-10T15:59:00Z")
    info = get(client, "bread")
    menu = next(m for m in info["menus"] if m["id"] == "menu:brunch")
    target = dict(id=menu["id"], key=menu["versions"][0]["key"], mode="fixed")
    spec = plan(window("Brunch", "10:00", "14:00", target))
    post(client, "preview", "bread", plan=spec)
    assert not detail(client, "bread")["book"]["menu"]
    post(client, "save", "bread", plan=spec)
    result = detail(client, "bread")
    assert result["book"]["publication"]["active"]["key"] == target["key"]
    assert {dish["name"] for dish in result["menuRows"]} == {"French toast", "Challah roll"}
    post(client, "remove", "bread")
    assert detail(client, "bread")["book"]["publication"]["active"]["key"] == target["key"]


def test_one_time_switch_and_recurring_schedule_do_not_overwrite_each_other(menu_client, rules_app):
    client = menu_client
    first, second, spec = example(client, rules_app)
    change(client, first, action="schedule", at="2098-01-01T00:00:00Z")
    post(client, "save", plan=spec, expected=409)
    assert get(client)["oneTime"]["target"]["id"] == "menu:" + first
    change(client, first, action="cancel")
    post(client, "save", plan=spec)
    post(client, "pause")
    _, body = check(client, second)
    response = client.post("/api/active-menus?viewer_user_id=user-a", headers=HEADERS,
        json=dict(body, action="schedule", at="2098-01-01T00:00:00Z", mode="fixed"))
    assert response.status_code == 409
    assert get(client)["plan"]["paused"] and not get(client)["oneTime"]


def test_menu_schedule_browser(menu_client, rules_app, monkeypatch):
    from flask import has_request_context, request
    versions(menu_client, rules_app)
    now = "2027-01-04T15:59:54Z"
    monkeypatch.setattr(menus, "utc_now_iso", lambda: request.headers.get("X-Sample-Time", now)
                        if has_request_context() else now)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_schedules.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=530)
    assert result["errors"] == []
