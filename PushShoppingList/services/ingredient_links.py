"""Account-local navigation. Never rewrite recipe ingredients or shopping quantities."""
from collections import defaultdict

from werkzeug.exceptions import BadRequest, Conflict, NotFound

from PushShoppingList.services import recipe_master_data_service as master


def _name(value):
    if not isinstance(value, str) or len(value) > 250 or not value.strip():
        raise BadRequest("Invalid ingredient name.")
    return master.clean_text(value)


def _id(value):
    text = str(value)
    if not text.isascii() or not text.isdigit() or not 0 < len(text) <= 16 or not 0 < int(text) <= 9007199254740991:
        raise BadRequest("Invalid ingredient ID.")
    return int(text)


def resolve(items):
    """Match explicit references first. Never let a stale ID fall through to a different record."""
    if not isinstance(items, list) or len(items) > 100:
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
    if len(wanted) > 500:
        raise BadRequest("Too many ingredient references.")

    owner = master.scoped_recipe_user_id()
    by_name = defaultdict(set)
    records = {}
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
            if wanted:
                marks = ",".join("?" for _ in wanted)
                records = {row[0]: {"id": row[0], "name": row[1]} for row in db.execute(
                    f"SELECT id, name FROM ingredients WHERE user_id=? AND id IN ({marks})",
                    (owner, *wanted),
                )}

    result = []
    for name, ids in keys:
        targets = ids or sorted(by_name[name])
        matches = [records[key] for key in targets if key in records]
        result.append({"matches": matches, "stale": bool(ids and len(matches) != len(ids))})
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
