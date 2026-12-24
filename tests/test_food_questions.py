"""Source-specific disclosure and question workflows. All provider calls are mocked."""
from datetime import date, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import session

from PushShoppingList.services import food_question_jobs as jobs, food_questions as questions
from PushShoppingList.services import food_question_languages as languages
from PushShoppingList.services.food_rules_service import DEFAULT_FOOD_RULES
from PushShoppingList.services import recipe_edit_service as editor, recipe_food_review
from PushShoppingList.services import job_service, recipe_discovery
from test_ingredient_assessments import studio, execute, enable
from test_ingredient_restrictions import wheat_recipe, liquid, RULES
from test_recipe_food_review import reviewed, URL
from test_rules_editor import rules_app, data_dir
from test_mobile_recipes import recipe_client
from test_ingredient_image_lightbox import run_browser
from test_ingredient_inline_editor import editor_app, tomato
from test_recipe_master_data_routes import sign_in

API = "/api/food_rules/questions"
SAUCE = "Crema de Huancaína sauce"
ITEM = {"ingredient": SAUCE}
ANSWER = "Our crackers contain wheat flour."
QUESTION = dict(primary="What do you use to thicken the sauce?",
                followups=["Could you share the label for any prepared mix?"],
                reason="The ingredients in the sauce are uncertain.")
SPANISH = dict(primary="¿Qué usan para espesar la salsa?",
               followups=["¿Podrían compartir la etiqueta de la mezcla?"])
FACT = dict(kind="contains", value="wheat flour", quote=ANSWER)


