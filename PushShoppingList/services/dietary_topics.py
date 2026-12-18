"""Shared non-medical vocabulary for provider-generated grocery group names."""
KINDS = ("Dietary preference", "General ingredient restriction", "Nutritional goal")
# Limit provider-authored titles to neutral grocery language. User-defined names,
# diagnoses, reasons, account IDs and even persistent rule IDs stay out of the prompt.
WORDS = """added additives additive artificial bakery baking beverages breakfast caffeine
cereals certified chocolate choices claims clean color colors coloring colour corn cooking
curing dairy drinks dye dyes eggs emulsifiers enhancers everyday fats fat fiber fish
flavor flavoring flavors flour food foods free fresh fruit fruits gluten grain grains
herbs household hydrogenated ingredient ingredients label labels lactose legumes local low
meat meats milk mineral minerals natural nut nuts nutrition oil oils organic other pantry
personal plant based poultry preference preferences preservation preservative preservatives
processed processing products produce protein proteins reduced refined salt seafood seeds
shopping simple snacks sodium sources soy spices sugar sugars sweetener sweeteners sweets
syrup syrups texture vegetables vegan vegetarian wheat whole and avoidance review checks
restrictions alternatives substitutes acid acids antioxidants seasoning seasonings iodine
seaweed cocoa nitrates nitrites cured fortification agents sweetening sweetened
unsweetened soft""".split()
PURPOSES = {
    "source": "Check how products are sourced or produced.",
    "preservation": "Group ingredients used to preserve foods or extend shelf life.",
    "sweetening": "Compare sweetening ingredients across products.",
    "composition": "Check for related ingredients in product descriptions and labels.",
    "processing": "Review ingredients used in food processing.",
    "claim": "Check for related claims on product labels.",
    "nutrition": "Review related nutrients or per-serving targets.",
    "flavor": "Group ingredients used for flavor or color.",
}


def grocery_topic(words, kind, purpose):
    if (not isinstance(words, list) or not 1 <= len(words) <= 5 or not all(w in WORDS for w in words)
            or kind not in KINDS or not isinstance(purpose, str) or purpose not in PURPOSES):
        raise ValueError("Invalid grocery group")
    name = " ".join(words).title().replace(" And ", " and ").replace("Gluten Free", "Gluten-Free")
    if len(name) > 80:
        raise ValueError("Invalid grocery group")
    return {"name": name, "kind": kind, "reason": PURPOSES[purpose]}
