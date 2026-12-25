"""Synthetic package photos. Exercise the real jobs, review, projection and storage without a provider."""
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import session

from test_food_questions import (kitchen, studio, wheat_recipe, rules_app, reviewed, recipe_client, editor, jobs,
                                 data_dir, call, URL, API, run_browser)
from PIL import Image, ImageDraw
from test_food_label_scanner import picture
from PushShoppingList.services import package_reviews

SESSION = "7" * 32
BATCH = "a" * 32
PREVIEW = dict(url=URL)
NAMES = ["Chicken broth", "Crema", "Bouillon cubes", "Potatoes", "Yellow onion", "Olive oil", "Cumin", "Salt", "Milk", "Garlic"]
GROUPS = [1, 2, 3, 1, 3, 2, 1, 3, 0]


def label(group, kind="contains", phrase="Contains wheat"):
    product = ["Unrelated item", *NAMES][group]
    if group != 1:
        kind, phrase = "ingredient", "Salt"
    return dict(name=product, variant="Original", brand="Sample", language="English",
                barcode="036000291452" if group == 1 else "", manufacturer="", size="", guidance="",
                quality="complete", panels=[dict(text="Ingredients: Salt\n"+phrase, english="")],
                findings=[dict(value="Salt", kind="ingredient", parent="", quote="Salt", photo=1),
                          dict(value="wheat" if group == 1 else "Salt", kind=kind, parent="", quote=phrase, photo=1)])


@pytest.fixture
def packages(kitchen, monkeypatch, tmp_path):
    k = kitchen
    from PushShoppingList.services import feedback_service
    monkeypatch.setattr(feedback_service, "FEEDBACK_FILE", tmp_path / "support-fixture.json")
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, dict(recipe, ingredients=[dict(ingredient=n, quantity="1") for n in NAMES]))
    k.path = data_dir(tmp_path)/"food_rules.json"
    k.path.write_text(json.dumps(dict(avoid=[dict(label="Avoid wheat", terms=["wheat"]),
                                            dict(label="Avoid citric acid", terms=["citric acid"])],
                                      prefer=[dict(label="Organic", terms=["organic"])])))
    k.kind, k.phrase = "contains", "Contains wheat"
    k.groups = GROUPS
    k.make = lambda g: label(g, k.kind, k.phrase)
    def respond(client, request, **kwargs):
        assert request["response_format"]["json_schema"]["name"] == "food_packages"
        content = request["messages"][1]["content"]
        assert not request.get("store") and "Avoid wheat" not in str(content)
        n = len(content)//2
        k.events.append(n)
        if getattr(k, "fail_request", 0) == len(k.events):
            raise TimeoutError()
        pages = [dict(number=i+1, group=g, label=k.make(g)) for i, g in enumerate(k.groups[:n])]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(dict(photos=pages))))])
    monkeypatch.setattr(jobs, "throttled_chat_completion", respond)
    return k


def matrix(k, sid=SESSION):
    result = k.client.post("/api/recipe_preview", json=dict(PREVIEW, include_food_review=True, product_session=sid))
    assert result.status_code == 200, result.json
    return result.json["food_review"]["assessment"]["matrix"]


def args(k):
    return dict(session=SESSION, batch=BATCH, url=URL, preview=PREVIEW, version=matrix(k)["product_version"])


def stage(k, color=0, status=200):
    body = dict(action="package_stage", session=SESSION, batch=BATCH, url=URL)
    r = k.client.post(API, data={"payload":json.dumps(body), "photos":(io.BytesIO(picture((220-color*8,220,130+color*10))),"test.png")})
    assert r.status_code == status, r.json
    return r.json


def read_batch(k, ctx, ids):
    job = call(k, "package_extract", **ctx, photos=ids, consent=True)["job"]
    result = call(k, "progress", job=job)
    assert result["status"] == "completed", result
    return job, result["result"]["pages"]


def sample(k, mode="once"):
    ctx = args(k)
    key = stage(k)["id"]
    job, pages = read_batch(k, ctx, [key])
    data = pages[0]["label"]
    page = dict(id=key, job=job, text=data["panels"][0]["text"],
                findings=[dict(row, accepted=True) for row in data["findings"]])
    return dict(ctx, products=[dict(data, pages=[page], mode=mode, target=matrix(k)["rows"][0]["id"])])


