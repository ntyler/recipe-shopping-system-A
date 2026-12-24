"""Label photos and all AI results are synthetic. Never use a real product or API."""
import base64
from datetime import date, timedelta
import io
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from test_food_questions import (API, URL, ITEM, call, context, payload, jobs, kitchen, studio, many_checks,
                                 rules_app, recipe_client, reviewed, wheat_recipe, run_browser, record)


def picture(color="white"):
    image = Image.new("RGB", (900, 420), color)
    draw = ImageDraw.Draw(image)
    lines = ["SAMPLE   /   STOCK MIX", "INGREDIENTS", "Salt, seasoning (wheat flour), citric acid.",
             "May contain soy. Shared equipment with milk."]
    for i, line in enumerate(lines):
        draw.text((38, 32 + i*89), line, fill="#113828", font_size=34 if i < 2 else 27)
    data = io.BytesIO()
    metadata = Image.Exif()
    metadata[315] = "private photographer"
    image.save(data, "PNG", exif=metadata.tobytes())
    return data.getvalue()


def extraction(count):
    text = "Ingredients: Salt, seasoning (wheat flour), citric acid. May contain soy. Shared equipment with milk."
    return dict(name="Stock Mix", brand="Sample", manufacturer="", size="", variant="", barcode="", language="English",
                quality="complete", guidance="", panels=[dict(text=text, english="")] +
                [dict(text="Sample Stock Mix", english="") for i in range(count-1)],
                findings=[dict(value=v, kind=k, photo=1, quote=v, parent="seasoning" if k=="subingredient" else "")
                          for v,k in [("Salt","ingredient"), ("seasoning","ingredient"), ("wheat flour","subingredient"),
                                      ("citric acid","additive"), ("soy","may_contain"), ("milk","equipment")]])


@pytest.fixture
def labels(many_checks, monkeypatch):
    k = many_checks
    fallback = jobs.throttled_chat_completion
    k.output = extraction
    def respond(client, request, **kwargs):
        if request["response_format"]["json_schema"]["name"] != "food_label":
            return fallback(client, request, **kwargs)
        content = request["messages"][1]["content"]
        assert not request.get("store")
        assert "My Profile" not in str(content) and "Pisco Mar" not in str(content)
        pictures = [base64.b64decode(row["image_url"]["url"].split(",")[1]) for row in content if row["type"]=="image_url"]
        assert all(Image.open(io.BytesIO(img)).format == "JPEG" for img in pictures)
        assert all(not Image.open(io.BytesIO(img)).getexif() for img in pictures)
        k.events.append(("food_label",len(pictures)))
        result = k.output(len(pictures))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])
    monkeypatch.setattr(jobs, "throttled_chat_completion", respond)
    return k


def upload(k, body, *photos, status=200, consent=True):
    args = dict(body, action="label", consent=consent, photos=[dict(rotation=0) for _ in photos])
    res = k.client.post(API, data={"payload":json.dumps(args), "photos":[(io.BytesIO(img),"test.png") for img in photos]},
                        content_type="multipart/form-data")
    assert res.status_code == status, res.json
    if status == 200:
        data = call(k,"progress",job=res.json["job"])
        return data


def draft(result):
    label = result["result"]["label"]
    for row in label["findings"]:
        row["accepted"] = True
    return dict(job=result["job"], label=label)


def save(k, ctx, products, status=200, **kwargs):
    args = dict(ctx, products=products, date=date.today().isoformat(), business="Pisco Mar", confirm=True)
    return call(k,"save",status,**{**args, **kwargs})


def test_review_and_lifecycle(labels):
    k = labels
    ctx = context(k)
    first = upload(k,ctx,picture(),picture("beige"))
    assert first["status"] == "completed", first
    again = upload(k,ctx,picture(),picture("beige"))
    assert again["job"] == first["job"] and len(k.usage) == 1
    product = draft(first)
    assert not call(k)["items"][0]["history"]
    checks = call(k, "review_label", **ctx, product=product)["checks"]
    assert len(checks) >= 16
    assert any(c["label"]=="No gluten" and c["matches"][0]["index"]==2 for c in checks)
    assert any(not c["matches"] and c["status"]=="Not listed" for c in checks)
    product["label"]["findings"][2]["accepted"] = False
    assert not next(c["matches"] for c in call(k,"review_label",**ctx,product=product)["checks"] if c["label"]=="No gluten")
    product["label"]["findings"][2]["accepted"] = True
    assert len(k.usage) == 1
    second = draft(upload(k,ctx,picture("lavender")))
    second["label"]["name"] = "Second mix"
    after = save(k,ctx,[product,second])
    row = after["items"][0]
    assert row["state"] == "confirmed_conflict"
    saved = row["history"][0]
    assert saved["source"] == "scan" and len(saved["scan"]["products"]) == 2
    assert saved["scan"]["products"][1]["original"]["name"] == "Stock Mix"
    assert "Second mix" not in str(after["shared"])
    img = "/api/food_rules/labels/" + first["result"]["photos"][0]
    assert k.client.get(img).cache_control.no_store
    with k.client.session_transaction() as state:
        state["user_id"] = "user-b"
    assert k.client.get(img).status_code in (401,404)
    with k.client.session_transaction() as state:
        state["user_id"] = "user-a"
    ctx = context(k)
    new = save(k,ctx,[product],id=saved["id"],revision=saved["revision"])
    save(k,context(k),[product],id=saved["id"],revision=saved["revision"],status=400)
    updated = new["items"][0]["history"][0]
    call(k,"delete",**context(k),id=saved["id"],revision=updated["revision"],confirm=True)
    assert k.client.get(img).status_code == 404
    assert not call(k)["items"][0]["history"]
    assert len(k.usage) == 2


