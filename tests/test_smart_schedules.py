"""Service-hour suggestions are private drafts until explicitly published."""
from pathlib import Path
import json

from flask import session
import pytest

from PushShoppingList.services import menu_service_hours as smart, menu_store_service as store
from PushShoppingList.services import menu_import_service as imports
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_schedules import API, get, post, plan, window, detail
from test_menu_thumbnails import HEADERS, LINKED, card
from test_mobile_cookbooks import cookbook_client, rules_app


def sample(end="3 PM"):
    return dict(source_url="https://sample.invalid/harbor/menu", source_input_type="menu_pdf",
                restaurant={"restaurant_name": "Harbor Kitchen"},
                menu={"menu_title": "Harbor Kitchen"},
                extracted_text="Breakfast daily 7 AM - 11 AM\fLunch Mon–Fri 11 AM – "+end+
                               "\fDinner daily 5 PM - 10 PM\nWeekend Brunch",
                sections=[dict(section_name=name, items=[dict(item_name=item, menu_price="$8")]) for name,item in (
                    ("Breakfast", "Blueberry pancakes"), ("Lunch", "Roast tomato soup"),
                    ("Dinner", "Grilled trout"), ("Weekend Brunch", "Eggs Benedict"), ("All day", "Iced tea"))])


def save(app, end="3 PM"):
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        return store.upsert_menu_from_facts(sample(end), cookbook_id="supper")["menu"]["id"]


def model(client, mid):
    data = get(client)
    return next(m for m in data["menus"] if m["id"] == "menu:" + mid)


def proposed(menu, label):
    rule = next(i for i in menu["suggestions"] if i["label"] == label)
    return dict(label=label, days=rule["days"], start=rule["start"], end=rule["end"], detected=rule["id"],
                target=dict(id=menu["id"], key=menu["versions"][0]["key"], mode="fixed", sections=rule["sections"]))


@pytest.mark.parametrize("text, start, end, days", [
    ("Lunch (11am–3pm)", "11:00", "15:00", list(range(7))),
    ("Late night 10 pm - 2 am Fri–Sun", "22:00", "02:00", [4, 5, 6]),
    ("Happy Hour Mon–Fri 3–6 PM", "15:00", "18:00", list(range(5))),
    ("Dinner 17:00 – 22:00 Wed, Sat", "17:00", "22:00", [2, 5]),
    ("Weekend brunch", "", "", [5, 6]),
    ("Breakfast served until 11 AM", "", "11:00", list(range(7))),
    ("Dinner after 4 pm", "16:00", "", list(range(7))),
])
def test_service_patterns(text, start, end, days):
    result, = smart.detect({"id":"test"}, [dict(section_name=text)])
    assert (result["start"], result["end"], result["days"]) == (start, end, days)


def test_opening_hours_never_create_meals():
    restaurant = dict(weekly_hours={"monday":{"ranges":[{"opens":"06:30","closes":"21:30"}]}})
    assert not smart.detect({"id":"m"}, [dict(section_name="Sides",items=[dict(item_name="Breakfast roll")])], restaurant)
    result, = smart.detect({"id":"m"}, [dict(section_name="Monday Breakfast until 10 am")], restaurant)
    assert result["start"] == "06:30" and result["confidence"] == "medium"
    assert smart.detect({"id":"m"}, [dict(section_name="Lunch $12–$19")])[0]["confidence"] == "low"


def test_subtitle_and_midnight_close():
    menu = dict(id="m", menu_title="Lunch menu", menu_subtitle="Weekdays 11:00–15:00")
    result, = smart.detect(menu, [])
    assert (result["start"], result["end"], result["confidence"]) == ("11:00", "15:00", "high")
    restaurant = dict(weekly_hours={"friday":{"ranges":[{"opens":"16:00","closes":"24:00"}]}})
    result, = smart.detect({"id":"m"}, [dict(section_name="Friday Dinner after 5 pm")], restaurant)
    assert (result["start"], result["end"], result["confidence"]) == ("17:00", "00:00", "medium")