@pytest.fixture
def kitchen(studio, monkeypatch):
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, {**before, "recipe_title": "Papas a la Huancaína", "restaurant_name": "Pisco Mar",
                                       "cuisine": "Peruvian",
                                       "ingredients": [ITEM, {"ingredient": "Water"}]})
    studio.events = []

    def respond(client, request, **kwargs):
        kind = request["response_format"]["json_schema"]["name"]
        payload = json.loads(request["messages"][1]["content"])
        studio.events.append((kind, payload))
        result = {"food_generate": QUESTION, "food_translate": SPANISH,
                  "food_analyze": dict(facts=[FACT], remaining=["Is any equipment shared?"])}[kind]
        if kind == "food_translate" and "TERM1X" in payload["primary"]:
            result = dict(primary="¿Pueden comprobar si contiene TERM1X?", followups=[])
        if kind == "food_translate" and len(payload["followups"]) == 2:
            result = dict(SPANISH, followups=[*SPANISH["followups"], "¿Podrían comprobar también si contiene gluten?"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    monkeypatch.setattr(jobs, "throttled_chat_completion", respond)
    monkeypatch.setattr(jobs, "record_openai_usage", lambda *a, **kw: studio.usage.append(kw))
    monkeypatch.setattr(jobs, "dispatch", execute)
    return studio


@pytest.mark.parametrize("title,cuisine,metadata,expected", [
    ("Papas a la Huancaína", "Peruvian", {}, "es"),
    ("Coq au Vin", "French", {}, "fr"),
    ("Spaghetti Carbonara", "Italian", {}, "it"),
    ("Ramen", "Japanese", {}, "ja"),
    ("Feijoada", "Brazilian", {}, "pt"),
    ("Ramen", "Japanese", {"menu_language":"fr-CA","website_language":"ja"}, "fr"),
    ("Ramen", "Japanese", {"original_language":"English"}, "en"),
    ("Soup", "", {"restaurant_address":"Paris, France"}, "fr"),
    ("Soup", "", {"inferred_menu_language":"th"}, "th"),
    ("Soup", "", {"source_menu_url":"https://example.org/de/menu"}, "de"),
    ("Soup", "French", {}, None),
    ("Ramen", "Italian", {}, None),
    ("", "", {}, None),
])
def test_language_suggestions(title, cuisine, metadata, expected):
    code, evidence = languages.recommend(metadata, title, cuisine, "")
    assert code == expected
    assert bool(evidence) == bool(expected)


def test_language_preference_owner_and_restaurant(kitchen):
    k = kitchen
    report = call(k)["languages"]
    assert report["recommended"] == "es" and report["saved"] is None
    assert "dish name" in report["reason"] and "Peruvian" in report["reason"]
    data = context(k)
    call(k, "language", language="fr", **data)
    assert call(k)["languages"]["saved"] == "fr"
    assert not call(k, **payload(), recipient="author")["languages"]["remember"]
    call(k, "language", language="unknown", status=400, **data)
    call(k, "language", language="es", status=400, **context(k, dict(payload(),recipient="author")))
    assert call(k)["languages"]["saved"] == "fr"
    source = dict(restaurant_name="Pisco Mar", restaurant_id="A", restaurant_address="First")
    scoped = lambda recipe, url=URL: languages.restaurant_key(recipe, url, "restaurant")
    assert scoped(source) == scoped(source, URL+"-second-dish")
    assert scoped(source) != scoped(dict(source, restaurant_id="B"))
    assert scoped(source) != scoped(dict(source, restaurant_address="Second"))
    assert not scoped({})
    with k.app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert not questions.knowledge.snapshot().get("question_languages")
    call(k, "language", language=None, **data)
    assert call(k)["languages"]["saved"] is None
    assert not k.events


def test_translation_scope_and_read_only_cache(many_checks):
    k = many_checks
    message = dict(primary=QUESTION["primary"],followups=QUESTION["followups"])
    options = dict(context(k), message=message, language="es")
    assert call(k,"translate",cache_only=True,**options)["status"] == "missing"
    call(k,"translate",status=400,**options)
    for invalid in ("en","invalid",None,["ar"]):
        call(k,"translate",status=400,consent=True,**dict(options,language=invalid))
    assert not k.events
    first = task(k,"translate",**options)
    assert first["result"] == SPANISH
    assert call(k,"translate",cache_only=True,**options)["job"] == first["job"]
    for other in (dict(language="fr"), dict(selected_concerns=[]),
                  dict(message=dict(message,primary="Which flour?")),
                  dict(message=dict(message,followups=["Could you check the label?"])),
                  dict(message=dict(message,followups=[*message["followups"], "Could you also check for soy?"])),
                  context(k,dict(payload(),recipient="manufacturer"))):
        assert call(k,"translate",cache_only=True,**{**options,**other})["status"] == "missing"
    assert len(k.usage) == 1
    assert k.events == [("food_translate", message)]


def test_translation_punctuation_and_preservation():
    source = dict(primary="Is TERM1X used?", followups=["Is the oil shared?"])
    for primary in ("هل يحتوي على TERM1X؟","含有TERM1X？","Contient-il TERM1X ?"):
        assert jobs.validate("translate",dict(source,primary=primary),source)["primary"] == primary
    for value in (dict(source,primary="Is this used?"),dict(source,primary="TERM2X?"),
                  dict(source,primary="TERM1X TERM1X?"),dict(primary="Quelle huile ?",followups=["TERM1X?"])):
        with pytest.raises(ValueError):
            jobs.validate("translate",value,source)


def test_languages_browser(kitchen, monkeypatch):
    k = kitchen
    translations = {
        "Spanish": "¿Podrían verificar si hay gluten en la crema de huancaína o en algún ingrediente añadido durante la preparación?",
        "Portuguese": "Poderiam verificar se há glúten no creme de huancaína ou em algum ingrediente adicionado durante o preparo?",
        "French": "Pourriez-vous vérifier si la sauce huancaína ou les ingrédients ajoutés pendant la préparation contiennent du gluten ?",
        "Arabic": "هل يمكنكم التحقق من وجود الغلوتين في صلصة هوانكاينا أو أي مكونات أضيفت أثناء التحضير؟",
        "Japanese": "ワンカイーナソースや調理中に加えた材料にグルテンが含まれているか確認していただけますか？",
    }

    def respond(client, request, **kwargs):
        system, content = request["messages"]
        language = next(name for name in translations if "into " + name + "." in system["content"])
        message = json.loads(content["content"])
        assert set(message) == {"primary", "followups"}
        k.events.append(language)
        result = dict(primary=translations[language],followups=message["followups"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    monkeypatch.setattr(jobs,"throttled_chat_completion",respond)
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value,"languages":True})
    assert result["errors"] == []
    assert k.events == list(translations)
    assert len(k.usage) == len(translations)


def payload(*items):
    return dict(url=URL, items=[dict(item=v) for v in (items or (ITEM,))])


def call(k, action="inspect", status=200, **data):
    response = k.client.post(API, json=dict(data or payload(), action=action))
    assert response.status_code == status, response.json
    return response.json


def context(k, data=None):
    body = data or payload()
    report = call(k, **body)
    return dict(body, context=report["context"], target=report["items"][0]["key"])


def task(k, action="generate", **data):
    queued = call(k, action, consent=True, **data)
    return call(k, "progress", job=queued["job"])


def record(k, **kwargs):
    values = dict(**context(k), answer=ANSWER, date=date.today().isoformat(), source="chef", business="Pisco Mar",
                  complete=False, facts=[FACT], confirm=True)
    return call(k, "save", **{**values, **kwargs})


def test_questions_explicit_dedup_private(kitchen):
    k = kitchen
    data = context(k, payload(dict(ITEM, notes="patient confidential")))
    assert not k.events
    call(k, "generate", status=400, **data)
    first = task(k, **data)
    assert first["result"] == QUESTION
    assert task(k, **data)["job"] == first["job"]
    assert len(k.events) == len(k.usage) == 1
    assert not any(v in str(k.events) for v in ("confidential", "My Profile", URL, "No Gluten"))
    assert k.events[0][1]["recipient"] == "restaurant"
    assert not job_service.job_for_client(job_service.get_job(first["job"]), include_input=True).get("input_payload")
    assert task(k, "translate", message=dict(primary=QUESTION["primary"], followups=QUESTION["followups"]),
                **data)["result"] == SPANISH
    assert task(k, refresh=True, **data)["job"] != first["job"]


def test_extraction_requires_confirmation_and_scope(kitchen):
    k = kitchen
    data = context(k)
    result = task(k, "analyze", answer=ANSWER, **data)
    assert result["result"]["facts"] == [FACT]
    assert call(k)["items"][0]["state"] == "unknown"
    call(k, "save", **data, status=400, confirm=False)
    saved = record(k, analysis=result["job"])
    info = saved["items"][0]
    assert info["state"] == "confirmed_conflict"
    assert info["history"][0]["facts"][0]["origin"] == "AI reviewed"
    assert saved["changed"][0]["after"] == "confirmed_conflict"
    assert call(k, **payload(dict(ITEM, purchasable_item="Brand Two")))["items"][0]["history"] == []
    assert call(k, items=payload()["items"])["items"][0]["history"] == []
    assert k.client.post("/api/food_rules/ingredients", json=dict(items=[ITEM])).json["rows"][0]["state"] == "unknown"
    assert k.client.post("/api/food_rules/ingredients", json=dict(url=URL, items=[ITEM])).json["rows"][0]["state"] == "confirmed_conflict"
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        assert recipe_food_review.summary(recipe, RULES)["conflicts"] == 1
        assert recipe_food_review.summary({**recipe, "restaurant_address": "Branch B"}, RULES)["conflicts"] == 0
        assert recipe["ingredients"][0] == ITEM


def test_answer_edit_delete_stale_revision(kitchen):
    k = kitchen
    old = record(k)["items"][0]["history"][0]
    ref = {key: old[key] for key in ("id", "revision")}
    changed = record(k, **ref, answer="Unknown", facts=[])["items"][0]
    assert changed["state"] == "unknown" and changed["history"][0]["original"] == ANSWER
    call(k, "delete", **context(k), **ref, confirm=True, status=400)
    ref["revision"] = changed["history"][0]["revision"]
    assert call(k, "delete", **context(k), **ref, confirm=True)["items"][0]["history"] == []


@pytest.mark.parametrize("kind,value,expected", [
    ("excludes", "gluten", "no_identified_conflict"), ("excludes", "soy", "unknown"),
    ("cross_contact", "gluten", "cross_contact"), ("possible", "wheat", "potential_conflict"),
    ("unknown", "thickener", "unknown"), ("contains", "saltine crackers", "potential_conflict")])
def test_partial_disclosure(kitchen, kind, value, expected):
    answer = kind + " " + value
    result = record(kitchen, answer=answer, facts=[dict(kind=kind, value=value, quote=answer)])
    assert result["items"][0]["state"] == expected
    assert [c["state"] for c in result["concerns"]] == ([] if kind == "excludes" and value == "gluten" else [expected])


@pytest.fixture
def many_checks(kitchen, tmp_path):
    rules = [*DEFAULT_FOOD_RULES["avoid"], dict(label="No gluten", terms=["gluten"]),
             dict(label="Private note", terms=["GLUTEN"])]
    review = [dict(label="Review concentrated iodine sources", terms=["kelp","dulse"])]
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({"avoid":rules,"review":review}))
    return kitchen


def test_only_selected_checks_are_shared(many_checks):
    k = many_checks
    data = dict(payload({"ingredient":"Bouillon cubes"}), bundle=["chicken broth", "Bouillon cubes"])
    report = call(k, **data)
    assert len(report["concerns"]) == 16
    assert report["concerns"][0]["name"] == "Gluten"
    assert {"MSG","BHT","BHA","Nitrates","Sweeteners"} <= {c["name"] for c in report["concerns"]}
    assert report["selected_concerns"] == [c["id"] for c in report["concerns"][:3]]
    assert report["shared"]["ingredients"][0]["bundle"] == data["bundle"]
    assert "brand of bouillon cubes" in report["wording"]["primary"]
    assert not k.events
    ids = {c["name"]: c["id"] for c in report["concerns"]}
    old = context(k, data)
    for invalid in ("gluten", ["bogus"], [ids["Gluten"]] * 2, [{}]):
        call(k, "generate", **old, selected_concerns=invalid, status=400, consent=True)
    call(k, "generate", **context(k), selected_concerns=[ids["Gluten"]], status=400, consent=True)
    first = task(k, **old, selected_concerns=[ids["Gluten"]])
    assert k.events[-1][1] == report["shared"]
    assert [t["food"] for t in k.events[-1][1]["ingredients"][0]["topics"]] == ["gluten"]
    assert task(k, **old, selected_concerns=[])["job"] != first["job"]
    assert k.events[-1][1]["ingredients"][0]["topics"] == []
    assert "gluten" not in str(k.events[-1][1])
    assert not any(t in str(k.events) for t in ("Private note", "citric acid", "My Profile", "No gluten"))
    enable(k, custom=True)
    custom = context(k, dict(data,custom=True))
    task(k, **custom, selected_concerns=[ids["Citric acid"]])
    assert [t["food"] for t in k.events[-1][1]["ingredients"][0]["topics"]] == ["citric acid"]


def test_concerns_keep_rules_together_and_reminders_separate(kitchen, tmp_path):
    rules = dict(avoid=[dict(label="My personal label",terms=["soy","soya"]),
                        dict(label="My personal label",terms=["gluten"])],
                 require=[dict(label="Buy organic",terms=["organic"])])
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    data = dict(items=[dict(item=ITEM,alternative=True)],include_alternatives=True)
    report = call(kitchen, **data)
    assert report["items"][0]["alternative"]
    assert report["items"][0]["shopping"] == ["Buy organic"]
    assert {c["name"] for c in report["concerns"]} == {"Soy or soya", "Gluten"}
    assert "personal label" not in str(report["shared"])
    assert "Buy organic" not in str(report["shared"])
    assert call(kitchen, **payload({"ingredient":"Water"}))["concerns"] == []


def test_review_cards_reuse_question_order_without_exporting_rule_terms(many_checks):
    report = call(many_checks)
    data = many_checks.client.post("/api/recipe_preview", json={"url": URL, "include_food_review": True}).json
    card = next(iter(data["food_review"]["groups"][0].values()))[0]
    assert [c["name"] for c in card["concerns"]] == [c["name"] for c in report["concerns"]]
    for concern, group in zip(report["concerns"], card["concerns"]):
        assert concern["outcome"] == card["issues"][group["issues"][0]]["outcome"]
    assert sorted(i for c in card["concerns"] for i in c["issues"]) == list(range(len(card["issues"])))
    assert all(set(c) == {"name", "issues"} for c in card["concerns"])
    assert all("terms" not in issue for issue in card["issues"])
    assert "concerns" not in json.dumps(data["recipe"])
    assert not many_checks.events and not many_checks.calls


def test_question_selector_sizes_browser(kitchen, tmp_path):
    foods = ["ginger", "garlic", "onion", "cumin", "turmeric", "citric acid", "nitrates", "nitrites",
             "red dye", "MSG", "BHA", "BHT", "sweeteners", "chocolate liquor", "propyl paraben",
             "potassium bromate", "hydrogenated oils", "titanium dioxide"]
    rules = [dict(label="No " + food, terms=[food]) for food in foods]
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({"avoid": rules}))
    items = [" ".join(foods[:n]) for n in range(1, 5)] + [SAUCE + " with " + " ".join(foods[:5])]
    with kitchen.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, {**recipe, "ingredients": [dict(ingredient=name) for name in items]})
    cookie = kitchen.client.get_cookie(kitchen.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(kitchen.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value, "sizes":[1, 2, 3, 4, len(foods)]})
    assert result["errors"] == []
    assert not kitchen.events and not kitchen.calls