def save(k, request):
    report = call(k, "package_review", **request)
    call(k, "package_apply", **request, signature=report["signature"], confirm=True)
    return report["products"][0]


def test_package_session(packages):
    k = packages
    before = matrix(k)
    request = sample(k)
    assert not matrix(k)["rows"][0].get("products")
    report = save(k, request)
    assert report["findings"][0]["status"] == "confirmed_conflict", report
    after = matrix(k)
    assert after["rows"][0]["checks"][0]["status"] == "confirmed_conflict"
    assert after["summary"]["total"] == before["summary"]["total"]
    assert not matrix(k, "b"*32)["rows"][0].get("products")
    record, = call(k, "package_list", **args(k))["records"]
    call(k, "package_delete", **args(k), id=record["id"], revision=record["revision"])
    assert matrix(k)["summary"] == before["summary"]
    assert k.events == [1]


def panel_fixture(index, group=None):
    group = GROUPS[index] if group is None else group
    product = label(group)
    paper = ["#dce1e7", "#fff3cf", "#d3eee3", "#f7dfce"][group]
    ink = ["#455260", "#734300", "#174a40", "#783613"][group]
    image = Image.new("RGB", (600, 350), paper)
    canvas = ImageDraw.Draw(image)
    canvas.rectangle((0, 0, 600, 62), fill=ink)
    canvas.text((28, 11), "SAMPLE   /   " + product["name"].upper(), fill="white", font_size=31)
    canvas.text((28, 85), "Original", fill=ink, font_size=36)
    canvas.line((28, 143, 570, 143), fill=ink, width=2)
    canvas.text((28, 162), "Ingredients: Salt", fill=ink, font_size=33)
    canvas.text((28, 216), "Contains wheat" if group == 1 else "", fill=ink, font_size=33)
    canvas.text((28, 305), f"Test label   /   {index+1:02d}      {product['barcode']}", fill=ink, font_size=24)
    data = io.BytesIO()
    image.save(data, "PNG")
    return base64.b64encode(data.getvalue()).decode("ascii")


def test_packages_browser(packages):
    k = packages
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    images = [panel_fixture(i) for i in range(9)]
    script = Path(__file__).parent / "browser" / "package_checks.cjs"
    response = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})", dict(
        cookie=dict(name=cookie.key, value=cookie.value), files=images+[images[0]]))
    assert response == {"errors":[]}
    assert k.events == [9]


@pytest.mark.parametrize("kind,phrase,quality,expected", [
    ("may_contain", "May contain wheat", "complete", "possible_conflict"),
    ("facility", "Made in a facility with wheat", "complete", "possible_conflict"),
    ("claim", "Contains no wheat", "complete", "no_evident_conflict"),
    ("claim", "Contains no wheat", "partial", "insufficient_information"),
])
def test_label_status(packages, kind, phrase, quality, expected):
    k = packages
    k.make = lambda g: dict(label(g, kind, phrase), quality=quality)
    request = sample(k)
    result = save(k, request)["findings"]
    assert result[0]["status"] == expected
    assert result[2]["status"] == "preference_unverified"
    if quality == "complete":
        assert result[0]["citations"][0]["quote"] == phrase
        assert result[0]["citations"][0]["photo"] == request["products"][0]["pages"][0]["id"]


@pytest.mark.parametrize("groups", [[1]*7, [1]*10, list(range(1, 11))])
def test_batch_sizes(packages, groups):
    k = packages
    k.groups = groups
    ctx = args(k)
    keys = [stage(k,i)["id"] for i in range(len(groups))]
    assert stage(k)["duplicate"]
    if len(groups)==10:
        assert stage(k, 11)["id"] not in keys
    call(k, "package_extract", status=400, **ctx, photos=keys, consent=False)
    call(k, "package_extract", status=400, **ctx, photos=keys+keys[:1], consent=True)
    job, pages = read_batch(k, ctx, keys)
    assert [p["group"] for p in pages] == groups
    assert [p["id"] for p in pages] == keys
    assert read_batch(k, ctx, keys)[1] == pages
    assert k.events == [len(keys)]
    targets = call(k, "package_match", **ctx, labels=[p["label"] for p in pages])["matches"]
    assert len({m["row"] for m in targets if m["row"]}) == len(set(groups))
    if len(groups)==10 and groups[-1]==1:
        product = dict(pages[0]["label"], target=targets[0]["row"], mode="once",
                       pages=[dict(id=p["id"], job=job, text=p["label"]["panels"][0]["text"],
                                   findings=[dict(f,accepted=True) for f in p["label"]["findings"]]) for p in pages])
        findings = save(k, dict(ctx, products=[product]))["findings"]
        assert [c["photo"] for c in findings[0]["citations"]] == keys


