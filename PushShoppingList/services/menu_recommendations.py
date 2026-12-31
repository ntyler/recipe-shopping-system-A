"""Private menu suggestions based on explicit feedback in a single cookbook."""

from collections import Counter

from .cookbook_service import clean_recipe_rating
from .product_food_checks import evaluate_product


def menu_picks(book, metadata, rules):
    """Give direct feedback priority, then sample different sections in menu order."""
    ordered = book.get("menu_orders", {})
    affinity = Counter()
    candidates = []
    for row in book["recipes"]:
        url = row["url"]
        saved = metadata(url) or {}
        if saved.get("archived_at") or saved.get("deleted_at"):
            continue
        section = (row.get("menu_section") or saved.get("menu_section")
                   or row.get("section_name") or saved.get("section_name") or "").strip()
        if section.isupper():
            section = section.title()
        rating = clean_recipe_rating(saved.get("rating", row.get("rating")))
        if 0 < rating < 3:
            continue
        favorite = bool(saved.get("favorite"))
        if section and (url in ordered or favorite or rating >= 4):
            affinity[section] += 1
        if url not in ordered:
            candidates.append((row, saved, section, favorite, rating))

    def priority(candidate):
        row, saved, section, favorite, rating = candidate
        photo = bool(saved.get("cover_image") or row.get("cover_image"))
        return favorite, rating if rating >= 4 else 0, affinity[section], photo

    # Check only as many candidates as needed for one row. No model calls or
    # rule labels, profile data or raw ingredients in the response.
    picks = []
    seen = set()
    deferred = []
    limit = min(10, len(book["recipes"]) // 2)
    if not limit:
        return []
    for candidate in sorted(candidates, key=priority, reverse=True):
        row, saved, section, favorite, rating = candidate
        if section in seen and not favorite and rating < 4:
            deferred.append(candidate)
            continue
        pick = _pick(candidate, affinity, rules)
        if pick:
            picks.append(pick)
            seen.add(section)
        if len(picks) == limit:
            return picks
    for candidate in deferred:
        pick = _pick(candidate, affinity, rules)
        if pick:
            picks.append(pick)
        if len(picks) == limit:
            break
    return picks


def _pick(candidate, affinity, rules):
    row, saved, section, favorite, rating = candidate
    if any(rules.values()):
        ingredients = [
            item.get("ingredient") or item.get("name") if isinstance(item, dict) else item
            for item in saved.get("ingredients") or []
        ]
        check = evaluate_product({
            "name": saved.get("recipe_title") or row.get("name"),
            "description": row.get("menu_description") or saved.get("menu_description") or saved.get("description"),
            "ingredients": ingredients,
        }, rules)
        if check["blocked_by"] or check["review"] or check["missing_required"]:
            return None
    if favorite:
        reason = "Your favorite"
    elif rating >= 4:
        reason = f"You rated it {rating}/5"
    elif affinity[section]:
        reason = "More from " + section
    else:
        reason = section or "Explore the menu"
    return {"url": row["url"], "reason": reason}