def test_mixed_check_cards_browser(kitchen, tmp_path):
    rules = [dict(label="No " + name, terms=[name.lower()]) for name in
             ("Ginger", "Garlic", "Onion", "Cumin", "Citric acid")]
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({"avoid":rules}))
    with kitchen.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, {**recipe, "ingredients":[
            dict(ingredient="Ginger garlic onion"),
            dict(ingredient=SAUCE + " with ginger garlic onion and cumin"),
        ]})
    cookie = kitchen.client.get_cookie(kitchen.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(kitchen.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value, "mixed":True})
    assert result["errors"] == []
    assert not kitchen.events and not kitchen.calls


def test_many_checks_browser(many_checks):
    k = many_checks
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = editor.load_recipe_output(URL)
        broth = dict(ingredient="chicken broth", recipe_ingredient_id="broth", default_option_id="stock",
                     substitutions=[
                         dict(ingredient=name, quantity=amount, unit="cup", alternative_id=key,
                              alternative_label=label, alternative_component_order=i,
                              option_type="original" if key == "stock" else "recipe_choice")
                         for key, label, parts in [
                             ("stock","chicken broth + Bouillon cubes",[("chicken broth","2"),("Bouillon cubes","1")]),
                             ("veg","vegetable broth",[("vegetable broth","2")])]
                         for i,(name,amount) in enumerate(parts)])
        editor.save_recipe_output(URL, {**before, "ingredients":[broth,ITEM]})
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value, "many":True})
    assert result["errors"] == []
    assert [kind for kind, _ in k.events] == ["food_generate","food_translate"]
    assert k.events[0][1] == result["shared"]
    assert k.events[0][1]["ingredients"][0]["topics"] == []
    assert all(t not in str(k.events) for t in ("gluten","citric acid","MSG","My Profile","No nitrates"))


