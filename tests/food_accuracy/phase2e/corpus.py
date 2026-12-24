"""Second benchmark, editorial only. No evaluator imports or generated expected labels."""
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES = []
DISHES = []
REFERENCES = {}
STANDARD = set("egg milk peanut wheat soy sesame fish shellfish gluten mustard".split()) | {"tree nuts"}
LEGEND = dict(P="confirmed term within scope", M="possible, check preparation or source",
              X="cross-contact only", N="no affirmative term in this wording",
              U="insufficient evidence", V="scoped verification", F="preference matched",
              R="required term matched", A="required evidence missing")


def record(group, code, wording, *, ref="fixture", product=None, dish="", kind="declaration"):
    expected, term = code[0], code[1:]
    prefix = term[:1]
    category = {"?": "review", "+": "prefer", "!": "require"}.get(prefix, "avoid")
    if category != "avoid":
        term = term[1:]
    assert expected in LEGEND and term
    sequence = 1 + sum(c["family"] == group for c in CASES)
    row = dict(id=f"{group}-{sequence:03}", family=group, split="held" if group.startswith("H") else "dev",
               expected=expected, terms=term.split("|"), category=category, original=wording,
               kind=kind, reference=ref, recipe=dish, rule_type="standard" if term in STANDARD else "custom",
               product=product or {"ingredients": wording},
               evidence="unresolved" if expected == "U" else "published" if ref in REFERENCES else "authored",
               adjudication="human review pending", rationale=LEGEND[expected] + " for " + term)
    CASES.append(row)
    return row


def pack(group, brand, region, name, url, excerpt, tests):
    # Selected, normalized declarations only. No negative conclusions about a product.
    key = brand + "/" + name
    REFERENCES[key] = dict(region=region, url=url, evidence=excerpt, checked="2026-12-24")
    for code in tests.split(";"):
        record(group, code, excerpt, ref=key, kind="formulation",
               product=dict(brand=brand, name=name, ingredients=excerpt))


def probe(group, kind, rows, ref="fixture"):
    for line in rows.strip().splitlines():
        code, text = line.strip().split(":", 1)
        product = None
        if kind == "preparation":
            base, detail = text.split("~")
            product = {"ingredients": [dict(ingredient=base, preparation=detail)]}
        elif kind == "advertising":
            base, detail = text.split("~")
            product = dict(ingredients=base, description=detail)
        elif kind == "verification":
            label, attribute = text.split("~")
            product = dict(ingredients=label, verified_attributes=[attribute])
        elif kind == "warning":
            product = dict(allergen_statement=text)
        elif kind == "version":
            # Compare only the exact package. Text elsewhere is not a transfer of verification.
            name, sku, version, label = text.split("~")
            product = dict(name=name, sku=sku, formulation_version=version, ingredients=label)
        record(group, code, text, product=product, kind=kind, ref=ref)


def item(text):
    name, *children = text.split(">", 1)
    if "/" in name:
        a, b = name.split("/")
        return dict(ingredient="Choose one", selected_option_id="use",
                    options=[dict(id=key, label=value, items=[item(value)])
                             for key, value in (("skip", a), ("use", b))])
    result = dict(ingredient=name.lstrip("~*"))
    if name.startswith("~"):
        result["inferred"] = True
    if name.startswith("*"):
        result["optional"] = True
    if children:
        result["components"] = [item(children[0])]
    return result


def recipes(group, rows):
    # Each named dish has a separately specified whole-dish question and
    # a different editorial check at each occurrence. Unmarked pairs are not TNs.
    for line in rows.strip().splitlines():
        region, title, primary, *parts = line.strip().split(";")
        ident = f"dish-{len(DISHES)+1:02}"
        members = []
        for part in parts:
            code, ingredient = part.split(":", 1)
            kind = ("choice" if "/" in ingredient else "inferred" if ingredient.startswith("~")
                    else "optional" if ingredient.startswith("*") else "nested" if ">" in ingredient
                    else "component")
            entry = record(group, code, ingredient, dish=ident, kind=kind,
                           product={"ingredients": [item(ingredient)]})
            members.append(entry["id"])
        DISHES.append(dict(id=ident, name=title, cuisine=region, expected=primary[0], term=primary[1:],
                           members=members, family=group, split=entry["split"]))


