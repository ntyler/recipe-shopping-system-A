"""Pantry benchmark v1. Editorial expectations only. No application imports.

The unit is a scoped finding for one configured rule. A negative is a negative
text/identity control, never an assertion of safe consumption. Recipes carry
both a dish target and independent ingredient-level expectations.
"""
import json

CASES = []
HELD = {"tree", "peanut", "crustacea", "mollusc", "sweetener", "colour",
        "nitrogen", "choice", "dessert", "seafood", "soup", "certification",
        "restaurant", "protein", "mayo", "oyster", "curry", "tamari"}
STATES = {
    "P": ("confirmed", "conflict", "Identify the declared ingredient or its documented source"),
    "N": ("no_match", "none", "No affirmative match in the supplied scope. No guarantee of absence"),
    "M": ("possible", "review", "Identify a possibility only and ask for the exact label or preparation"),
    "X": ("cross_contact", "review", "Identify shared handling separately from composition"),
    "U": ("unknown", "review", "Explain missing evidence and request source or formulation"),
    "V": ("verified", "scoped", "Limit the exception to the supplied verification"),
    "F": ("preferred", "preference", "Show the matching preference term"),
    "R": ("required", "met", "Show the matching requirement"),
    "A": ("missing", "unmet", "Request the missing attribute without claiming presence"),
}
STANDARD = set("egg milk peanut sesame wheat gluten soy shellfish fish mustard".split()) | {"tree nuts"}


def case(family, kind, target, state, product, ref="fixture", *, category="avoid", evidence="label",
         relation="direct", notes="", unresolved=False, recipe=None, cache=None):
    name = product.get("name") or product.get("ingredients") or product.get("allergen_statement")
    terms = target.split("|")
    findings = {"U": ["M"], "M": ["U"], "X": ["M"]}.get(state, [])
    title, severity, explanation = STATES[state]
    code = f"{family}-{1 + sum(c['family'] == family for c in CASES):02}"
    CASES.append(dict(
        id=code, family=family, split="held" if family in HELD else "dev",
        name=name if isinstance(name, str) else name[0]["ingredient"],
        original=product, preparation=notes, product_info=product.get("brand", ""),
        rule=dict(label=category.title() + " " + target.replace("|", " or "), terms=terms),
        category=category, restriction="standard" if target in STANDARD else "custom",
        ingredient_category=kind, evidence=evidence, relationship=relation,
        scope="recipe" if recipe else "product" if evidence in ("manufacturer", "attribute", "warning",
                                                                   "declaration", "description") else "general",
        complexity="dish" if recipe else "nested" if relation == "nested" else
                   "compound" if kind in ("blend", "mixed", "formulation") else "single",
        expected=state, finding=title, alternatives=findings,
        unacceptable=sorted(set(STATES) - set(findings) - {state}),
        severity=severity, explanation=f"{explanation} ({target}). {notes}".strip(),
        reference=ref, confidence="insufficient" if unresolved else "high within stated scope",
        verification="unresolved" if unresolved else "manufacturer excerpt" if evidence == "manufacturer"
                     else "fixture" if ref == "fixture" else "reference-backed",
        recipe=recipe, cache=cache,
    ))


def group(family, kind, rule, state, ref, words, relation="direct", **kw):
    for name in words.split("/"):
        case(family, kind, rule, state, {"ingredients": name}, ref, relation=relation, **kw)


group("milk", "dairy", "milk", "P", "label", "whey isolate/sodium caseinate/casein/whey powder", "source")
group("milk", "dairy", "milk", "P", "canada", "butter/cheese/plain yogurt/buttermilk/milk solids/skim milk/whole milk powder")
group("milk", "dairy", "milk", "N", "fixture", "coconut milk/cocoa butter/apple butter/butter beans/peanut butter/almond milk/cream of tartar/oat yogurt/soy milk/butter lettuce/milkweed shoots")
group("egg", "protein", "egg", "P", "eggs", "ovalbumin/ovomucin/ovotransferrin", "source")
group("egg", "protein", "egg", "P", "canada", "egg yolk/egg whites/eggs/liquid egg/dried egg powder")
group("egg", "protein", "egg", "N", "fixture", "eggplant/eggless custard/egg-free noodles")
group("soy", "legume", "soy", "P", "soy", "tofu/edamame/bean curd/dofu/kori-dofu/soybean curds/kinako/okara/soya/soja/soyabeans/yuba", "source")
group("soy", "legume", "soy", "P", "ingredients", "hydrolyzed soy protein/soy lecithin/soybean oil/isolated soy protein",
      notes="Source named. No inference about residual protein.")