def test_expiration_and_contradictory_sources(kitchen):
    k = kitchen
    old = record(k, date=(date.today()-timedelta(days=92)).isoformat())
    assert old["items"][0]["state"] == "unknown"
    assert old["items"][0]["history"][0]["expired"]
    record(k)
    reply = "No wheat flour."
    disputed = record(k, answer=reply, facts=[dict(kind="excludes", value="wheat flour", quote=reply)])
    assert disputed["items"][0]["state"] == "potential_conflict"


def test_phone_read_aloud_browser(kitchen):
    cookie = kitchen.client.get_cookie(kitchen.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(kitchen.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value, "phone":True})
    assert result["errors"] == []
    assert not kitchen.events and not kitchen.usage


def test_questions_browser(kitchen):
    k = kitchen
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["errors"] == []
    assert len(k.events) == 3
    assert call(k)["items"][0]["state"] == "confirmed_conflict"
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output(URL)["ingredients"][0] == ITEM


def test_master_question_browser(editor_app, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    before = tomato()
    with editor_app.test_client() as client:
        sign_in(client, "user-a")
        cookie = client.get_cookie(editor_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_questions.cjs"
    result = run_browser(editor_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value, "master": before["id"]})
    assert not result["errors"]
    assert tomato() == before


@pytest.mark.parametrize("name,expected", [
    ("Teriyaki sauce", "potential_conflict"), ("Chicken broth", "no_identified_conflict"),
    ("Breaded fried calamari", "potential_conflict"), ("Salad dressing", "unknown"),
    ("Mystery sauce", "unknown"), ("Wheat", "confirmed_conflict"), ("Water", "no_identified_conflict"),
])
def test_ingredient_context(kitchen, name, expected):
    data = payload({"ingredient": name})
    report = call(kitchen, **data)
    assert report["items"][0]["state"] == expected
    report = call(kitchen, **data, whole=True)
    assert bool(report["local"]) == (expected != "no_identified_conflict")
    assert not kitchen.events


@pytest.mark.parametrize("kind,who", [
    ("restaurant_menu", "restaurant"), ("commercial", "manufacturer"), ("store", "store"),
    ("homemade", "home"), ("web", "author"), ("", "unknown")])
def test_context_detection(kind, who):
    url = "https://example.com" if kind else ""
    assert questions.recipient({"source_type":kind}, url) == who


def test_consolidation_and_selected_alternatives(kitchen):
    k = kitchen
    sauce = dict(ITEM, ingredient_groups=[liquid("water")])
    data = payload(sauce, sauce)
    data["items"].append(dict(item={"ingredient":"Teriyaki sauce"}, alternative=True))
    selected = call(k, **data, whole=True)
    assert [item["name"] for item in selected["items"]] == [SAUCE]
    assert "wheat" not in str(selected["shared"]).lower()
    alternate = call(k, **data, whole=True, include_alternatives=True)
    assert {item["name"] for item in alternate["items"]} == {SAUCE, "Wheat", "Teriyaki sauce"}
    assert selected["context"] != alternate["context"]
    assert all(row["alternative"] for row in alternate["items"] if row["name"] != SAUCE)
    assert len(alternate["shared"]["ingredients"]) == 3


def test_profile_changes_privacy_custom_matching_and_no_rules(kitchen, tmp_path):
    k = kitchen
    old = context(k)
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(json.dumps({"avoid":[dict(label="Personal condition",terms=["gelatin"]),
                                         dict(label="No gluten",terms=["gluten"])]}))
    call(k, "generate", **old, consent=True, status=400)
    enable(k, custom=True)
    local = call(k, **payload())
    assert "gelatin" not in str(local["shared"])
    data = context(k, dict(**payload(),custom=True))
    task(k, **data)
    assert "gelatin" in str(k.events)
    assert "Personal condition" not in str(k.events)
    assert "gluten" in str(k.events)
    path.write_text(json.dumps({"avoid":[]}))
    assert not call(k, whole=True, **payload())["local"]


def test_exclusion_leaves_other_findings_and_wheat(kitchen, tmp_path):
    k = kitchen
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({"avoid":[
        dict(label="No soy",terms=["soy"]),dict(label="No gluten",terms=["gluten"])]}))
    reply = "No gluten."
    result = record(k, answer=reply, facts=[dict(kind="excludes", value="gluten", quote=reply)])
    assert result["items"][0]["labels"] == ["No soy"]
    assert result["changed"][0]["resolved"] == ["No gluten"]
    result = record(k)
    assert result["items"][0]["state"] == "confirmed_conflict"


