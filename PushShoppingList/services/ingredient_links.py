"""Account-local navigation. Never rewrite recipe ingredients or shopping quantities."""
import re
from collections import defaultdict

from werkzeug.exceptions import BadRequest, Conflict, NotFound

from PushShoppingList.services import recipe_master_data_service as master
from PushShoppingList.services.image_variant_service import local_static_image_path, ready_webp_variant, static_url_for_path


def _name(value):
    if not isinstance(value, str) or len(value) > 250 or not value.strip():
        raise BadRequest("Invalid ingredient name.")
    return master.clean_text(value)


def _id(value):
    text = str(value)
    if not text.isascii() or not text.isdigit() or not 0 < len(text) <= 16 or not 0 < int(text) <= 9007199254740991:
        raise BadRequest("Invalid ingredient ID.")
    return int(text)


_PORTION = re.compile(r"^(?:\d+(?:[./]\d+)? )?(?:cups?|tablespoons?|teaspoons?) of ")
_CUT = re.compile(r"(?:(?:finely|thinly|roughly) )?(?:sliced|chopped|diced|minced|cubed)(?: thin)?")
_COLOR = r"(?:red|yellow|green|orange|purple|white)"
_COLORS = re.compile(rf" \({_COLOR}(?:, *{_COLOR})+\)$")


def _photo_labels(label):
    """Read old recipe descriptions as picture labels only, never as purchase aliases."""
    label = _PORTION.sub("", label)
    label = _COLORS.sub("", label)
    food, comma, prep = label.partition(", ")
    if not comma or _CUT.fullmatch(prep):
        yield food
    elif prep == "cooked":
        yield "cooked " + food
        yield food
        if food == "white rice":
            yield "cooked rice"


def _photo_record(record):
    # Prefer a ready thumbnail, retaining the original if the thumbnail fails to decode.
    photo = dict(record)
    url = (photo.get("image_url") or "").strip()
    if url.startswith("/static/generated/"):
        path = local_static_image_path(url)
        thumb = ready_webp_variant(path, "thumb") if path else None
        if thumb:
            photo["thumb_url"] = static_url_for_path(thumb)
    return photo


def _review_photos(db, owner, keys, items, by_name, records):
    """Keep image selection separate from navigation and ambiguous-link choices."""
    selected, missing = {}, defaultdict(list)
    for index, (item, (name, ids)) in enumerate(zip(items, keys)):
        if item.get("image") is not True:
            continue
        targets = ids or by_name[name]
        if any(uid not in records for uid in targets):
            continue  # Never infer a photo from a stale or foreign reference.
        if not targets:
            missing[name].append(index)
            continue
        exact = [records[uid] for uid in targets if master.normalized_master_name(records[uid]["name"]) == name]
        if len(exact) == 1:
            if len(targets) > 1 and exact[0].get("image_url"):
                selected[index] = exact[0]
            elif len(targets) == 1 and not exact[0].get("image_url"):
                missing[name].append(index)
    if missing:
        # One account-scoped scan for the batch. Don't pick the first search
        # result when two different pictures describe the same shopping label.
        candidates = defaultdict(list)
        for row in db.execute("""
            SELECT id, name, normalized_name, image_url FROM ingredients
            WHERE user_id=? AND image_url IS NOT NULL AND trim(image_url) != ''
              AND (normalized_name LIKE '%, %' OR normalized_name LIKE '% (%)'
                   OR normalized_name LIKE '% of %')
        """, (owner,)):
            for key in _photo_labels(row["normalized_name"]):
                if key in missing:
                    candidates[key].append(dict(id=row["id"], name=row["name"], image_url=row["image_url"]))
        for name, choices in candidates.items():
            if len(choices) == 1:
                for index in missing[name]:
                    selected[index] = choices[0]
    return selected


