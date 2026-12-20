"""The combined check must prove both premises, without a provider or a food-rule edit."""
import json

import pytest

from PushShoppingList.services import condition_restrictions as foods
from PushShoppingList.services import health_reference_allergy as allergy, health_reference_combined as combined
from test_health_reference_reviews import admin, ai, library, reviews, rules_app, source


ARTICLE = "https://pmc.ncbi.nlm.nih.gov/articles/PMC10788074/"
FDA = "https://www.fda.gov/food/nutrition-food-labeling-and-critical-foods/food-allergies"
DEFINITION = "Food allergies occur when the body's immune system reacts to certain proteins in food."
NAMED = ("Allergy to celery (Apium graveolens) is one of the most common food allergies. "
         "The next sentence describes adult prevalence.")


def page(url, body):
    return source.extract(url, f"<main><h1>Food Allergies</h1>{body}</main>".encode())


@pytest.fixture
def celery(admin, monkeypatch):
    monkeypatch.setattr(ai, "review", lambda *a, **kw: pytest.fail("unexpected provider call"))
    row = dict(library.records()["hc022"], name="Celery Allergy", aliases=[],
               description="An immune reaction to proteins in celery.", references=[ARTICLE, FDA],
               reference_details={})
    for url, sentence in [(ARTICLE, NAMED), (FDA, DEFINITION)]:
        result = reviews.run(row, url, "admin", mode="allergy", fetched_page=page(url, f"<p>{sentence}</p>"))
        assert result["attempts"] == 0 and "checks" not in result
    return row


def test_two_current_sources_required_and_order_independent(celery):
    with reviews.database() as db:
        for refs in [[ARTICLE, FDA], [FDA, ARTICLE]]:
            assessment = combined.assess(db, dict(celery, references=refs))
            assert assessment["overall"] == "verified" and assessment["supported"] == 4
            assert assessment["contributing"] == 2
            assert all(s["coverage"]["status"] == "contributing" for s in assessment["sources"])
            links = assessment["checks"]["description"]["claims"][0]["support"]
            assert [a["verified_by"] for a in links] == ["allergy_named", "allergy_definition"]
            assert [a["passage_ids"] for a in links] == [["P002"], ["P002"]]
            assert len({a["reference_id"] for a in links}) == 2
        alone = combined.assess(db, dict(celery, references=[ARTICLE]))
        assert [item["field"] for item in alone["unresolved"]] == ["description"]
        assert combined.assess(db, dict(celery, references=[FDA]))["supported"] == 0
        edited = combined.assess(db, dict(celery, description="An immune reaction to proteins in fish."))
        assert edited["overall"] == "stale" and edited["supported"] == 0
        assert not reviews.latest(db, celery, FDA)[3]  # never an AI assessment
        assert foods.ai_source(db, celery, FDA, 0) is None


@pytest.mark.parametrize("field,value", [("source_hash", "old"), ("url", ARTICLE), ("position", 3)])
def test_invalid_definition_citation_cannot_supply_mechanism(celery, field, value):
    with reviews.database() as db:
        result = json.loads(db.execute("SELECT outcome FROM reviews WHERE url=?", (FDA,)).fetchone()[0])
        result["allergy_citations"]["P002"][field] = value
        db.execute("UPDATE reviews SET outcome=? WHERE url=?", (json.dumps(result), FDA))
        assert combined.assess(db, celery)["checks"]["description"]["status"] == "unknown"


def test_changed_link_and_new_review_do_not_reuse_an_old_definition(celery):
    reviews.run(celery, FDA, "admin", mode="link", fetched_page=page(FDA, "<p>Unrelated food information.</p>"))
    with reviews.database() as db:
        state = combined.assess(db, celery)
        assert state["overall"] == "stale"
        assert state["checks"]["description"]["status"] == "unknown"