def test_bindings_and_consent(packages):
    k = packages
    request = sample(k)
    report = call(k, "package_review", **request)
    product, = request["products"]
    for changed in (dict(batch="1"*32), dict(session="9"*32), dict(version="stale"),
                    dict(products=[dict(product, target="unrelated")]), dict(products=[product,product])):
        call(k, "package_review", status=400, **dict(request, **changed))
    call(k, "package_apply", status=400, **request, signature=report["signature"], confirm=False)
    product["brand"]="Changed"
    call(k, "package_apply", status=400, **request, signature=report["signature"], confirm=True)
    product["pages"][0]["findings"][-1]["quote"]="Invented"
    call(k, "package_review", status=400, **request)
    assert not call(k, "package_list", **args(k))["records"]
    assert k.events == [1]


def test_remember_reuse_revoke_and_expiry(packages):
    from datetime import date, timedelta
    k = packages
    request = sample(k, "remember")
    report = call(k, "package_review", **request)
    for _ in range(2):
        call(k, "package_apply", **request, signature=report["signature"], confirm=True)
    record, = call(k, "package_list", **args(k))["records"]
    session2 = "b"*32
    fresh = matrix(k, session2)
    assert not fresh["rows"][0].get("products")
    params = dict(args(k), session=session2, version=fresh["product_version"], id=record["id"],
                  revision=record["revision"], target=fresh["rows"][0]["id"])
    call(k, "package_reuse", status=400, **params)
    call(k, "package_reuse", confirm=True, **params)
    assert matrix(k, session2)["rows"][0]["products"]
    call(k, "package_detach", **params)
    assert not matrix(k,session2)["rows"][0].get("products")
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with package_reviews.knowledge.write() as db:
            db.execute("UPDATE package_reviews SET document=json_set(document,'$.date',?)",
                       ((date.today()-timedelta(days=90)).isoformat(),))
    assert not matrix(k)["rows"][0].get("products")
    assert call(k, "package_list", **args(k))["records"][0]["expired"]
    assert k.events == [1]


def test_rule_change_while_reviewing(packages):
    k = packages
    draft = sample(k)
    preview = call(k, "package_review", **draft)
    k.path.write_text(json.dumps(dict(avoid=[dict(label="Avoid salt",terms=["salt"])])))
    call(k,"package_apply", status=400, **draft, confirm=True,signature=preview["signature"])
    assert not matrix(k)["rows"][0].get("products")
    draft.update(args(k))
    assert save(k,draft)["findings"][0]["label"] == "Avoid salt"
    assert k.events == [1]


def test_private_photos_retry_and_partial_read(packages, monkeypatch):
    k = packages
    ctx = args(k)
    keys = [stage(k,i)["id"] for i in range(2)]
    user = k.app.test_client()
    assert user.post(API,json=dict(ctx,action="package_list")).status_code in (401,403)
    with user.session_transaction() as sess:
        sess["user_id"] = "user-b"
    assert user.get("/api/food_rules/labels/"+keys[0]).status_code in (401,404)
    assert user.post(API,json=dict(ctx,action="package_extract",photos=keys,consent=True)).status_code in (400,401,403)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "generate", lambda *args: (_ for _ in ()).throw(TimeoutError()))
        failed = call(k,"package_extract",**ctx, photos=keys,consent=True)
        assert call(k,"progress",job=failed["job"])["status"]=="failed"
    k.make=lambda g: label(g) if g==1 else {}
    job, pages = read_batch(k,ctx,keys)
    assert pages[0]["label"]["name"] == "Chicken broth" and pages[1]["error"]
    assert user.post(API,json=dict(action="progress",job=job)).status_code in (400,401,403)
    k.make=label
    k.groups=[2]
    assert read_batch(k,ctx,keys[1:])[1][0]["label"]["name"]=="Crema"
    assert k.events==[2,1]