def test_task_owner_and_answer_owner(kitchen):
    k = kitchen
    record(k)
    data = context(k)
    first = task(k, **data)
    user = k.app.test_client()
    assert user.post(API, json=payload()).status_code in (401, 403)
    with user.session_transaction() as sess:
        sess["user_id"] = "user-b"
    assert user.post(API, json=dict(action="progress",job=first["job"])).status_code == 400
    with k.app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert not questions.knowledge.snapshot()["answers"]


def test_cancellation_and_duplicate_submissions(kitchen, monkeypatch):
    k = kitchen
    pending = []
    monkeypatch.setattr(jobs, "dispatch", pending.append)
    data = context(k)
    first = call(k, "generate", consent=True, **data)
    assert call(k, "generate", consent=True, **data)["job"] == first["job"]
    assert len(pending) == 1
    assert k.client.post("/api/jobs/"+first["job"]+"/cancel").status_code == 200
    assert call(k, "generate", consent=True, **data)["job"] != first["job"]
    assert not k.events


@pytest.mark.parametrize("issue", ["timeout","allowance","invalid","no_api_key"])
def test_failure_retains_answer_and_allows_retry(kitchen, monkeypatch, issue):
    k = kitchen
    data = context(k)
    with monkeypatch.context() as patch:
        if issue == "timeout":
            patch.setattr(jobs,"generate",lambda *args: (_ for _ in ()).throw(TimeoutError()))
        if issue == "allowance":
            patch.setattr(recipe_discovery,"openai_usage_dashboard_for_user",lambda user:{"monthly_tokens_remaining":0})
        if issue == "invalid":
            patch.setattr(jobs,"throttled_chat_completion",lambda *args,**kw:None)
        if issue == "no_api_key":
            patch.delenv("OPENAI_API_KEY")
        assert task(k, **data)["status"] == "failed"
    assert task(k, **data)["status"] == "completed"