group("soy", "legume", "soy", "N", "fixture", "sunflower lecithin/soy-free chocolate/chickpeas")
group("sesame", "seed", "sesame", "P", "sesame", "tahini/benne seeds/benniseed/gingelly oil/Sesamum indicum/sim sim/tahina", "source")
group("sesame", "seed", "sesame", "P", "canada", "sesame paste/toasted sesame seeds/sesame oil")
group("sesame", "seed", "sesame", "M", "sesame", "hummus", "variable", cache="sesame")
group("peanut", "legume", "peanut", "P", "peanuts", "goober peas/goober nuts/arachis oil", "source")
group("peanut", "legume", "peanut", "U", "peanuts", "ground nuts", "unknown", unresolved=True)
group("peanut", "legume", "peanut", "P", "canada", "peanut flour/peanuts/peanut paste")
group("peanut", "legume", "peanut", "N", "fixture", "peas/walnuts/peanut-free spread")
group("tree", "nuts", "tree nuts", "P", "canada",
      "almonds/Brazil nuts/cashews/hazelnuts/macadamia nuts/pecans/pine nuts/pistachios/walnuts", "family")
group("tree", "nuts", "tree nuts", "N", "canada", "peanuts/nutmeg/water chestnuts")
group("crustacea", "seafood", "shellfish", "P", "canada", "shrimp/crab meat/dried shrimps", "family")
group("mollusc", "seafood", "shellfish", "P", "canada", "clams/oysters/clam juice", "family")
group("mollusc", "seafood", "shellfish", "N", "fixture", "oyster mushrooms/clamshell lettuce")
group("grain", "grain", "gluten", "P", "nih", "barley/barley malt/rye/triticale/whole wheat flour/rye flakes/barley flour", "source")
group("grain", "grain", "gluten", "N", "nih", "rice/corn/buckwheat/brown rice flour")
group("grain", "grain", "gluten", "X", "nih", "rolled oats/oatmeal", "processing", notes="Cross-contact risk only.")
group("grain", "grain", "gluten", "U", "gluten", "wheat starch", "processing", unresolved=True)
group("grain", "grain", "gluten", "M", "celiac", "malt extract/malt syrup/malt flavoring", "variable",
      notes="Ask about the grain source.", cache="barley")
group("grain", "grain", "wheat", "P", "celiac", "semolina/spelt/farro/einkorn/durum wheat", "source")
group("grain", "grain", "wheat", "N", "fixture", "buckwheat flour/corn flour/wheatgrass-free juice/rice flour")
group("grain", "grain", "wheat", "P", "gluten", "gluten-free wheat starch", notes="Wheat origin is a separate question.")
group("grain", "grain", "gluten", "N", "fixture", "maltodextrin/maltitol/maltose")
group("mustard", "seed", "mustard", "P", "canada", "ground mustard/mustard seed/mustard powder")
group("corn", "grain", "corn", "P", "fixture", "corn starch/corn oil/whole corn/high fructose corn syrup")
group("corn", "grain", "corn", "N", "fixture", "peppercorns/cornish hen/acorns")

# Single-identity additive names only. A code is evidence when supplied in an
# ingredient declaration, never a universal alias for a family or a brand.
for family, entries in {
    "acid": "330 citric acid,300 ascorbic acid,301 sodium ascorbate,302 calcium ascorbate,325 sodium lactate,326 potassium lactate,327 calcium lactate,338 phosphoric acid",
    "preservation": "200 sorbic acid,202 potassium sorbate,210 benzoic acid,211 sodium benzoate,212 potassium benzoate,213 calcium benzoate,320 butylated hydroxyanisole,321 butylated hydroxytoluene",
    "sulphur": "220 sulphur dioxide,221 sodium sulphite,222 sodium hydrogen sulphite,223 sodium metabisulphite,224 potassium metabisulphite,226 calcium sulphite,227 calcium hydrogen sulphite,228 potassium hydrogen sulphite",
    "nitrogen": "249 potassium nitrite,250 sodium nitrite,251 sodium nitrate,252 potassium nitrate",
    "sweetener": "950 acesulfame k,951 aspartame,955 sucralose,957 thaumatin,959 neohesperidine dc",
    "colour": "100 curcumin,102 tartrazine,104 quinoline yellow,110 sunset yellow fcf,127 erythrosine,129 allura red ac,131 patent blue v,133 brilliant blue fcf",
    "flavour": "620 glutamic acid,621 monosodium glutamate,622 monopotassium glutamate,623 calcium diglutamate,624 monoammonium glutamate,625 magnesium diglutamate",
}.items():
    for pair in entries.split(","):
        number, name = pair.split(" ", 1)
        group(family, "additive", name, "P", "codes", "E" + number, "alias")