def test_product_only_exclusion_and_multiple_labels(packages):
    k = packages
    def crema(g):
        data = label(2)
        if g==1:
            data["panels"][0]["text"]="Ingredients: Salt\nContains no citric acid\nContains wheat"
            data["findings"] += [dict(value="citric acid",kind="claim",quote="Contains no citric acid",photo=1,parent=""),
                                 dict(value="wheat",kind="contains",quote="Contains wheat",photo=1,parent="")]
        else:
            data["variant"]="Light"
        return data
    k.make=crema
    ctx=args(k)
    before=matrix(k)["rows"][1]
    assert before["checks"][1]["status"]=="possible_conflict"
    keys=[stage(k,i)["id"] for i in range(2)]
    job, pages=read_batch(k, ctx, keys)
    def product(page):
        data=page["label"]
        return dict(data,target=before["id"],mode="once",pages=[dict(id=page["id"],job=job,
                    text=data["panels"][0]["text"],findings=[dict(f,accepted=True) for f in data["findings"]])])
    first,second=map(product,pages)
    merged = dict(first,pages=first["pages"]+second["pages"])
    call(k,"package_review",status=400,products=[merged],**ctx)
    save(k,dict(ctx,products=[first]))
    row=matrix(k)["rows"][1]
    assert [c["status"] for c in row["checks"]][:2]==["confirmed_conflict","no_evident_conflict"]
    assert matrix(k,"d"*32)["rows"][1]["checks"][1]["status"]=="possible_conflict"
    result=save(k,dict(ctx,products=[second]))
    assert result["findings"][1]["after"]=="possible_conflict"
    row=matrix(k)["rows"][1]
    assert len(row["products"])==2
    assert [c["status"] for c in row["checks"]][:2]==["confirmed_conflict","possible_conflict"]


def test_unchosen_and_uncertain_evidence(packages):
    k = packages
    k.kind,k.phrase="claim","Contains no wheat"
    request=sample(k)
    page=request["products"][0]["pages"][0]
    page["findings"][0]["accepted"]=False
    report=call(k,"package_review",**request)
    assert report["products"][0]["findings"][0]["status"]=="insufficient_information"
    page["findings"][0]["accepted"]=True
    page["text"]+="\nMay contain wheat"
    assert save(k,request)["findings"][0]["status"]=="insufficient_information"
    assert not matrix(k)["rows"][0]["checks"][0]["package_findings"][0]["exclusion"]


def test_preference_eligibility_and_profiles(packages,monkeypatch):
    from PushShoppingList.services import product_selection_service as shopping
    from test_personal_profiles import change
    k = packages
    k.kind,k.phrase="claim","Contains no wheat"
    save(k,sample(k,"preferred"))
    record,=call(k,"package_list",**args(k))["records"]
    base=dict(brand="Sample",name="Chicken broth",variant="Original",upc="036000291452",food_rule_status={"clear":True})
    monkeypatch.setattr(shopping,"score_candidate",lambda item,candidate,**kw:(60,[],[],candidate["id"]!="unavailable"))
    monkeypatch.setattr(shopping,"apply_quantity_context_to_candidate",lambda *a:None)
    monkeypatch.setattr(shopping,"load_food_rules",lambda:{})
    def ranked():
        with k.app.test_request_context("/"):
            session["user_id"]="user-a"
            items=[dict(base,id="other",variant="Light"),dict(base,id="yes"),dict(base,id="unavailable"),
                   dict(base,id="sold",availability="Out of stock"),dict(base,id="changed",formulation_version=2),
                   dict(base,id="blocked",food_rule_status={"blocked_by":["wheat"]})]
            products=shopping.rank_product_candidates("chicken broth",items)
            return [p["id"] for p in products if "Preferred package match" in p["ranking_reasons"]]
    assert ranked()==["yes"]
    member=change(k.client,"create",name="Avery")["people"][-1]["id"]
    change(k.client,"select",people=[member])
    assert ranked()==[]
    assert not matrix(k)["rows"][0]["checks"]
    change(k.client,"select",people=["me"])
    assert ranked()==["yes"]
    call(k,"package_unprefer",**args(k),id=record["id"],revision=record["revision"])
    assert ranked()==[]
    assert k.events==[1]