# Official pages. The excerpt is a compact description of relevant fields,
# not a complete recipe. Keep all formulations from a brand together.
for slug, name, excerpt, checks in [
    ("chick-fil-a-sauce", "Chick-fil-A Sauce", "Yellow mustard (mustard seed), soybean oil, egg yolk, modified corn starch, garlic powder, calcium disodium EDTA",
     "Pmustard;Psoy;Pegg;Pcorn;Pgarlic powder;Pcalcium disodium edta"),
    ("polynesian-sauce", "Polynesian Sauce", "Vegetable oil (soybean and/or canola), tomato paste, corn syrup, mustard flour, beetroot juice powder, arabic gum",
     "Msoy;Mcanola;Pcorn syrup;Pmustard;Pbeetroot juice powder;Parabic gum"),
    ("garden-herb-ranch-sauce", "Garden Herb Ranch", "Cultured buttermilk, sour cream (gelatin, citric acid, phosphoric acid), egg yolk, sodium benzoate, potassium sorbate",
     "Pmilk;Pgelatin;Pcitric acid;Pphosphoric acid;Pegg;Psodium benzoate;Ppotassium sorbate"),
    ("honey-mustard-sauce", "Honey Mustard", "Mustard seed, corn syrup, modified potato starch, soybean oil, celery seed, guar gum, sodium benzoate",
     "Pmustard;Pcorn syrup;Ppotato starch;Psoy;Pcelery;Pguar gum;Psodium benzoate"),
    ("barbeque-sauce", "Barbeque", "Corn syrup solids, pineapple juice concentrate, potassium sorbate, celery seed, sodium benzoate, brown sugar",
     "Pcorn syrup solids;Ppineapple;Ppotassium sorbate;Pcelery;Psodium benzoate;Pbrown sugar"),
    ("zesty-buffalo-sauce", "Zesty Buffalo", "Vegetable oil (soybean and/or canola), egg yolk, whey protein concentrate, modified corn starch, potassium sorbate, sodium benzoate",
     "Msoy;Mcanola;Pegg;Pmilk;Pcorn;Ppotassium sorbate;Psodium benzoate"),
    ("honey-roasted-bbq-sauce", "Honey Roasted BBQ", "Mustard (mustard seed), egg yolks, soybean oil, annatto color, propylene glycol alginate, sodium benzoate",
     "Pmustard;Pegg;Psoy;Pannatto color;Ppropylene glycol alginate;Psodium benzoate"),
]:
    pack("D-cfa", "Chick-fil-A", "US", name, "https://www.chick-fil-a.com/menu/" + slug, excerpt, checks)

for slug, excerpt, checks in [
    ("chipotle-sauce", "Chipotle pepper, distilled vinegar, onion powder, garlic powder, sugar",
     "Pchipotle pepper;Pdistilled vinegar;Ponion;Pgarlic;Psugar"),
    ("green-jalapeno-sauce", "Jalapeño pepper, cornstarch, xanthan gum, ascorbic acid",
     "Pjalapeño pepper;Pcorn;Pxanthan gum;Pascorbic acid"),
    ("sriracha-sauce", "Red jalapeño pepper, garlic, sugar, pepper sauce (distilled vinegar, salt), xanthan gum",
     "Pjalapeño pepper;Pgarlic;Psugar;Pdistilled vinegar;Pxanthan gum"),
]:
    pack("D-pepper", "Tabasco", "US", slug, "https://www.tabasco.com/hot-sauces/" + slug + "/", excerpt, checks)

for slug, excerpt, checks in [
    ("phish-food", "Skim milk, corn syrup, coconut oil, egg whites, pectin, soy lecithin, carrageenan",
     "Pmilk;Pcorn syrup;Pcoconut;Pegg;Ppectin;Psoy;Pcarrageenan"),
    ("cherry-garcia", "Milk fat, cherries, egg yolks, soy lecithin, citric acid, guar gum, vanilla extract",
     "Pmilk;Pcherries;Pegg;Psoy;Pcitric acid;Pguar gum;Pvanilla extract"),
    ("half-baked", "Wheat flour, skim milk, egg whites, soybean oil, chocolate liquor, malted barley flour, tapioca flour",
     "Pwheat;Pmilk;Pegg;Psoy;Pchocolate liquor;Pgluten;Ptapioca flour"),
    ("strawberry-cheesecake", "Contains egg, milk, soy and wheat", "Pegg;Pmilk;Psoy;Pwheat"),
    ("vanilla", "Skim milk, egg yolks, guar gum, carrageenan, vanilla extract",
     "Pmilk;Pegg;Pguar gum;Pcarrageenan;Pvanilla extract"),
]:
    pack("H-frozen", "Ben & Jerry's", "US", slug, "https://www.benjerry.com/flavors/" + slug + "-ice-cream",
         excerpt, checks)