@pytest.mark.parametrize("bad", [
    dict(primary="<script>alert(0)</script>"),dict(followups=["A"]*4),
    dict(followups=[QUESTION["primary"]]),dict(reason="https://untrusted.example"),dict(unexpected=True)])
def test_reject_bad_output(bad):
    with pytest.raises(ValueError):
        jobs.validate("generate", {**QUESTION,**bad}, {})


def test_validation_of_quotes_and_translation():
    with pytest.raises(ValueError):
        jobs.validate("analyze",dict(facts=[FACT], remaining=[]),dict(answer="No comment"))
    with pytest.raises(ValueError):
        jobs.validate("translate",SPANISH,dict(followups=[]))


def test_dispatch_with_real_job_handler(kitchen,monkeypatch):
    from PushShoppingList.services import ingredient_assessment_jobs
    monkeypatch.setattr(jobs,"dispatch",ingredient_assessment_jobs.dispatch)
    monkeypatch.setattr(jobs.queue,"inline_jobs_enabled",lambda:True)
    assert task(kitchen, **context(kitchen))["status"] == "completed"


def test_known_subingredients_and_no_private_text(kitchen):
    data = payload(dict(ITEM, notes="Personal details", ingredients=["Wheat", "Cream"]))
    report = call(kitchen, **data)
    shared = report["shared"]
    assert shared["ingredients"][0]["listed_ingredients"] == ["wheat","cream"]
    assert "Personal details" not in str(shared)
    assert "user-a" not in str(shared)
    assert shared["recipe"]["restaurant"] == "Pisco Mar"
    assert not call(kitchen, **data, recipient="manufacturer")["shared"]["recipe"]["restaurant"]