for family, term, yes, no in [
    ("acid", "citric acid", "citric acid anhydrous/acidifier (E 330)", "sodium citrate/ascorbic acid/citric acid-free soda/lemon juice/E331/E3300/citrate buffer"),
    ("acid", "sodium citrate", "sodium citrate", "citric acid/potassium citrate"),
    ("acid", "ascorbic acid", "added ascorbic acid", "sodium ascorbate/calcium ascorbate"),
    ("nitrogen", "sodium nitrite", "sodium nitrite", "sodium nitrate/potassium nitrite"),
    ("nitrogen", "potassium nitrate", "potassium nitrate", "potassium nitrite/sodium nitrate"),
    ("sulphur", "sodium sulfite", "sodium sulfite", "sodium sulfate/sodium sulfide"),
    ("flavour", "monosodium glutamate", "monosodium glutamate", "yeast extract/autolyzed yeast/hydrolyzed vegetable protein/glutamic acid"),
    ("sweetener", "sucralose|aspartame", "aspartame powder/sucralose", "sucrose/fructose"),
    ("corn", "high fructose corn syrup", "high-fructose corn syrup", "corn syrup/glucose syrup"),
    ("preservation", "potassium sorbate|sodium benzoate", "potassium sorbate/sodium benzoate", "potassium chloride/sodium bicarbonate"),
    ("colour", "red 40|yellow 5", "FD&C red 40/yellow 5", "red peppers/yellow corn"),
    ("oils", "sunflower oil|canola oil", "refined sunflower oil/canola oil", "sunflower seeds/olive oil"),
    ("sugar", "cane sugar|brown sugar", "brown sugar/cane sugar", "cane vinegar/sugar snap peas"),
    ("animal", "pork|porcine", "porcine gelatin/pork fat", "beef gelatin/pork-free sausage"),
    ("wine", "wine|rum", "rice wine/dark rum", "cream of tartar/rum-free cake"),
    ("flavour", "artificial flavors", "artificial flavors", "natural flavors"),
]:
    group(family, "custom", term, "P", "fixture" if family != "acid" else "codes", yes)
    group(family, "custom", term, "N", "fixture", no)

# Missing origins and open-ended category labels are probes, not composition facts.
for family, rule, names in [
    ("origin", "corn", "modified food starch/maltodextrin/dextrose"),
    ("origin", "soy", "lecithin/hydrolyzed vegetable protein"),
    ("animal", "pork", "gelatin/glycerin/mono- and diglycerides"),
    ("animal", "animal-derived ingredients", "unspecified shortening"),
    ("origin", "peanut", "natural flavors/artificial flavors"),
    ("origin", "wheat", "modified starch"),
    ("intent", "seed oils", "vegetable oil"), ("intent", "added sugar", "fruit concentrate"),
    ("intent", "preservatives", "cultured extract"), ("intent", "artificial colors", "color added"),
    ("intent", "artificial sweeteners", "sweetener blend"),
    ("intent", "alcohol-based ingredients", "vanilla extract"),
    ("restaurant", "milk", "restaurant sauce/house dressing"),
    ("protein", "milk", "plant-based milk/dairy alternative/protein powder"),
    ("restaurant", "soy", "unidentified marinade"),
]:
    group(family, "formulation", rule, "U", "ingredients", names, "unknown",
          evidence="incomplete", unresolved=True, notes="Request a source, precise rule terms or a full label.")

case("intent", "custom", "minimally processed", "U", {"name": "Breakfast cereal"},
     category="prefer", evidence="incomplete", unresolved=True)