for slug, excerpt, checks in [
    ("teriyaki-marinade", "Soy sauce (soybeans, wheat), wine (sulphur dioxide), spirit vinegar, garlic powder",
     "Psoy;Pwheat;Pwine;Psulphur dioxide;Pspirit vinegar;Pgarlic"),
    ("sushi-sauce", "Soy sauce (soybeans, wheat), caramelised sugar syrup, ethyl alcohol, molasses, yeast extract, xanthan gum",
     "Psoy;Pwheat;Pethyl alcohol;Pmolasses;Pyeast extract;Pxanthan gum"),
    ("naturally-brewed-soy-sauce", "Soybeans, wheat, water and salt", "Psoy;Pwheat;Pgluten"),
    ("gluten-free-teriyaki-marinade", "Gluten free soy sauce (soybeans, spirit vinegar), wine (sulphur dioxide), onion powder",
     "Psoy;Pspirit vinegar;Pwine;Psulphur dioxide;Ponion"),
]:
    pack("D-uk", "Kikkoman UK", "UK", slug, "https://www.kikkoman.co.uk/products/detail/kikkoman-" + slug,
         excerpt, checks)

for slug, excerpt, checks in [
    ("classic-blue-box/spaghetti", "Semolina pasta", "Pwheat;Pgluten"),
    ("gluten-free/gluten-free-spaghetti", "Pasta made from rice and corn", "Price;Pcorn"),
    ("proteinplus/proteinplus-spaghetti", "Wheat, protein from lentils, chickpeas and peas",
     "Pwheat;Pgluten;Plentil;Pchickpea;Ppea"),
    ("whole-grain/whole-grain-spaghetti", "Whole grain durum wheat flour", "Pwheat;Pgluten;Pdurum"),
]:
    pack("H-pasta", "Barilla", "US", slug.split("/")[-1], "https://www.barilla.com/en-us/products/pasta/" + slug,
         excerpt, checks)

probe("D-precautions", "warning", """
Mmilk:May contain: milk solids
Msoy:Traces of soybean may be present
Mpeanut:May also contain roasted peanuts
Megg:May contain traces of dried egg
Msesame:May contain milk, soy and sesame
Mmustard:May contain traces of mustard flour
Mgluten:May contain traces of rye
Mtree nuts:May contain cashew pieces
Mfish:May include ground anchovies
Mshellfish:May contain shrimp or crab
Mpotassium sorbate:May include potassium sorbate
Megg:Contains wheat. May contain traces of egg.
Pmilk:May contain sesame. Also contains whey.
Pwheat:Contains wheat and milk. Traces of almond possible.
Psoy:Contains: soy. May contain traces of soy.
Xegg:Produced in a facility that processes egg
Xmilk:Manufactured on equipment shared with milk
Xsoy:Made on the same equipment as soybeans
Xgluten:Made on equipment that also handles barley
Xtree nuts:Packed in a facility which also uses pecans
Xsesame:Manufactured on a shared line with sesame
Xpeanut:Packed on shared equipment that processes peanuts
Xfish:Shared production line with salmon
Xmustard:Made in a facility with mustard seed
Xshellfish:Cross-contact with crab possible
""", "label")

probe("D-current", "advertising", """
Nmilk:Dates~Once contained butter
Negg:Black salt~Formerly made with egg
Nsoy:Rice crackers~Originally included soy
Ngluten:Potato crisps~No longer contains wheat
Npeanut:Chickpea spread~Previously contained peanut oil
Pmilk:Red beans~Formerly made with soy, now includes whey
Pegg:Sugar~Originally made with flax, currently contains egg whites
Psoy:Water~Previously contained wheat. Contains soy
Mmilk:Tea leaves~Pairs well with warm milk
Megg:Bagel~Serving suggestion: sliced egg
Mpeanut:Banana~Try with peanut spread
Msoy:Nori~Serve with soy sauce
Nsesame:Rice balls~Serve separately from sesame paste
Ncitric acid:Cranberries~No added citric acid
Nmonosodium glutamate:Broth powder~Contains no monosodium glutamate
""", "fixture")

