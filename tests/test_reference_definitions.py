"""Compound definitions must be supported by the passages selected for each claim."""
import pytest

from PushShoppingList.services import health_reference_ai as ai
from PushShoppingList.services import health_reference_evidence as evidence
from PushShoppingList.services import health_reference_source as source


def document(description, category, *parts, extra=""):
    row = dict(name="Example", category=category, description=description, aliases=[],
               abbreviations=[], kind="Medical condition")
    paragraphs = "".join(f"<p>{part}</p>" for part in parts)
    html = f"<main><h1>Example</h1>{paragraphs}{extra}</main>"
    return row, source.extract("https://medlineplus.gov/example.html", html.encode())


def check(row, page, field, *groups):
    basis = "semantic_equivalence" if field == "description" else "classification_relationship"
    claims = {f"C{i:02d}": dict(evidence_type=basis, passage_ids=ids) for i, ids in enumerate(groups, 1)}
    return ai._check(dict(claims=claims), field, row, page, [])


@pytest.mark.parametrize("description,category,passages", [
    ("Blood sugar rises when the body cannot use insulin effectively or make enough.", "Metabolic",
     ["In Example, the body does not make enough insulin or does not use insulin well. "
      "Too much glucose then stays in your blood."]),
    ("Blood sugar is elevated but below the range for diabetes.", "Metabolic",
     ["When blood sugar levels are higher than normal but not high enough to be diagnosed as diabetes, "
      "you have Example."]),
    ("A form of arthritis caused by urate crystals in joints.", "Joint health",
     ["Example is a type of arthritis.", "Uric acid forms crystals. They can form in your joints, "
      "which causes Example."]),
    ("Digestive symptoms after consuming lactose, a sugar in milk.", "Digestive",
     ["Example is a condition in which you have digestive symptoms after you consume foods or drinks "
      "that contain lactose. Lactose is a sugar found in milk."]),
    ("Reflux that causes recurring symptoms or complications.", "Digestive",
     ["Gastroesophageal reflux (GER) happens when your stomach contents come back up into your esophagus.",
      "Example is a condition in which GER causes recurring symptoms or leads to complications."]),
    ("Anemia caused by insufficient iron to make hemoglobin.", "Nutritional",
     ["Example occurs when the body does not have enough iron. Example is a type of anemia.",
      "The body normally gets iron through the diet. Without iron to make hemoglobin, "
      "your blood cannot carry oxygen effectively."]),
])
def test_definition_requires_all_cited_parts(description, category, passages):
    row, page = document(description, category, *passages)
    ids = list(page["passages"])[1:]
    assert evidence.definition_candidates(row, page) == {"C01": ids}
    assert check(row, page, "description", ids)["status"] == "supported"
    if len(ids) > 1:
        for pid in ids:
            assert check(row, page, "description", [pid])["status"] != "supported"
    if category in ("Digestive", "Nutritional", "Metabolic") and not description.startswith("Blood sugar rises"):
        assert check(row, page, "category", ids)["status"] == "supported"
    assert not evidence.definition_candidates(row, dict(page, truncated=True))
    assert not evidence.definition_candidates(dict(row, name="Other condition"), page)


@pytest.mark.parametrize("sentence", [
    "When blood sugar levels are higher than normal, you have Example.",
    "When blood sugar levels are higher than normal and high enough to be diagnosed as diabetes, you have Example.",
    "When blood sugar levels are higher than normal but not high enough to be diagnosed as diabetes, "
    "you do not have Example.",
    "When blood sugar levels are higher than normal but not high enough to be diagnosed as diabetes, "
    "you have a different condition.",
])
def test_missing_or_reversed_comparison_is_not_support(sentence):
    row, page = document("Blood sugar is elevated but below the range for diabetes.", "Metabolic", sentence)
    assert evidence.definition_candidates(row, page) == {}
    assert check(row, page, "description", ["P002"])["status"] != "supported"


def test_feature_list_must_belong_to_the_condition_and_both_effects_must_be_cited():
    row, page = document(
        "A hormonal condition that can affect ovulation and metabolism.", "Hormonal",
        "Example is a set of symptoms related to a hormonal imbalance. "
        "These symptoms can include changes in metabolism.",
        extra="<h2>What is Example?</h2><p>Example has the following features:</p>"
              "<ul><li>Absence of ovulation</li></ul>")
    assert evidence.definition_candidates(row, page) == {"C01": ["P002"], "C02": ["P002", "P005"]}
    assert check(row, page, "description", ["P002"], ["P002", "P005"])["status"] == "supported"
    assert check(row, page, "description", ["P002"], ["P005"])["status"] != "supported"
    page["passages"]["P004"]["text"] = "Unlike Example, another condition has the following features:"
    assert "C02" not in evidence.definition_candidates(row, page)