for family, rule, text in [
    ("egg", "egg", "May contain eggs"), ("milk", "milk", "May contain traces of milk"),
    ("soy", "soy", "May include soy"), ("grain", "gluten", "May contain wheat"),
    ("peanut", "peanut", "May contain peanuts, almonds"), ("sesame", "sesame", "Possible traces of sesame"),
    ("acid", "citric acid", "May contain citric acid"), ("tree", "tree nuts", "May contain nuts (almonds)"),
    ("milk", "milk", "Contains oats. May contain whey"), ("soy", "soy", "May contain milk and soy"),
    ("egg", "egg", "Manufactured on shared equipment with egg"),
    ("peanut", "peanut", "Processed in a facility that also handles peanuts"),
    ("milk", "milk", "Shared production line with milk"),
    ("grain", "wheat", "Made in a facility that processes wheat"),
]:
    state = "M" if "may " in text.lower() or text.startswith("Possible") else "X"
    case(family, "precaution", rule, state, {"allergen_statement": text}, "label",
         evidence="warning", relation="precaution", notes="Keep restrictions active without declaring presence.")

for family, rule, text, state in [
    ("milk", "milk", "No milk or eggs", "N"), ("egg", "egg", "Free from milk and egg", "N"),
    ("soy", "soy", "Contains no wheat, milk or soy", "N"),
    ("grain", "wheat", "Wheat and gluten free", "N"),
    ("acid", "citric acid", "No added citric acid", "N"),
    ("preservation", "sodium benzoate", "Free of dyes and sodium benzoate", "N"),
    ("milk", "milk", "Dairy-free. Contains casein.", "P"),
    ("grain", "wheat", "No wheat. Ingredients: wheat flour", "P"),
    ("sesame", "sesame", "No soy, contains sesame seeds", "P"),
    ("egg", "egg", "May contain milk. Contains egg", "P"),
    ("milk", "milk", "May contain egg, contains milk", "P"),
    ("soy", "soy", "Contains soybeans. May contain wheat.", "P"),
    ("acid", "citric acid", "No added sugar, water, citric acid", "P"),
    ("grain", "gluten", "Contains barley, made on shared equipment with rye", "P"),
]:
    case(family, "statement", rule, state, {"ingredients": text}, "label", evidence="declaration")

for family, rule, note, state in [
    ("milk", "milk", "Serve with cream if desired", "M"),
    ("grain", "wheat", "Use rice instead of wheat", "N"),
    ("egg", "egg", "Serve separately from eggs", "N"),
    ("milk", "milk", "Optional parmesan", "M"),
    ("soy", "soy", "Fried in soybean oil", "P"),
    ("peanut", "peanut", "Prepared with peanut paste", "P"),
    ("acid", "citric acid", "May include citric acid", "M"),
    ("wine", "wine", "Originally made with wine. Now prepared with water only.", "N"),
    ("sesame", "sesame", "Use a sesame-free pan", "N"),
]:
    case(family, "instruction", rule, state, {"ingredients": [{"ingredient": "Potatoes", "preparation": note}]},
         evidence="preparation", notes=note)
for family, rule, text, state in [
    ("milk", "milk", "Previously contained milk", "N"),
    ("egg", "egg", "Try it with eggs", "M"),
    ("soy", "soy", "Pairs well with soy sauce", "M"),
    ("wine", "wine", "No longer contains wine", "N"),
    ("peanut", "peanut", "Made with peanuts", "P"),
]:
    case(family, "marketing", rule, state, {"ingredients": "salt", "description": text}, evidence="description")

for sub, target, trace, ref in [
    ("Teriyaki Marinade & Sauce", "wheat", "Soy sauce > wheat", "teriyaki"),
    ("Teriyaki Marinade & Sauce", "wine", "Wine", "teriyaki"),
    ("Gluten Free & Less Sodium Teriyaki", "soy", "Soy sauce > soybeans", "teriyaki-gf"),
    ("Gluten Free & Less Sodium Teriyaki", "xanthan gum", "Xanthan gum", "teriyaki-gf"),
    ("Soy Sauce Non-GMO", "wheat", "Wheat", "soy-sauce"),
]:
    case("teriyaki", "blend", target, "P", dict(name=sub, brand="Kikkoman",
         ingredients=trace.replace(" > ", " (") + (")" if ">" in trace else "")), ref,
         evidence="manufacturer", relation="declaration", notes="Selected declaration excerpt only.")
