"""Read the library in small pages. Apply or undo one revision-checked recipe at a time."""
from copy import deepcopy
import logging
import uuid

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadData

from . import cookbook_service, ingredient_role as role, ingredient_type_service as types
from . import recipe_edit_service as editor, shopping_unit_cleanup as cleanup
from .recipe_url_service import recipe_edit_page_url
from .file_lock_service import workspace_write_lock
from .shopping_workspace import Changed, key

LOGGER = logging.getLogger(__name__)
PAGE = 8


def _books():
    books = cookbook_service.load_cookbooks_raw_payload().get("cookbooks", [])
    return {str(book.get("id") or cookbook_service.cookbook_slug(book["name"])): book
            for book in books if isinstance(book, dict) and book.get("name")}


def _scope(scope):
    if scope == "library":
        return {k: v[0] for k, v in cleanup._scope(None).items()}
    book = _books().get(scope.removeprefix("book:")) if scope.startswith("book:") else None
    if not book:
        raise Changed("Choose a cookbook that is still in this workspace.")
    urls = (r.get("url") if isinstance(r, dict) else r for r in book.get("recipes", []))
    return {editor.normalize_recipe_url_key(url): url for url in urls if url}


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="recipe-ingredient-type-review-v1")


def _revision(recipe):
    # Some ingredient writes update the SQL rows without changing the editor stamp.
    return key(editor.recipe_edit_revision(recipe), recipe.get("ingredients"))


def _read(token, action, owner, age=1800):
    try:
        operation, user, data = _signer().loads(str(token or ""), max_age=age)
    except BadData as exc:
        raise Changed("Review expired. Scan again to see current recipes.") from exc
    if user != owner or operation != action:
        raise Changed("These changes belong to a different review.")
    return data


def _candidates(recipe, lookup):
    parents = {id(i) for i in recipe.get("ingredients", [])}
    for index, (ref, row, item) in enumerate(role.occurrences(recipe)):
        kind, reason = role.classify(row, lookup, alternative=id(row) not in parents)
        if not kind:
            continue
        ident = key(index, ref, row)
        yield ident, row, dict(id=ident, name=item.get("ingredient") or item.get("name") or "Ingredient",
                                ref=ref, kind=kind, reason=reason, current=role.explicit(row),
                                optional=role.is_optional(row) or role.presentation(row, lookup)[0] == "optional")


def _scan(owner, body, scope, registry):
    identity = key(sorted(scope))
    offset = 0
    if body.get("cursor"):
        prior, offset = _read(body["cursor"], "page", owner)
        if prior != identity:
            raise Changed("Recipe membership changed. Start a new scan.")
    urls = sorted(scope)
    groups = []
    unavailable = 0
    lookup = role.definitions(registry)
    for url_key in urls[offset:offset + PAGE]:
        url = scope[url_key]
        try:
            recipe = cleanup._load(url)
            if not recipe:
                unavailable += 1
                continue
            items = [item for _, _, item in _candidates(recipe, lookup)]
            if items:
                data = [url_key, _revision(recipe), [item["id"] for item in items]]
                groups.append(dict(title=cleanup._title(recipe), href=recipe_edit_page_url(url),
                                   token=_signer().dumps(["apply", owner, data]), items=items))
        except Exception:
            LOGGER.exception("Skipping unreadable recipe in ingredient type review")
            unavailable += 1
    end = min(offset + PAGE, len(urls))
    cursor = _signer().dumps(["page", owner, [identity, end]]) if end < len(urls) else None
    return dict(groups=groups, cursor=cursor, scanned=end, total=len(urls), unavailable=unavailable)


def _change(recipe, choices, registry):
    lookup = role.definitions(registry)
    targets = {t["id"]: t for t in registry["types"]}
    before = []
    for ident, row, item in _candidates(recipe, lookup):
        if ident not in choices:
            continue
        target = targets.get(choices[ident])
        if not target or target["id"] == "misc":
            raise Changed("Choose a current replacement type.")
        if item["optional"] != (target["id"] == "optional"):
            raise Changed("Change optional status in the recipe editor.")
        old = {k: row[k] for k in role.FIELDS if k in row}
        before.append([item["ref"], row.get("ingredient"), old, target["value"]])
        for field in set(old) | {"section"}:
            row[field] = target["value"]
    if len(before) != len(choices):
        raise Changed("Ingredient details changed. Review this recipe again.")
    return before


def _restore(recipe, before):
    rows = list(role.occurrences(recipe))
    for ref, name, old, value in before:
        matches = [row for identity, row, _ in rows if list(identity) == ref and row.get("ingredient") == name]
        if len(matches) != 1 or role.explicit(matches[0]) != value:
            raise Changed("Ingredient changed since review. Undo skipped.")
        row = matches[0]
        for k in role.FIELDS:
            row.pop(k, None)
        row.update(old)


def handle(user, body):
    if not isinstance(body, dict):
        raise ValueError("Expected a review request.")
    action = body.get("action")
    if action == "books":
        return dict(books=[dict(id="book:" + ident, name=book["name"]) for ident, book in _books().items()])
    scope_name = str(body.get("scope") or "")
    owner = [user, scope_name]
    if action == "scan":
        return _scan(owner, body, _scope(scope_name), types.ingredient_type_registry_payload(user))
    if action not in ("apply", "undo") or body.get("confirmed") is not True:
        raise ValueError("Confirm the changes before saving.")
    undo = action == "undo"
    url_key, revision, data = _read(body.get("token"), action, owner, 86400 if undo else 1800)
    choices = body.get("choices")
    if not undo and (not isinstance(choices, dict) or not choices or
                     any(k not in data or not isinstance(v, str) for k, v in choices.items())):
        raise ValueError("Select reviewed ingredients and a replacement type.")
    with workspace_write_lock("recipe-editor"), editor._RECIPE_OUTPUT_WRITE_LOCK:
        url = _scope(scope_name).get(url_key)
        recipe = cleanup._load(url) if url else None
        if not recipe or _revision(recipe) != revision:
            raise Changed("Recipe changed or moved since review. No changes made.")
        draft = deepcopy(recipe)
        if undo:
            _restore(draft, data)
        else:
            data = _change(draft, choices, types.ingredient_type_registry_payload(user))
        draft["_editor_version"] = uuid.uuid4().hex
        draft["updated_at"] = editor.now_iso()
        saved = editor.save_recipe_output_with_requirements(url, draft, previous_recipe_data=recipe,
                                                             force_store_sections_from_recipe=False)
        token = None if undo else _signer().dumps(["undo", owner, [url_key, _revision(saved), data]])
        return dict(count=len(data), undo=token)