def test_image_transcription():
    raw = dict(menu={"service_hours":[dict(text="Brunch Sat-Sun 8am to noon")]}, sections=sample()["sections"])
    parsed = imports.parse_menu_fact_response(json.dumps(raw))
    facts = imports.build_fact_result(source_url="", source_input_type="menu_image", **parsed)
    source, = smart.import_evidence(facts)
    assert source["text"].endswith("noon") and source["page"] == 1


def test_url_service_hours_and_saved_opening_times(menu_client, rules_app, monkeypatch):
    monkeypatch.setattr(imports, "fetch_menu_page_html", lambda url:
                        "<h2>Breakfast</h2><p>Daily 7 AM to 11 AM</p><h2>Lunch</h2><p>Mon-Fri 11 AM to 3 PM</p>")
    monkeypatch.setattr(imports, "fetch_cartana_menu_payload", lambda *args: ({}, {}))
    monkeypatch.setattr(imports, "extract_structured_menu_items_from_html",
                        lambda *args: (sample()["sections"][:2], "structured"))
    facts = imports.extract_menu_facts_from_url(sample()["source_url"])
    facts["restaurant"] = dict(restaurant_name="Harbor Kitchen", weekly_hours={"sunday": {"closed": True}})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        mid = store.upsert_menu_from_facts(facts, cookbook_id="supper")["menu"]["id"]
        facts["restaurant"]["weekly_hours"] = {"sunday": {"open_24_hours": True}}
        detail = store.upsert_menu_from_facts(facts, cookbook_id="supper")
    assert detail["restaurant"]["weekly_hours"]["sunday"]["closed"]
    breakfast, lunch = model(menu_client, mid)["suggestions"]
    assert breakfast["start"] == "07:00" and lunch["days"] == list(range(5))
    assert "marked closed" in breakfast["notes"][0]


def test_detection_is_review_only_and_reversible(menu_client, rules_app, monkeypatch):
    client = menu_client
    mid = save(rules_app)
    before = get(client)
    menu = model(client, mid)
    assert before["plan"] is None and len(menu["suggestions"]) == 4
    assert card(client, mid)["suggestions"] == card(client, mid, "/api/menu-library")["suggestions"]
    lunch = proposed(menu, "Lunch")
    evidence = next(s for s in menu["suggestions"] if s["id"] == lunch["detected"])["evidence"]
    assert evidence["page"] == 2 and "11 AM" in evidence["text"]
    spec = plan(proposed(menu, "Breakfast"), lunch, proposed(menu, "Dinner"))
    monkeypatch.setattr(store,"utc_now_iso",lambda:"2027-01-04T17:30:00Z")
    post(client,"preview",plan=spec,at="2027-01-04T12:30")
    assert get(client)["plan"] is None
    post(client,"save",plan=spec)
    live = detail(client)
    assert {r["name"] for r in live["menuRows"]} == {"Roast tomato soup", "Iced tea"}
    assert not live["links"]
    assert len(model(client, mid)["suggestions"]) == 1
    assert save(rules_app, "4 PM") == mid
    assert get(client)["plan"]["rules"][1]["end"] == "15:00"
    later = model(client, mid)
    replacement = proposed(later, "Lunch")
    assert replacement["end"] == "16:00"
    spec["rules"][1] = replacement
    post(client, "save", plan=spec)
    assert get(client)["canUndo"]
    post(client, "undo_suggestions")
    assert get(client)["plan"]["rules"][1]["end"] == "15:00"
    kinds = {event["kind"] for event in client.get(card(client, mid)["history"]).json["events"]}
    assert {"suggestions_applied", "undo_suggestions"} <= kinds


def test_keep_and_recheck(menu_client, rules_app):
    client = menu_client
    mid = save(rules_app)
    suggestions = model(client,mid)["suggestions"]
    post(client, "dismiss", ids=[s["id"] for s in suggestions])
    assert not model(client, mid)["suggestions"] and not card(client, mid)["suggestions"]
    assert b"Review suggestions" not in client.get("/menu-import/preview/" + mid).data
    save(rules_app, "4 PM")
    assert [r["label"] for r in model(client, mid)["suggestions"]] == ["Lunch"]
    post(client, "reset_dismissed")
    assert len(model(client,mid)["suggestions"]) == 4
    assert not get(client)["plan"]