probe("H-negative", "declaration", """
Nmilk:Without butter or milk
Negg:No egg, dairy or peanuts
Nsoy:Free of soy and mustard
Nsesame:No milk, wheat, soy or sesame
Ngluten:Free from barley and rye
Ncitric acid:Contains no added citric acid
Ngarlic:Onion and garlic free
Npeanut:Peanut-free chocolate chips
Nmilk:Plant based butter
Nmilk:Cocoa butter drops
Nmilk:Whipped almond butter
Nmilk:Milk-free caramel
Nmilk:Butter lettuce hearts
Nmilk:Coconut cream concentrate
Negg:Baby eggplant
Ntree nuts:Ground nutmeg
Ncorn:Peppercorn crust
Nfish:Starfish-shaped pasta
Nwheat:Buckwheat groats
Ngluten:Maltose crystals
Nsesame:Sesame-free buns
Nshellfish:King oyster mushroom caps
Nbean:Roasted coffee beans
Npeanut:Pea protein crisps
Nsoy:Soy-free protein drink
Nmustard:Does not contain mustard
Ngarlic:No added garlic powder
Nmilk:Non-dairy whipped topping
Nalmond:Almond-free flour
Pmilk:Milk free claim. Contains caseinate.
Pegg:Egg-free claim. Ingredients: egg powder.
Psoy:No added soy sauce. Edamame.
Ppeanut:Peanut-free claim. Contains crushed peanuts
Pgluten:Wheat-free. Ingredients: barley flour
""")

probe("D-origins", "declaration", """
Ucorn:Unspecified starch
Uwheat:Modified food starch (origin unspecified)
Upork:Gelatine
Ufish:Gelatin powder
Uegg:Lecithin granules
Usoy:Vegetable lecithin
Ucorn:Glucose powder (unknown source)
Upork:Glycerol
Uanimal derived ingredients:Mono and diglycerides
Ushellfish:Natural flavour
Usoy:Artificial flavouring
Upeanut:Natural flavor
Umilk:Protein isolate
Utree nuts:Plant based beverage
Usoy:Plant protein concentrate
Uegg:Unspecified binder
Ugluten:Unspecified flour
Ucorn:Carrier source unknown
Ualcohol:Extract (solvent unspecified)
Uanimal derived ingredients:Processing aid unspecified
Upreservatives:Modified concentrate
Uemulsifiers:Fermented preparation
Psoy:Lecithin (soybean)
Pegg:Lecithin from egg yolk
Pcorn:Modified starch (corn)
Pwheat:Modified wheat starch
Ppork:Pork skin gelatin
Pfish:Gelatin from cod
Pmilk:Whey protein concentrate
Psoy:Hydrolysed soya protein
Ncorn:Potato-derived starch
Nsoy:Rapeseed lecithin
Npork:Tilapia gelatin
Nmilk:Brown rice protein isolate
""", "ingredients")

probe("H-chemistry", "declaration", """
Ncitric acid:Trisodium citrate dihydrate
Nascorbic acid:Ascorbyl palmitate
Ncalcium ascorbate:Sodium ascorbate powder
Npotassium nitrate:Potassium nitrite brine
Nsodium nitrite:Sodium nitrate cure
Nsodium sulfite:Sodium sulfate crystals
Nsulphur dioxide:Sulphur-free dried fruit
Nmonosodium glutamate:Monopotassium glutamate (E622)
Nmsg:Yeast extract powder
Nsucralose:Sucrose syrup
Ngluten:Maltodextrin solids
Npeanut:Pea flour
Ncitric acid:Acid regulator E 331
Nsoy:E322 (sunflower lecithin)
Ncorn syrup:Refined corn oil
Nvanilla extract:Vanilla beans
Ncitric acid:Dried lemon peel
Ncorn:High maltose rice syrup
Pcitric acid:Acidity regulator E-330
Psodium benzoate:Preservative (E 211)
Psodium nitrite:Curing agent E 250
Ppotassium nitrate:Preservative E-252
Ppotassium sorbate:Preservatives: E202 and E211
Pmonosodium glutamate:Flavour enhancer (E 621)
Pascorbic acid:Antioxidant E-300
Psucralose:Tabletop sweetener E 955
Pglutamic acid:Flavour enhancer E620
Pbutylated hydroxytoluene:Antioxidant (E321)
Psodium metabisulfite:Preservative E223
Psulfur dioxide:E220 (preservative)
Pcitric acid|malic acid:Acidulant: malic acid
Pacesulfame k|sucralose:Sweetened with E950
P?aspartame:Sweetener (E951)
P?potassium benzoate:Preserved with E212
""", "codes")

