"""Drink-specific cover prompts shared by recipe and menu image generation."""
import re


PURPOSE = "beverage title image"
NEGATIVE = (
    "food, plated meal, plate, bowl, soup, dinner, cutlery, fork, knife, hands, "
    "people, overhead view, flat lay, multiple glasses, bottle, can, lettering, collage, "
    "cropped, cut off, duplicate, out of frame, floating objects"
)

# Bare names like Orange only mean a drink in a beverage section. Match a drink
# noun at the end of standalone titles so coffee cake and tea ice cream stay food.
_SECTION = re.compile(
    r"\b(?:beverages?|drinks?|smoothies|juices|coffees?|teas?|sodas?|cocktails?|mocktails?|milkshakes?)\b"
)
_DRINK = re.compile(
    r"\b(?:tea|chai|boba|coffee|cappuccino|espresso|latte|mocha|americano|"
    r"lemonade|limeade|soda|cola|smoothie|milkshake|juice|cocktail|mocktail|"
    r"fruit punch|iced chocolate|hot chocolate|coconut water|sparkling water|cold brew|"
    r"coke|sprite|pepsi|7up|root beer)$"
)
_FOOD = re.compile(r"\b(?:cake|bread|cookies?|brownies?|soup|sauce|ice cream|pudding|salad|ribs|chicken)\b")


def _words(value):
    return " ".join(re.findall(r"\w+", str(value or "").casefold().replace("_", " ")))


def is_beverage(recipe, title):
    name = _words(title)
    if not name or _FOOD.search(name):
        return False
    if _DRINK.search(name):
        return True
    if not isinstance(recipe, dict):
        return False
    return any(_SECTION.search(_words(recipe.get(key))) for key in (
        "menu_section", "section", "section_name", "category", "broad_category", "meal_type",
    ))


def _subject(name):
    # Start with the vessel, liquid and temperature. These matter most to
    # short-context diffusion models, especially for ambiguous menu names.
    if "bubble tea" in name or "boba" in name:
        return "one clear cup of creamy " + name + " with black tapioca pearls at the bottom and a wide straw"
    if "thai" in name and re.search(r"\btea\b", name) and "hot" not in name:
        return "one tall glass of orange Thai iced milk tea, swirls of creamy milk and ice cubes"
    if name in {"coconut juice", "coconut water"}:
        return "a clear glass of chilled coconut water with a straw, cut coconut half beside it, white coconut flesh"
    if name in {"coke", "diet coke", "coca cola", "diet cola", "cola", "pepsi", "diet pepsi"}:
        return "a single tumbler of dark brown cola soda on ice, condensation and tiny bubbles"
    if name in {"sprite", "7up", "7 up"}:
        return "one tall glass of transparent sparkling lemon lime soda, ice cubes and a lime wedge"
    if name == "orange":
        return "one glass of bright orange citrus drink with ice cubes and an orange slice on the rim"
    if name in {"drinks", "drink", "beverage", "beverages"}:
        return "one clear glass of refreshing iced beverage with condensation"
    if name == "fruit punch":
        return "one tumbler of ruby red tropical fruit punch with a pineapple slice on the rim"
    if name == "fruit tea":
        return "one clear glass of amber iced fruit tea with peach slices and ice cubes"
    if "lemonade" in name:
        return f"one clear glass of {name} with ice cubes and a lemon slice"
    if name in {"sweet tea", "unsweet tea", "unsweetened tea", "iced tea", "ice tea",
                "vietnamese ice tea", "vietnamese iced tea"}:
        return f"one clear tumbler of golden amber {name} with visible ice cubes, condensation"
    if re.search(r"\b(?:ice|iced|chilled|cold)\b", name):
        return f"one tall clear glass of {name} with ice cubes, condensation"
    if name in {"tea", "hot tea"}:
        return "one glass teacup with a handle filled with steaming hot clear amber tea"
    if re.search(r"\b(?:tea|coffee|latte|cappuccino|espresso|chai|mocha|americano|hot chocolate)\b", name):
        return f"one cup of steaming {name}"
    return f"one glass of {name} beverage"


def cover_prompt(title, recipe=None):
    name = _words(title)
    description = _words((recipe or {}).get("description"))
    if "free refill" in description and not _DRINK.search(name):
        subject = "one glass of fountain soda with ice and tiny bubbles"
    else:
        subject = _subject(name)
    return (
        f"Beverage photograph of {subject}. "
        "Single drink centered on a cafe table, full view with space above and below, eye level side view, "
        "clean uncluttered background, soft window light, crisp realistic detail, "
        "plain unbranded drinkware, no lettering."
    )