def test_stale_and_invalid_approval(menu_client, rules_app):
    client = menu_client
    mid = save(rules_app)
    value = proposed(model(client,mid), "Lunch")
    post(client,"save",plan=plan(dict(value, detected="a"*32)),expected=409)
    save(rules_app, "4 PM")
    post(client,"save",plan=plan(value),expected=409)
    value["target"]["sections"] = ["Not a category"]
    post(client,"preview",plan=plan(value),expected=409)
    assert not get(client)["plan"]
    assert client.get(API.replace("user-a","user-b")).status_code == 403
    assert client.post(API,json=dict(action="dismiss", book="supper")).status_code == 403


def test_smart_schedule_review(menu_client, rules_app, monkeypatch):
    monkeypatch.setattr(store, "utc_now_iso", lambda:"2027-01-04T17:30:00Z")
    save(rules_app)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "smart_schedules.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []


def test_pdf_page_and_preview(menu_client, rules_app, tmp_path, monkeypatch):
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from werkzeug.datastructures import FileStorage

    data = BytesIO()
    pdf = Canvas(data)
    pdf.drawString(48, 700, "Harbor Kitchen")
    pdf.showPage()
    pdf.drawString(48, 700, "Weekday Lunch")
    pdf.drawString(48, 680, "11 AM - 3 PM")
    pdf.save()
    data.seek(0)
    monkeypatch.setattr(imports, "UPLOAD_FOLDER", tmp_path)
    monkeypatch.setattr(imports, "send_menu_fact_prompt_to_openai", lambda *a, **kw: json.dumps(
        dict(menu=dict(menu_title="Harbor Kitchen"), sections=[sample()["sections"][1]])))
    facts = imports.extract_menu_facts_from_upload(FileStorage(data, "test.pdf", content_type="application/pdf"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        mid = store.upsert_menu_from_facts(facts, cookbook_id="supper")["menu"]["id"]
    result, = model(menu_client, mid)["suggestions"]
    assert result["evidence"]["page"] == 2 and result["days"] == list(range(5))
    response = menu_client.get("/menu-import/preview/" + mid)
    assert response.status_code == 200
    assert b"Review suggestions" in response.data and b"Page 2" in response.data
    assert not get(menu_client)["plan"]


def test_legacy_cookbook_saves_only_on_approval(menu_client, rules_app):
    client = menu_client
    menu = next(m for m in get(client,"bread")["menus"] if m["virtual"] and "bread" in m["linked"])
    candidate = proposed(menu, "Breakfast")
    candidate.update(start="00:00", end="00:00")
    spec = plan(candidate)
    post(client,"preview","bread",plan=spec)
    assert not detail(client, "bread")["book"]["menu"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not store.find_menu(store.load_menu_store(), menu["id"][5:])
    post(client,"save","bread",plan=spec)
    assert detail(client,"bread")["menuRows"][0]["name"] == "Challah"
    post(client,"undo_suggestions","bread")
    assert not get(client,"bread")["plan"]


def test_import_hours_change_review(menu_client, rules_app, monkeypatch):
    monkeypatch.setattr(store, "utc_now_iso", lambda:"2027-01-04T17:30:00Z")
    mid = save(rules_app)
    menu = model(menu_client, mid)
    post(menu_client, "save", plan=plan(proposed(menu,"Breakfast"), proposed(menu,"Lunch"), proposed(menu,"Dinner")))
    assert save(rules_app, "4 PM") == mid
    assert card(menu_client, mid)["suggestions"][0]["changed"]
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "smart_schedules.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name":cookie.key, "value":cookie.value, "changedMenu":mid,
    }, timeout=300)
    assert result["errors"] == []
    updated = get(menu_client)["plan"]["rules"]
    assert [(rule["label"], rule["end"]) for rule in updated] == [
        ("Breakfast","11:00"), ("Lunch","16:00"), ("Dinner","22:00")]