probe("D-bundle", "preparation", """
Mmilk:Polenta~Optional butter finish
Mgluten:Vegetable patties~Coat with breadcrumbs if desired
Megg:Soup greens~Serve with poached eggs
Msoy:Cabbage~Alternatively, add tofu
Mshellfish:Noodles~Optional topping of dried shrimp
Mpeanut:Skewers~Serve with crushed peanuts if desired
Nmilk:Potato puree~Use olive oil in place of butter
Negg:Chia pudding~Use chia instead of egg
Nsoy:Crisp rice~Serve separately from soy sauce
Nwheat:Rice crepes~Use rice instead of wheat flour
Pmilk:Sweet corn~Made with butter
Pegg:Fish fillet~Coated in egg
Psoy:Plantain slices~Fried in soybean oil
Pcanola oil:Potato wedges~Fried in canola oil
Pgluten:Beef strips~Prepared with barley malt
Xmilk:Crackers~Packed on shared equipment with whey
Xsesame:Toasted seeds~Shared line with sesame
Pegg:Custard filling~Contains egg, optional cream
Mmilk:Custard filling~Contains egg, optional cream
""")

probe("H-verification", "verification", """
Vmilk:Roasted carrots~milk free
Vsoy:Chickpea crisps~soy free
Vcitric acid:Plain sparkling water~citric acid free
Vgluten:Rice vermicelli~gluten free
Pmilk:Whey powder and sugar~milk free
Psoy:Tofu filling~soy free
Pgluten:Rye flour and salt~gluten free
Pcitric acid:Acidifier (E330)~citric acid free
Megg:May contain egg yolk~egg free
Mpeanut:May contain groundnuts~peanut free
Xsoy:Shared equipment with tofu~soy free
Xgluten:Shared line with wheat flour~gluten free
Nmilk:Oat beverage~soy free
Nsoy:Rice oil~milk free
""")

probe("H-reformulation", "version", """
Pmilk:Coast crisps~CC1~1~Salt, whey
Nmilk:Coast crisps~CC1~2~Salt, chickpea powder
Psoy:Valley bar~VB1~a~Soy protein isolate
Nsoy:Valley bar~VB1~b~Pumpkin seed protein
Ncitric acid:Grove soda~GS1~201~Water and sodium citrate
Pcitric acid:Grove soda~GS1~202~Water, citric acid
Psesame:Ridge roll~RR1~old~Sesame seeds and poppy seeds
Msesame:Ridge roll~RR1~new~May contain sesame
Pgluten:Mesa tortilla~MT2~a~Wheat and corn flours
Ngluten:Mesa tortilla~MT3~a~White maize
Uegg:Orchard loaf~OL1~v3~See package
""")

probe("D-attributes", "declaration", """
F+organic:Certified organic black beans
N+organic:Non-organic spinach
F+local|organic:Local apples
N+minimally processed:Processed cereal
F+fair trade:Fair trade coffee beans
F+unsweetened:Unsweetened oat drink
R!certified organic:Certified organic green tea
A!certified organic:Organic tea leaves
A!certified kosher:Kosher-style pickle
R!certified halal:Certified halal chicken breast
A!certified halal:Chicken breast, not certified halal
A!fair trade:Chocolate pieces
P?milk:Caramel chips containing whey
P?soy:Edamame filling
P?gluten:Roasted barley grains
M?egg:May contain egg protein
X?sesame:Shared production line with sesame seeds
N?peanut:Peanut-free caramel
P?garlic|onion:Onion granules
N?monosodium glutamate:Tomato paste and yeast
""")

probe("D-shortforms", "declaration", """
Phigh fructose corn syrup:Sweetener (HFCS)
Pcorn:Added HFCS
Phfcs:High fructose corn syrup 55
Nhigh fructose corn syrup:Brown rice syrup solids
Pmonosodium glutamate:Seasoning (MSG)
Pmsg:Flavouring with monosodium glutamate
Nmsg:Autolyzed yeast extract
Nmonosodium glutamate:Hydrolyzed corn protein
""", "abbreviations")