def test_local_recheck_cannot_hide_an_existing_conflict(celery):
    with reviews.database() as db:
        db.execute("""UPDATE reviews SET mode='manual', outcome=json_set(outcome,
                   '$.status','attention','$.overall','conflict','$.local_assessment',0,
                   '$.checks',json('{"name":{"status":"conflict"}}')) WHERE url=?""", (ARTICLE,))
    reviews.run(celery, ARTICLE, "admin", mode="allergy", fetched_page=page(ARTICLE, f"<p>{NAMED}</p>"))
    with reviews.database() as db:
        assert reviews.latest(db, celery, ARTICLE)[2]["overall"] == "conflict"
        assert combined.assess(db, celery)["supported"] == 0


def test_complete_index_only_for_local_review(celery):
    data = page(ARTICLE, f"<p>Background.</p><p>{NAMED}</p>")
    data["dietary_index"] = list(data["passages"].values())
    data["truncated"] = True
    data["passages"] = {"P001": data["passages"]["P001"]}
    result = reviews.run(celery, ARTICLE, "admin", mode="allergy", fetched_page=data)
    assert result["passage_count"] == 3 and not result["truncated"]
    assert result["allergy_citations"]["P003"]["text"] == NAMED
    assert data["truncated"] and "P003" not in data["passages"]
    with reviews.database() as db:
        assert combined.assess(db, celery)["overall"] == "verified"


@pytest.mark.parametrize("text", [
    "Allergy to other foods is common. A recipe contains celery.",
    "Allergy to celery is not a food allergy.", "Suspected allergy to celery was ruled out.",
    "Major food allergens: celery seeds, milk.", "Major food allergens: celeriac, eggs.",
    "Celery is not a food allergen.", "The prevalence of celery allergy was not confirmed.",
    "The patient was tested for allergy to celery.", "People with an allergy to celery.",
    "Myth: celery is a food allergen.", "Is celery a major food allergen?",
    "Celery might be a food allergen.", "Major food allergens: milk, eggs.",
])
def test_no_inference_from_mentions_denials_and_subgroups(text):
    row = dict(kind="Food allergy", category="Food allergens", name="Celery Allergy", aliases=["Milk allergy"])
    assert allergy.collect(row, page(ARTICLE, "<p>" + text + "</p>")) == {}


def test_list_needs_its_intro_and_an_independent_definition(celery):
    data = page(ARTICLE, "<p>Most food allergies are caused by:</p><ul><li>Celery</li><li>Eggs</li></ul>")
    assert list(allergy.collect(celery, data)) == ["P002", "P003"]
    for change in (dict(truncated=True), dict(navigation_only=True)):
        assert not allergy.collect(celery, dict(data, **change))
    assert not allergy.collect(dict(celery, kind="Food intolerance"), data)
    assert not allergy.collect(dict(celery, category="Digestive"), data)
    reviews.run(celery, ARTICLE, "admin", mode="allergy", fetched_page=data)
    with reviews.database() as db:
        alone = combined.assess(db, dict(celery, references=[ARTICLE]))
        assert [item["field"] for item in alone["unresolved"]] == ["name", "description"]
        assert combined.assess(db, celery)["overall"] == "verified"


def test_single_article_can_supply_two_distinct_premises(celery):
    data = page(FDA, f"<p>Major food allergens: milk, celery, and eggs.</p><p>{DEFINITION}</p>")
    reviews.run(celery, FDA, "admin", mode="allergy", fetched_page=data)
    with reviews.database() as db:
        state = combined.assess(db, dict(celery, references=[FDA]))
    assert state["overall"] == "verified" and state["sources"][0]["coverage"]["status"] == "full"
    assert [a["passage_ids"] for a in state["checks"]["name"]["claims"][0]["support"]] == [["P002"], ["P003"]]


@pytest.mark.parametrize("claim", ["An immune reaction to proteins in fish.", "A severe immune reaction to celery.",
                                   "Always an immune reaction to proteins in celery."])
def test_partial_wording_does_not_validate_extra_claims(celery, claim):
    row = dict(celery, description=claim)
    for url, text in [(ARTICLE, NAMED), (FDA, DEFINITION)]:
        reviews.run(row, url, "admin", mode="allergy", fetched_page=page(url, f"<p>{text}</p>"))
    with reviews.database() as db:
        assert combined.assess(db, row)["checks"]["description"]["status"] != "supported"