def test_manual_and_transaction_rollback(packages):
    k = packages
    ctx = args(k)
    product = dict(mode="once",name="Chicken broth",target=matrix(k)["rows"][0]["id"],
                   pages=[dict(id=stage(k)["id"], text="Contains wheat",
                          findings=[dict(value="wheat",kind="contains",quote="Contains wheat",accepted=True)])])
    invalid=dict(product,pages=[dict(product["pages"][0],id=stage(k,1)["id"])],
                 replace=dict(id="unavailable",revision="stale"))
    request=dict(ctx,products=[product,invalid])
    report=call(k,"package_review",**request)
    call(k,"package_apply",status=400,**request,signature=report["signature"],confirm=True)
    assert not call(k,"package_list",**args(k))["records"]
    assert save(k,dict(ctx,products=[product]))["findings"][0]["status"]=="confirmed_conflict"
    assert not k.events


def test_nested_selected_and_alternative_bindings(packages):
    from test_ingredient_restrictions import liquid
    k = packages
    preview = dict(PREVIEW,recipe=dict(ingredients=[dict(ingredient="Stock sauce",
                  components=[dict(ingredient="Chicken broth")]),liquid("water")]))
    def current():
        data=k.client.post("/api/recipe_preview", json=dict(preview,include_food_review=True,product_session=SESSION))
        return data.json["food_review"]["assessment"]["matrix"]
    initial=current()
    ctx=dict(args(k),preview=preview,version=initial["product_version"])
    child=next(row for row in initial["rows"] if row.get("nested") and row["ingredient"]=="Chicken broth")
    alternative=next(row for row in initial["rows"] if row["alternative"] and "Fish broth" in row["ingredient"])
    matches=call(k,"package_match",**ctx,labels=[label(1),dict(label(1),name="Fish broth"),label(0)])["matches"]
    assert [m["row"] for m in matches]==[child["id"],"",""]
    def manual(row, i):
        return dict(mode="once",name=row["ingredient"],target=row["id"],
                    pages=[dict(id=stage(k,i)["id"],text="Contains wheat",
                                findings=[dict(value="wheat",kind="contains",quote="Contains wheat",accepted=True)])])
    save(k,dict(ctx,products=[manual(alternative,0)]))
    assert current()["summary"]==initial["summary"]
    save(k,dict(ctx,products=[manual(child,1)]))
    after=current()
    assert after["rows"][0]["checks"][0]["status"]=="confirmed_conflict"
    assert after["summary"]["total"]==initial["summary"]["total"]
    assert after["summary"]["affected"]==1
    # The parent's new label has no wheat finding. The child remains a conflict
    # on the combined assessment, both in the signed preview and after applying.
    parent = manual(initial["rows"][0], 2)
    parent["pages"][0].update(text="Salt", findings=[])
    finding = save(k,dict(ctx,products=[parent]))["findings"][0]
    assert finding["status"]=="insufficient_information"
    assert finding["after"]==current()["rows"][0]["checks"][0]["status"]=="confirmed_conflict"


def test_unreadable_and_manual_corrections(packages):
    k = packages
    k.make=lambda g: dict(label(1), quality="unreadable",guidance="Retake the ingredient panel",
                          panels=[dict(text="[unreadable]",english="")], findings=[])
    request=sample(k)
    report=call(k,"package_review",**request)["products"][0]
    assert report["findings"][0]["status"]=="insufficient_information"
    page=request["products"][0]["pages"][0]
    page.update(text="May contain wheat", findings=[
        dict(kind="may_contain",value="wheat",quote="May contain wheat",accepted=True)])
    assert save(k,request)["findings"][0]["status"]=="possible_conflict"
    record,=call(k,"package_list",**args(k))["records"]
    assert record["originals"][0]["panels"][0]["text"]=="[unreadable]"
    assert record["label"]["panels"][0]["text"]=="May contain wheat"