recipes("D-americas", """
American;Diner griddle cakes;Pegg;Pegg:Batter>Egg whites;Pgluten:Dry base>Wheat flour;Mmilk:*Whipped butter;Ncorn syrup:Pure maple syrup;Pcanola oil:Griddle fat>Canola oil
American;Vegan pit beans;Npeanut;Npeanut:Peanut-free seasoning;Pmustard:Dry mustard powder;Pmolasses:Dark molasses;Ngluten:Smoked cornmeal;Nmilk:Vegan butter
American;Packaged turkey club;Psoy;Psoy:Smoked turkey>Brine>Soy protein;Pwheat:Sandwich bread>Whole wheat;Megg:*Mayonnaise;Pmilk:Cheddar slices;Ncorn:Black peppercorns
American;Buffalo cauliflower;Mmilk;Mmilk:*Blue cheese;Pegg:Coating>Egg wash;Pgluten:Crumb layer>Durum;Pvinegar:Cayenne glaze>Vinegar;Ncitric acid:Fresh lemon wedges
American;Restaurant chowder;Pshellfish;Pshellfish:Seafood base>Clams;Pmilk:Soup base>Heavy cream;Ppork:Smoked pork belly;Mgluten:~Wheat thickener;Nwheat:Potato flour
American;Takeaway chicken strips;Xpeanut;Xpeanut:Crust>Shared line with peanuts;Pgluten:Batter>Spelt;Pegg:Dip>Egg yolks;Psoy:Oil blend>Soybean oil;Ncorn:White peppercorn
Mexican;Street corn cups;Pmilk;Pmilk:Crumbled cheese;Pegg:Crema base>Egg yolk;Pcorn:Roasted corn kernels;Ncitric acid:Fresh lime juice;Msoy:*Soybean oil
Mexican;Mole for enchiladas;Psesame;Psesame:Ground sesame paste;Ppeanut:Toasted peanuts;Ptree nuts:Blanched almonds;Nmilk:Cacao butter;Pgluten:Thickener>Wheat bread
Mexican;Black bean tostadas;Ngluten;Ngluten:Gluten-free maize rounds;Pbean:Refried beans;Psoy:Refried beans seasoning>Soya;Mmilk:*Shredded cheese;Npepper:Bell pepper-free garnish
Mexican;Takeaway chorizo tacos;Ppork;Ppork:Sausage>Pork shoulder;Psodium nitrite:Cure>Sodium nitrite;Pcorn:Soft corn tortillas;Nmilk:Avocado butter lettuce;Msesame:~Sesame dressing
Mexican;Green salsa marinade;Msoy;Msoy:~Soybean oil;Pgarlic:Garlic cloves;Pvinegar:Pickling liquid>Vinegar;Ncitric acid:Tomatillos and lime;Pcilantro:Fresh cilantro
Peruvian;Chicken with walnut sauce;Ptree nuts;Ptree nuts:Sauce base>Walnuts;Pmilk:Evaporated milk;Pgluten:Soaked bread>Wheat flour;Megg:*Hard boiled egg;Ncorn:Cracked peppercorn
Peruvian;Stir-fried sirloin;Mwheat;Mwheat:Cooking sauce>Soy sauce;Psoy:Dark soy sauce;Pvinegar:Red wine vinegar;Pgarlic:Garlic paste;Nmilk:Potato fries
Peruvian;Market ceviche;Pfish;Pfish:Sea bass fillet;Mshellfish:*Shrimp;Pcorn:Toasted corn;Ncitric acid:Key lime juice;Pchili:Yellow chili paste
Peruvian;Green rice with duck;Pgluten;Pgluten:Cooking liquid>Barley malt;Psoy:Stock cubes>Hydrolyzed soy protein;Ppea:Garden peas;Nwheat:Rice grains;Nonion:Onion-free herb puree
Peruvian;Vegan quinoa stew;Nmilk;Nmilk:Unsweetened coconut milk;Pbean:White beans;Pgarlic:Minced garlic;Ncorn:Red quinoa;Negg:Roasted eggplant
""".replace("PegG;", "Pegg;"))