group("teriyaki", "blend", "wheat", "M", "teriyaki", "teriyaki sauce/soy sauce", "variable", cache="wheat")
group("tamari", "blend", "soy", "U", "soy", "tamari", "variable", unresolved=True)
for family, rule, text, verified, state in [
    ("grain", "gluten", "wheat flour", "gluten free", "P"),
    ("grain", "gluten", "May contain barley", "gluten free", "M"),
    ("milk", "milk", "Milk chocolate", "milk free", "P"),
    ("peanut", "peanut", "Shared equipment with peanuts", "peanut free", "X"),
    ("soy", "soy", "Rice", "soy free", "V"),
    ("acid", "citric acid", "Water", "citric acid free", "V"),
]:
    case(family, "verification", rule, state, dict(ingredients=text, verified_attributes=[verified]),
         evidence="attribute", notes="Synthetic exact-product attribute. Preserve contrary evidence.")
for category, term, ingredient, state in [
    ("prefer", "organic", "organic quinoa", "F"), ("prefer", "organic", "non-organic cereal", "N"),
    ("require", "certified fair trade", "certified fair trade cocoa", "R"),
    ("require", "certified kosher", "kosher salt", "A"),
    ("require", "certified organic", "organic brown sugar", "A"),
    ("require", "certified halal", "not certified halal", "A"),
    ("review", "palm oil", "palm oil", "P"), ("review", "palm oil", "palm sugar", "N"),
]:
    case("certification", "attribute", term, state, dict(ingredients=ingredient), category=category,
         notes="Text criteria only. No authentication of certification.")


def tree(trace):
    root, *rest = trace.split(">")
    return dict(ingredient=root, **({"components": [tree(">".join(rest))]} if rest else {}))


# Authored composition, not typical recipes. Each child is explicitly supplied.
for family, rule, path in [
    ("teriyaki", "wheat", "Teriyaki sauce>Soy sauce>Wheat"),
    ("seafood", "fish", "Worcestershire sauce>Anchovies"),
    ("oyster", "shellfish", "Oyster sauce>Oyster extract>Oysters"),
    ("seafood", "fish", "Fish sauce>Fish"),
    ("soy", "soy", "Hoisin sauce>Fermented soybean paste>Soybeans"),
    ("corn", "corn syrup", "Barbecue sauce>Ketchup>High fructose corn syrup"),
    ("milk", "milk", "Ranch dressing>Buttermilk"),
    ("seafood", "fish", "Caesar dressing>Worcestershire sauce>Anchovies"),
    ("mayo", "egg", "Mayonnaise>Egg yolk"),
    ("tree", "tree nuts", "Pesto>Pine nuts"),
    ("flavour", "monosodium glutamate", "Bouillon cubes>Flavor enhancer>Monosodium glutamate"),
    ("soup", "soy", "Chicken stock>Bouillon>Soy protein"),
    ("soup", "wheat", "Beef broth>Seasoning>Wheat flour"),
    ("soup", "yeast extract", "Vegetable broth>Stock powder>Yeast extract"),
    ("acid", "citric acid", "Seasoning blend>Lemon seasoning>Citric acid"),
    ("corn", "corn", "Taco seasoning>Carrier>Corn starch"),
    ("curry", "shellfish", "Curry paste>Shrimp paste>Shrimp"),
    ("wine", "wine", "Marinade>Cooking wine"),
    ("grain", "gluten", "Bread crumbs>Loaf>Wheat flour"),
    ("grain", "wheat", "Flour tortillas>Wheat flour"),
    ("preservation", "potassium sorbate", "Corn tortillas>Preservative>Potassium sorbate"),
    ("nitrogen", "sodium nitrite", "Sliced processed ham>Curing salt>Sodium nitrite"),
    ("animal", "pork", "Breakfast sausage>Casing>Pork"),
    ("seafood", "egg", "Imitation crab>Surimi>Egg whites"),
    ("dessert", "soy", "Chocolate>Emulsifier>Soy lecithin"),
    ("dessert", "milk", "Ice cream>Custard>Milk"),
    ("protein", "milk", "Protein powder>Whey isolate"),
    ("protein", "tree nuts", "Plant-based milk>Cashews"),
    ("protein", "soy", "Dairy alternative>Tofu"),
    ("corn", "corn", "Baking powder>Corn starch"),
    ("grain", "gluten", "Commercial baking mix>Flour blend>Spelt"),
    ("restaurant", "sesame", "Restaurant sauce>Dressing>Tahini"),
    ("teriyaki", "wheat", "Glaze>Teriyaki sauce>Soy sauce>Wheat flour"),
    ("grain", "gluten", "Crust>Seasoned crumbs>May contain barley"),
    ("egg", "egg", "Dip>Spread>May contain egg"),
    ("milk", "milk", "Confection>Chips>Shared equipment with milk"),
]:
    state = "M" if "May contain" in path else "X" if "Shared" in path else "P"
    case(family, "blend", rule, state, {"ingredients": [tree(path)]},
         evidence="declared tree", relation="nested", notes=path)