def test_invalid_and_private_labels(labels):
    k = labels
    ctx = context(k)
    upload(k,ctx,picture(),consent=False,status=400)
    upload(k,ctx,b"not a photo",status=400)
    upload(k,ctx,picture(),picture(),status=400)
    assert not k.events
    result = upload(k,ctx,picture())
    product = draft(result)
    save(k,ctx,[product],confirm=False,status=400)
    save(k,context(k,payload({"ingredient":"different sauce"})),[product],status=400)
    product["label"]["findings"][1]["quote"] = "invented"
    save(k,ctx,[product],status=400)
    k.output = lambda n: dict(extraction(n),quality="mixed")
    mixed = draft(upload(k,ctx,picture("yellow")))
    mixed["label"]["quality"] = "complete"
    save(k,ctx,[mixed],status=400)
    k.output = lambda n: dict(extraction(n),panels=[dict(text="Something else",english="")])
    assert upload(k,ctx,picture("beige"))["status"] == "failed"
    assert not call(k)["items"][0]["history"]


def test_partial_and_expired(labels):
    k = labels
    record(k)
    ctx = context(k)
    k.output = lambda n: dict(extraction(n),quality="partial",guidance="Retake the lower panel.")
    product = draft(upload(k,ctx,picture()))
    checks = call(k,"review_label",**ctx,product=product)["checks"]
    assert any(c["status"]=="Unknown" and not c["matches"] for c in checks)
    after = save(k,ctx,[product],date=(date.today()-timedelta(days=90)).isoformat())
    history = after["items"][0]["history"]
    assert len(history) == 2 and next(r["expired"] for r in history if r["source"]=="scan")
    assert next(r["source"] for r in history if not r["expired"]) == "chef"


@pytest.mark.parametrize("kind,state", [
    ("may_contain","potential_conflict"), ("facility","cross_contact"), ("equipment","cross_contact"),
    ("claim","unknown"), ("certification","unknown"), ("contains","confirmed_conflict")])
def test_nested_label_evidence(kitchen, monkeypatch, kind, state):
    k = kitchen
    ctx = context(k)
    def result(action, data):
        term = "Certified gluten free" if kind in ("claim","certification") else "wheat"
        label = dict(extraction(1), panels=[dict(text="Salt. "+term,english="")],
                     findings=[dict(value="Salt",kind="ingredient",quote="Salt",parent="",photo=1),
                               dict(value=term,kind=kind,quote=term,parent="",photo=1)])
        return dict(photos=data["photos"],label=label), "test"
    monkeypatch.setattr(jobs, "generate", result)
    product = draft(upload(k,ctx,picture()))
    response = save(k,ctx,[product])
    assert response["items"][0]["state"] == state
    parent = dict(ingredient="Potatoes",components=[ITEM])
    assert call(k,**payload(parent))["items"][0]["state"] == state
    assert not call(k,**payload(dict(ITEM, purchasable_item="Another brand")))["items"][0]["history"]
    assert not call(k,draft="unrelated",items=payload()["items"])["items"][0]["history"]


def test_profile_recheck_without_upload(labels,tmp_path):
    from test_rules_editor import data_dir
    k = labels
    ctx = context(k)
    product = draft(upload(k,ctx,picture()))
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(
        {"avoid":[dict(label="Check milk",terms=["milk"])]}))
    call(k,"review_label",status=400,**ctx,product=product)
    updated = call(k,"review_label",**context(k),product=product)["checks"]
    assert len(updated)==1 and updated[0]["matches"][0]["status"]=="Cross-contact"
    assert len(k.usage)==1


def test_scanner_browser(labels):
    k = labels
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    directory = Path(__file__).resolve().parent / "browser"
    result = run_browser(k.app, f"require({json.dumps(str(directory / 'food_questions.cjs'))})", {
        "name":cookie.key, "value":cookie.value,
        "scanner":dict(script=str(directory / "food_label_scanner.cjs"),
                       images=[base64.b64encode(picture(c)).decode("ascii") for c in ("white","beige")])})
    assert result["errors"] == []
    # The second request reuses the unsaved scan. Deletion invalidates that cache.
    assert k.events == [("food_label",2), ("food_label",2)]