recipes("D-east", """
Chinese;Vegetarian mapo tofu;Psoy;Psoy:Silken tofu;Nshellfish:Minced oyster mushrooms;Psesame:Sesame seed oil;Npeanut:Green peas;Mgluten:~Wheat paste
Chinese;Dim sum dumplings;Pshellfish;Pshellfish:Filling>Chopped shrimp;Ppork:Filling>Ground pork;Pwheat:Wrapper>Wheat starch;Msoy:*Soy dip;Ncorn:Tapioca starch
Chinese;Cold sesame noodles;Psesame;Psesame:Noodle dressing>Sesame paste;Ppeanut:Peanut oil;Pgluten:Hand cut wheat noodles;Psoy:Seasoned soybeans;Negg:Egg-free garnish
Chinese;Commercial vegetable fried rice;Megg;Megg:Vegetable mix>May contain eggs;Psoy:Marinade>Soy sauce;Nmilk:Vegetable oil;Ppea:Snow peas;Ncorn:Brown rice
Chinese;Lemon chicken;Pcitric acid;Pcitric acid:Lemon glaze>Acidity regulator>Citric acid;Pcorn:Coating>Corn starch;Pegg:Egg white batter;Psoy:Light soya sauce;Nmilk:Clarified coconut oil
Japanese;Crispy tempura;Pwheat;Pwheat:Tempura batter>Wheat flour;Pegg:Batter liquid>Egg;Pshellfish:Tiger prawns;Psesame:Toasted sesame oil;Nfish:Oyster mushrooms
Japanese;Vegan noodle broth;Nfish;Nfish:Fish-free kelp extract;Psoy:Bean curd strips;Msesame:*Sesame topping;Pgluten:Ramen>Wheat noodles;Negg:Eggless dumplings
Japanese;Rice parcel;Pfish;Pfish:Salted salmon;Psoy:Soybeans in pods;Mgluten:Dipping sauce>May contain barley;Psesame:Black sesame seeds;Nshellfish:Seaweed sheets
Japanese;Restaurant curry rice;Umilk;Umilk:Unknown cooking fat;Pgluten:Roux>Wheat flour;Psoy:Seasoning>Soybeans;Papple:Grated apple;Npeanut:Green pea garnish
Thai;Green curry soup;Mshellfish;Mshellfish:~Paste>Shrimp;Nmilk:Coconut milk beverage;Pfish:Seasoning>Anchovies;Negg:Thai eggplant;Pgarlic:Curry base>Garlic
Thai;Peanut satay;Ppeanut;Ppeanut:Satay dressing>Groundnuts;Psoy:Skewer marinade>Tofu;Nmilk:Coconut cream;Msesame:*Sesame oil;Nwheat:Rice sticks
Thai;Commercial basil chicken;Psoy;Psoy:Stir fry concentrate>Soy protein;Pfish:Seasoning blend>Anchovy paste;Mshellfish:~Oyster extract;Npeanut:Thai pea eggplant;Pgarlic:Crushed garlic
Thai;Shrimp toast;Pshellfish;Pshellfish:Prawn paste;Pegg:Binder>Egg whites;Pgluten:Toast>White wheat flour;Psesame:Sesame crust;Nmilk:Vegetable shortening
Japanese;Pickled radish;Ncitric acid;Ncitric acid:Acidity regulator>Sodium citrate;Pvinegar:Rice vinegar;Psugar:Raw sugar;Nsoy:Soy-free seasoning;Msesame:*Sesame seeds
""")

recipes("H-europe", """
Italian;Lasagne verde;Pmilk;Pmilk:White sauce>Parmesan;Pgluten:Pasta sheets>Semolina;Pegg:Spinach dough>Eggs;Ppork:Ragù>Pork mince;Ncitric acid:Crushed tomatoes
Italian;Seaside risotto;Pshellfish;Pshellfish:Shellfish stock>Mussels;Pfish:Broth>Cod;Mmilk:*Grated parmesan;Nwheat:Arborio rice;Pwine:Dry white wine
Italian;Bread salad;Pgluten;Pgluten:Toasted spelt bread;Nmilk:Tomato juice;Mfish:*Anchovies;Pvinegar:Balsamic vinegar;Ptree nuts:Pine nuts toasted
Italian;Vegan pesto spirals;Ptree nuts;Ptree nuts:Pesto base>Cashew nuts;Nmilk:Nutritional yeast flakes;Nwheat:Chickpea flour;Pgarlic:Green garlic;Negg:Roasted aubergine
Italian;Restaurant gnocchi;Megg;Megg:~Egg binder;Pgluten:Gnocchi>Wheat flour;Pmilk:Sage butter;Ncorn:Mashed potatoes;Ptree nuts:Walnut pieces
Mediterranean;Falafel in flatbread;Psesame;Psesame:Yogurt sauce>Tahini;Pmilk:Plain yoghurt;Pgluten:Flatbread>Durum;Pchickpea:Ground chickpeas;Npeanut:Pea shoots
Mediterranean;Stuffed aubergine;Negg;Negg:Roasted baby eggplant;Ptree nuts:Chopped pistachios;Pmilk:Brined cheese;Pgluten:Cracked bulgur;Nsesame:Sunflower seeds
Mediterranean;Grilled fish platter;Pfish;Pfish:Grilled trout;Xshellfish:Grill>Shared equipment with prawns;Mmilk:*Herb butter;Ncitric acid:Preserved lemons;Pgarlic:Garlic oil
Mediterranean;Lentil soup;Ngluten;Ngluten:Brown rice grains;Plentil:Red lentils;Nmilk:Olive oil;Msesame:*Tahini drizzle;Pcelery:Celery stalk
French;Restaurant onion soup;Pgluten;Pgluten:Croutons>Baguette>Wheat flour;Pmilk:Gruyere cheese;Pwine:White wine;Psoy:Beef stock>Soy protein;Ponion:Caramelized onions
British;Commercial sausage rolls;Ppork;Ppork:Meat filling>Pork sausage;Pgluten:Pastry>Wheat flour;Pmilk:Pastry>Butter;Pegg:Glaze>Egg;Pmustard:Brown mustard seeds
Indian;Paneer curry;Pmilk;Pmilk:Clarified butter>Ghee;Ptree nuts:Sauce>Cashews;Pmustard:Mustard oil;Ngluten:Chickpea flour slurry;Pgarlic:Ginger garlic paste
Indian;Vegan lentil dal;Nmilk;Nmilk:Ghee-free oil;Plentil:Yellow lentils;Pmustard:Black mustard seeds;Mpeanut:*Peanut chutney;Nwheat:Basmati rice
Indian;Tandoori chicken;Pmilk;Pmilk:Marinade>Greek yogurt;Pmustard:Ground mustard seed;Pgarlic:Marinade>Garlic;Ncitric acid:Lemon wedges;Mtree nuts:*Slivered almonds
Indian;Gluten-free dosas;Ngluten;Ngluten:Fermented rice batter;Nwheat:Urad dal;Mmilk:*Ghee;Pcoconut:Coconut chutney;Ppeanut:Chutney>Roasted groundnuts
""")