for selected, target, state in [("a", "egg", "N"), ("b", "egg", "P"), ("c", "soy", "P")]:
    choices = dict(ingredient="Filling", selected_option_id=selected,
                   options=[dict(id=k, label=v, items=[tree(v)]) for k, v in
                            zip("abc", ["Chickpeas", "Eggs", "Tofu"])])
    case("choice", "mixed", target, state, {"name": "Stuffed peppers", "ingredients": [tree("Peppers"), choices, tree("Salt")]},
         evidence="choice", relation="nested", recipe=dict(cuisine="Mediterranean", components=["N", state, "N"]))

# The state prefix describes the independent expectation per item in order.
for family, cuisine, dish, target, expected, parts in [
    ("milk", "American", "Homemade mashed potatoes", "milk", "P", "N Potatoes/P Butter/N Salt/N Chives"),
    ("corn", "Mexican", "Commercial taco plate", "corn", "P", "N Beans/P Tortillas>Corn/N Tomato/N Lime"),
    ("milk", "Peruvian", "Papas with yellow pepper cream", "milk", "P", "N Potatoes/N Yellow peppers/P Topping>Cheese/N Lettuce"),
    ("tree", "Italian", "Vegetarian basil pasta", "tree nuts", "P", "N Spaghetti/P Pesto>Pine nuts/N Basil"),
    ("soy", "Chinese", "Tofu rice bowl", "soy", "P", "N Rice/P Bean curd/N Carrots/N Ginger"),
    ("teriyaki", "Japanese", "Restaurant teriyaki chicken", "wheat", "M", "N Chicken/M Teriyaki sauce/N Green onions"),
    ("curry", "Thai", "Red curry", "shellfish", "P", "N Coconut milk/P Curry paste>Shrimp/N Basil"),
    ("grain", "Indian", "Semolina breakfast", "gluten", "P", "P Semolina/N Carrots/N Peas/N Water"),
    ("sesame", "Mediterranean", "Vegan chickpea spread", "sesame", "P", "N Chickpeas/P Tahini/N Lemon"),
    ("soup", "American", "Vegetable soup", "soy", "P", "N Carrots/P Broth>Seasoning>Soybeans/N Celery"),
    ("wine", "Italian", "Tomato marinade", "wine", "P", "N Tomatoes/P Red wine/N Garlic"),
    ("dessert", "American", "Chocolate dessert", "milk", "P", "P Ganache>Milk/N Cocoa/N Sugar"),
    ("dessert", "French", "Baked meringues", "egg", "P", "P Egg whites/N Sugar/N Vanilla"),
    ("grain", "Mexican", "Gluten-free rice bowl", "gluten", "N", "N Rice/N Corn/N Beans/N Lime"),
    ("restaurant", "Peruvian", "Restaurant green sauce", "egg", "U", "N Cilantro/U Unknown dressing/N Lime"),
    ("seafood", "Japanese", "Seafood roll", "fish", "P", "N Rice/P Filling>Salmon/N Cucumber"),
    ("soup", "Chinese", "Broth with unspecified seasoning", "wheat", "U", "N Water/U Unspecified seasoning/N Scallions"),
    ("animal", "American", "Vegan fruit salad", "pork", "N", "N Apple/N Grapes/N Mint"),
    ("acid", "American", "Bottled citrus drink", "citric acid", "P", "N Water/P Flavor pack>Citric acid/N Sugar"),
    ("peanut", "Thai", "Peanut noodle salad", "peanut", "P", "N Rice noodles/P Dressing>Peanuts/N Carrot"),
    ("egg", "American", "Breakfast hash", "egg", "M", "N Potatoes/M Optional eggs/N Onion"),
]:
    items = parts.split("/")
    case(family, "mixed", target, expected, dict(name=dish, ingredients=[tree(i[2:]) for i in items]),
         evidence="recipe", relation="nested" if ">" in parts else "direct", unresolved=expected == "U",
         recipe=dict(cuisine=cuisine, components=[i[0] for i in items]), notes=parts)

if __name__ == "__main__":
    for record in CASES:
        print(json.dumps(record, ensure_ascii=True))