def test_replace_evidence_and_check_identity(packages):
    k = packages
    first=sample(k, "remember")
    product=first["products"][0]
    saved=product["barcode"]
    product["barcode"]="123"
    call(k,"package_review",status=400,**first)
    product["barcode"]=saved
    save(k,first)
    record,=call(k,"package_list",**args(k))["records"]
    k.kind,k.phrase="may_contain","May contain wheat"
    ctx=args(k)
    uid=stage(k,1)["id"]
    job,pages=read_batch(k,ctx,[uid])
    data=pages[0]["label"]
    second=dict(data,target=product["target"],mode="remember",replace=dict(id=record["id"],revision=record["revision"]),
                pages=[dict(id=uid,job=job,text=data["panels"][0]["text"],
                            findings=[dict(row,accepted=True) for row in data["findings"]])])
    save(k,dict(ctx,products=[second]))
    latest,=call(k,"package_list",**args(k))["records"]
    assert latest["id"]!=record["id"]
    assert matrix(k)["rows"][0]["checks"][0]["status"]=="possible_conflict"
    assert k.client.get("/api/food_rules/labels/"+record["photos"][0]).status_code==404


def test_unclear_then_complete_scan_browser(packages):
    """A good reading must not hide an earlier unresolved scan for the same row."""
    k = packages
    k.path.write_text(json.dumps(dict(avoid=[dict(label="Avoid citric acid", terms=["citric acid"])])))
    k.groups = [1]*4
    def panel(group):
        data = dict(label(2), name="Chicken broth")
        if len(k.events) == 1 and panel.index == 3:
            data["quality"] = "partial"
            data["panels"][0]["text"] += "\n[unclear]"
            data["findings"].append(dict(value="unclear", kind="uncertain", parent="", quote="[unclear]", photo=1))
        panel.index += 1
        return data
    panel.index = 0
    k.make = panel
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "package_checks.cjs"
    response = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})", dict(
        cookie=dict(name=cookie.key, value=cookie.value), unclear=True,
        files=[panel_fixture(i,1) for i in range(4)]))
    assert response == {"errors":[]}
    assert k.events == [4, 4]


def test_large_scan_browser(packages):
    k = packages
    k.groups = [1]*10
    k.fail_request = 2
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "package_checks.cjs"
    response = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})", dict(
        cookie=dict(name=cookie.key, value=cookie.value), large=True,
        files=[panel_fixture(i, 1) for i in range(23)]))
    assert response == {"errors":[]}
    assert k.events == [10, 10, 10, 3]


def test_bulk_more_than_hundred_panels_and_ten_products(packages):
    k = packages
    ctx = args(k)
    def manual(i):
        photo = picture((i*2, 90, 210))
        upload = k.client.post(API, data={"payload":json.dumps(dict(ctx, action="package_stage")),
                                         "photos":(io.BytesIO(photo),"p.png")})
        assert upload.status_code == 200, upload.json
        return dict(id=upload.json["id"],text="Ingredients: salt, wheat",
                    findings=[dict(value=t,kind="ingredient",quote=t,accepted=True) for t in ("salt","wheat")])
    pages=[manual(i) for i in range(105)]
    assert len({p["id"] for p in pages}) == len(pages)
    target = matrix(k)["rows"][0]["id"]
    products=[dict(name="Chicken broth",mode="once",target=target,pages=pages[:90])]
    products.extend(dict(name="Chicken broth",mode="once",target=target,pages=[page]) for page in pages[90:])
    matches=call(k,"package_match",**ctx,labels=[dict(name=p["name"],variant="") for p in products])["matches"]
    assert [m["row"] for m in matches] == [target]*16
    request=dict(ctx,products=products)
    assert len(save(k,request)["findings"][0]["citations"]) == 90
    assert len(matrix(k)["rows"][0]["products"])==16
    assert not k.events


@pytest.mark.parametrize("previous", [True, False], ids=["previous-server", "retry-setup"])
def test_four_photos_with_previous_scanner_server(packages, monkeypatch, previous):
    """A long-running server can serve fresh JS alongside the previous package API."""
    k = packages
    k.groups = [1]*4
    catalog = package_reviews._catalog
    def previous_catalog(*args):
        return {"records": catalog(*args)["records"]}
    if previous:
        monkeypatch.setattr(package_reviews, "_catalog", previous_catalog)
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "package_checks.cjs"
    response = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})", dict(
        cookie=dict(name=cookie.key, value=cookie.value), previous=previous, retrySetup=not previous,
        files=[panel_fixture(i,1) for i in range(4)]))
    assert response == {"errors":[]}
    assert k.events == [4]