def test_source_and_accepted_answer_invalidate_cache(kitchen):
    k = kitchen
    old = context(k)
    task(k, **old)
    record(k)
    call(k, "generate", **old, consent=True, status=400)
    task(k, **context(k))
    assert k.events[-1][1]["ingredients"][0]["reported"] == [dict(kind="contains",value="wheat flour")]
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        second = URL + "-branch"
        editor.save_recipe_output(second, dict(recipe_title="Same food",source_url=second,ingredients=[ITEM],
                                              restaurant_name="Pisco Mar",restaurant_address="Other branch"))
    data = {**payload(),"url":second}
    assert call(k, **data)["items"][0]["history"] == []
    task(k, **context(k,data))
    assert len(k.events) == 3


def test_household_selection_changes_cache(kitchen, monkeypatch):
    k = kitchen
    original = recipe_food_review.profile_context
    old = context(k)
    def another_member():
        household, rules, label = original()
        return SimpleNamespace(selection=["different person"], names=household.names), rules, label
    monkeypatch.setattr(recipe_food_review, "profile_context", another_member)
    assert old["context"] != context(k)["context"]
    call(k, "generate", **old, consent=True, status=400)


def test_provider_cannot_upgrade_omissions_or_override_verified_information(kitchen):
    k = kitchen
    response = "We add salt."
    result = record(k, answer=response, complete=True, facts=[dict(kind="contains",value="salt",quote=response)])
    assert result["items"][0]["state"] == "unknown"
    reply = task(k, "analyze", answer=ANSWER, **context(k))
    call(k, "save", **context(k), analysis=reply["job"], answer=response, confirm=True,
         complete=True, facts=[], source="staff", date=date.today().isoformat(),business="Pisco Mar",status=400)
    assert len(call(k)["items"][0]["history"]) == 1