def resolve(items, *, details=False):
    """Match explicit references first. Never let a stale ID fall through to a different record."""
    if not isinstance(items, list) or len(items) > (2 if details else 100):
        raise BadRequest("Invalid ingredient batch.")
    keys, wanted, names = [], set(), set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("ids", []), list):
            raise BadRequest("Invalid ingredient reference.")
        name = master.normalized_master_name(_name(item.get("name")))
        ids = sorted({_id(value) for value in item.get("ids", [])})
        keys.append((name, ids))
        if ids:
            wanted.update(ids)
        else:
            names.add(name)
    if len(wanted) > (2 if details else 500):
        raise BadRequest("Too many ingredient references.")

    owner = master.scoped_recipe_user_id()
    by_name = defaultdict(set)
    records = {}
    review_photos = {}
    with master.existing_recipe_master_read_connection() as db:
        if db is not None and master.recipe_master_table_exists(db, "ingredients"):
            if names:
                marks = ",".join("?" for _ in names)
                for row in db.execute(f"""
                    SELECT id, normalized_name FROM ingredients
                    WHERE user_id=? AND normalized_name IN ({marks})
                    UNION ALL
                    SELECT ingredient_id, normalized_alias FROM ingredient_aliases
                    WHERE user_id=? AND normalized_alias IN ({marks})
                """, (owner, *names, owner, *names)):
                    by_name[row[1]].add(row[0])
                if master.recipe_master_table_exists(db, "ingredient_navigation_links"):
                    for row in db.execute(f"""
                        SELECT normalized_name, ingredient_id FROM ingredient_navigation_links
                        WHERE user_id=? AND normalized_name IN ({marks})
                    """, (owner, *names)):
                        if not by_name[row[0]]:
                            by_name[row[0]].add(row[1])
                for matches in by_name.values():
                    wanted.update(matches)
            photos = not details and any(item.get("image") is True for item in items)
            has_images = photos and "image_url" in master.recipe_master_column_names(db, "ingredients")
            if wanted:
                marks = ",".join("?" for _ in wanted)
                # Thumbnail requests share the normal account-scoped lookup, without
                # the per-record aliases and section metadata used by Quick Edit.
                fields = "id, name"
                if has_images:
                    fields += ", image_url"
                records = {row[0]: dict(row) for row in db.execute(
                    f"SELECT {fields} FROM ingredients WHERE user_id=? AND id IN ({marks})",
                    (owner, *wanted),
                )}
                # Quick Edit only uses unambiguous matches. Keep normal link batches
                # small and avoid loading the master editor's entire registry.
                if details:
                    ids = set()
                    for name, explicit in keys:
                        targets = explicit or by_name[name]
                        if len(targets) == 1:
                            ids.update(targets)
                    ids.intersection_update(records)
                    if ids:
                        marks = ",".join("?" for _ in ids)
                        fields = ("id", "image_url", "store_section", "store_section_source",
                                  "store_section_user_confirmed", "store_section_confidence",
                                  "store_section_rule", "store_section_reason", "classifier_version")
                        columns = master.recipe_master_column_names(db, "ingredients")
                        projection = ", ".join(field for field in fields if field in columns)
                        for row in db.execute(
                            f"SELECT {projection} FROM ingredients WHERE user_id=? AND id IN ({marks})",
                            (owner, *ids),
                        ):
                            records[row["id"]].update(dict(row), aliases=[])
                        for row in db.execute(
                            f"SELECT ingredient_id, alias_name FROM ingredient_aliases WHERE user_id=? AND ingredient_id IN ({marks})",
                            (owner, *ids),
                        ):
                            records[row[0]]["aliases"].append(row[1])
            if has_images:
                review_photos = _review_photos(db, owner, keys, items, by_name, records)

    result = []
    for index, (item, (name, ids)) in enumerate(zip(items, keys)):
        targets = ids or sorted(by_name[name])
        matches = [records[key] for key in targets if key in records]
        if not details:
            if item.get("image") is True and len(targets) == len(matches) == 1:
                matches = [_photo_record(matches[0])]
            else:
                matches = [dict(id=r["id"], name=r["name"]) for r in matches]
        result.append({"matches": matches, "stale": bool(ids and len(matches) != len(ids))})
        if index in review_photos:
            result[-1]["image"] = _photo_record(review_photos[index])
    return result


def confirm(data):
    """An explicit choice for an otherwise unlinked label is not a recipe edit or a purchase alias."""
    if data.get("confirm") is not True or data.get("action") not in ("link", "create"):
        raise BadRequest("Confirm the ingredient link.")
    owner = master.scoped_recipe_user_id()
    name = _name(data.get("name"))
    key = master.normalized_master_name(name)
    with master.recipe_master_connection(owner) as db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS ingredient_navigation_links (
                user_id TEXT NOT NULL, normalized_name TEXT NOT NULL,
                ingredient_id INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
                PRIMARY KEY (user_id, normalized_name)
            )
        """)
        if db.execute("""
            SELECT id FROM ingredients WHERE user_id=? AND normalized_name=?
            UNION ALL SELECT ingredient_id FROM ingredient_aliases WHERE user_id=? AND normalized_alias=?
            UNION ALL SELECT ingredient_id FROM ingredient_navigation_links WHERE user_id=? AND normalized_name=?
        """, (owner, key, owner, key, owner, key)).fetchone():
            raise Conflict("This name already has a link.")
        if data["action"] == "create":
            record = master.upsert_master_record(db, "ingredients", owner, name)
            return {"id": record["id"], "name": name}
        target = _id(data.get("ingredient_id"))
        row = db.execute("SELECT name FROM ingredients WHERE user_id=? AND id=?", (owner, target)).fetchone()
        if not row:
            raise NotFound("Ingredient unavailable.")
        db.execute("INSERT INTO ingredient_navigation_links (user_id,normalized_name,ingredient_id) VALUES (?,?,?)",
                   (owner, key, target))
        return {"id": target, "name": row[0]}
