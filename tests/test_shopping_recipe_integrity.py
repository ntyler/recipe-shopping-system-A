"""Ingredient integrity checks compare evidence and never edit the list."""
from copy import deepcopy
from pathlib import Path
import subprocess

from PushShoppingList.services import (
    shopping_recipe_integrity as integrity,
    shopping_recipe_analysis as analysis, shopping_deep_estimates as deep,
    shopping_estimate_evidence as evidence,
)
from test_shopping_review_recheck import URL, kitchen8


def requirement(label="Fresh corn", hidden=False):
    ingredients = [dict(ingredient="corn", quantity="1", unit="cup", preparation="fresh",
                        alternative_id="fresh", alternative_label=label, option_type="original")]
    if hidden:
        ingredients.append(dict(ingredient="onion", quantity="1", unit="cup", preparation="chopped",
                                alternative_id="fresh", alternative_label=label, optional=True, option_type="original"))
    ingredients.append(dict(ingredient="corn", quantity="1", unit="cup", preparation="frozen",
                            alternative_id="frozen", alternative_label="Frozen corn", option_type="recipe_choice"))
    return dict(ingredient="corn", quantity="1", unit="cup", substitutions=ingredients,
                recipe_ingredient_id="corn", default_option_id="fresh")


def recipe(**kwargs):
    return dict(ingredients=[requirement(**kwargs), dict(ingredient="egg", quantity="2", unit="",
                                                         recipe_ingredient_id="egg")], servings="12")


def part(ingredient, quantity, unit, req, option, prep=""):
    return dict(ingredient=ingredient, value=quantity, unit=unit, preparation=prep, choice=[None,req,option,None])


def snapshot():
    parts = [part("corn","1","cup","corn","fresh","fresh"), part("egg","2","each","egg","original:egg")]
    return dict(id="test", contributions=[dict(recipe_url=URL, recipe_name="Bread", direct_snapshot="saved",
                servings=12, shopping_scale=1, items=[dict(quantity_parts=[p]) for p in parts])])


def test_snapshot_extra_ingredients_appear_once_without_any_writes():
    data = snapshot()
    extra = [part("onion","1","cup","corn","fresh","chopped"),part("egg","4","each","egg","original:egg")]
    data["contributions"][0]["items"].append(dict(quantity_parts=extra))
    original = recipe()
    before = deepcopy((data, original))
    checks = integrity.saved_checks([data], originals={URL: original})
    assert checks["test"][0]["details"] == ["Extra on list · egg, onion"]
    assert (data, original) == before
    assert not integrity.saved_checks([snapshot()], originals={URL: original})


def test_saved_choice_is_independent_of_later_cart_option_and_uses_captured_servings():
    data = snapshot()
    source = data["contributions"][0]
    source.update(servings=24, shopping_scale=2)
    source["items"][0]["quantity_parts"] = [part("corn","32","tablespoon","corn","frozen","frozen")]
    source["items"][1]["quantity_parts"][0]["value"] = "4"
    assert not integrity.saved_checks([data], originals={URL: recipe(hidden=True)})
    new = recipe()
    new["ingredients"][0]["substitutions"].pop()
    result = integrity.saved_checks([data], originals={URL:new})
    assert "selected option" in str(result)


def test_differences_follow_the_recipe_without_timestamp_or_title_changes(monkeypatch):
    original = recipe()
    data = snapshot()
    monkeypatch.setattr(integrity.recipes, "load_saved_recipe_outputs", lambda urls:{URL: original})
    assert not integrity.saved_checks([data])
    original["ingredients"][1]["quantity"] = "3"
    assert "Different amount or preparation · egg" in str(integrity.saved_checks([data]))
    original["ingredients"].append(dict(ingredient="sugar", quantity="1", unit="cup", recipe_ingredient_id="sugar"))
    assert "Only in recipe · sugar" in str(integrity.saved_checks([data]))
    assert "unavailable" in str(integrity.saved_checks([data], originals={}))
    assert not integrity.saved_checks([dict(data,id="current"),dict(id="manual",contributions=[dict(items=[])])])