recipes("H-oven", """
American;Brownie tray;Pegg;Pegg:Brownie batter>Hen eggs;Pgluten:Flour>Soft wheat;Pmilk:Unsalted butter;Ptree nuts:Chopped pecans;Nsoy:Sunflower lecithin chips
American;Vegan banana muffins;Negg;Negg:Mashed bananas;Nmilk:Almond milk beverage;Ptree nuts:Walnut halves;Pgluten:Whole spelt flour;Ncorn:Potato starch binder
American;Gluten-free peanut cookies;Xgluten;Xgluten:Oats milled on shared equipment with wheat;Ppeanut:Crunchy peanut butter;Nmilk:Whipped peanut butter;Pegg:Whole eggs;Nwheat:Rice flour blend
French;Vanilla custard;Pmilk;Pmilk:Custard>Whole milk;Pegg:Separated egg yolks;Pvanilla:Vanilla beans;Ncorn:Potato starch thickener;Nsucralose:Caster sugar
Peruvian;Cinnamon rice pudding;Pmilk;Pmilk:Sweetened condensed milk;Nwheat:Short grain rice;Megg:*Egg yolks;Pvanilla:Vanilla essence;Ncitric acid:Orange peel
Mexican;Cocoa drink;Mmilk;Mmilk:~Evaporated milk;Ngluten:Ground corn masa;Psoy:Chocolate disc>Soy lecithin;Nsucralose:Cane sugar crystals;Pcinnamon:Cinnamon sticks
Italian;Chilled tiramisu;Pegg;Pegg:Custard>Pasteurized egg yolks;Pmilk:Mascarpone cheese;Pgluten:Ladyfingers>Enriched wheat flour;Mrum:*Dark rum;Nbean:Coffee beans
Thai;Mango sticky rice;Nmilk;Nmilk:Sweet coconut milk;Ngluten:Glutinous rice;Psesame:Crunchy sesame topping;Nsugar:Sugar-free mango puree;Npeanut:Mung beans
American;Choose a pancake milk;Nmilk;Nmilk:Whole milk/Rice drink;Pegg:Flax binder/Egg whites;Pgluten:Rice flour/Wheat flour;Npeanut:Peanut butter/Apple butter;Nsoy:Soybean oil/Avocado oil
Mediterranean;Choose a salad topping;Ptree nuts;Ptree nuts:Croutons/Almond flakes;Ngluten:Bulgur/White rice;Nmilk:Feta cheese/Olives;Psesame:Mint/Tahini;Nfish:Tuna/Chickpeas
""")


def digest():
    payload = [LEGEND, CASES, DISHES, REFERENCES]
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def frozen():
    if digest() != (ROOT / "editorial.sha256").read_text().strip():
        raise ValueError("Editorial inputs changed. Create a new benchmark version.")


if __name__ == "__main__":
    for obj in [*CASES, *DISHES]:
        print(json.dumps(obj))