def test_shopping_preparation_does_not_flag_a_cut_but_preserves_volume_and_product_form():
    data, original = snapshot(), recipe()
    original["ingredients"][1]["preparation"] = "hard-boiled"
    assert not integrity.saved_checks([data], originals={URL:original})
    corn = data["contributions"][0]["items"][0]
    corn["quantity_parts"][0]["preparation"] = ""
    corn["components"] = [dict(ingredient="corn", preparation="fresh")]
    assert not integrity.saved_checks([data], originals={URL:original})
    corn["quantity_parts"][0]["preparation"] = "frozen"
    assert "Different amount or preparation · corn" in str(integrity.saved_checks([data], originals={URL:original}))
    assert integrity._line(dict(ingredient="onion", value="1", unit="cup", preparation="chopped")) != (
        integrity._line(dict(ingredient="onion", value="1", unit="cup", preparation="minced")))


def test_missing_labels_and_intentional_bundles_are_distinct():
    parts = [part("corn","1","cup","corn","fresh","fresh"), part("egg","2","each","egg","original:egg"),
             part("onion","1","cup","corn","fresh","chopped")]
    assert "also adds" in str(integrity.compare(recipe(hidden=True), parts, {}, 1, complete=True))
    assert not integrity.compare(recipe(label="Corn + onion", hidden=True), parts, {}, 1, complete=True)


def test_live_recipe_uses_active_selection_and_ignores_manual_additions():
    source = snapshot()["contributions"][0]
    parts = [dict(i["quantity_parts"][0], url=URL, label="Bread", editor=dict(requirement=r, option=o, component=0))
             for i,r,o in zip(source["items"], ("corn","egg"), ("fresh","original:egg"))]
    inputs = {1:parts,2:[dict(ingredient="sugar", quantity="extra", manual=True)]}
    assert not integrity.current_checks(inputs, {URL:recipe()}, {URL:{"corn":"fresh"}}, {})
    checks = integrity.current_checks(inputs, {URL:recipe()}, {URL:{"corn":"frozen"}}, {})
    assert "different options" in str(checks) and "sugar" not in str(checks)


def test_deep_review_rejects_disguised_bundle_and_duplicate_reference(kitchen8):
    rows = kitchen8[0]
    recipe_data = evidence.recipes.load_saved_recipe_outputs([URL])[URL]
    option = recipe_data["ingredients"][0]["substitutions"]
    for item in option[:2]:
        item["alternative_label"] = "corn"
    problems = {}
    assert deep.suggest({"onion": rows["onion"]}, reasons=problems) == ({}, "")
    assert "also adds" in problems["onion"]["reason"]
    for item in option[:2]:
        item["alternative_label"] = "corn + onion"
    assert "onion" in analysis.Review(rows).offers
    rows["onion"]["sources"].append(deepcopy(rows["onion"]["sources"][0]))
    assert "twice" in analysis.Review(rows).problems["onion"]


def test_warning_markup_is_escaped_and_disclosure_follows_the_label():
    js = Path(__file__).resolve().parents[1] / "PushShoppingList" / "static" / "js"
    code = """
    const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
    const env = {document:{querySelector:()=>null,getElementById:()=>null,addEventListener:()=>{}},window:{},sessionStorage:{getItem:()=>null}};
    vm.createContext(env);
    for(const file of ['shopping-totals.js','ingredient-choices.js']){
        vm.runInContext(fs.readFileSync(file,'utf8'),env);
    }
    const items = [{ingredient:'corn',preparation:'fresh'}, {ingredient:'onion',quantity:'1',unit:'cup'}];
    assert.match(env.recipeChoiceDisclosure('Fresh corn',items),/also adds 1 cup onion/);
    assert.equal(env.recipeChoiceDisclosure('Corn + onion',items),'');
    assert.equal(env.window.ShoppingTotals.recipeChecks([]),'');
    const warning=env.window.ShoppingTotals.recipeChecks([{recipe:'<b>bread',details:['<img src=x>']}]);
    assert(!warning.includes('<img') && warning.includes('&lt;b&gt;bread'));
    """
    subprocess.run(["node", "-e", code], cwd=js, check=True)
