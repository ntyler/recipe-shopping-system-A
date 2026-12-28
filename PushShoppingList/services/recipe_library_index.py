"""Bounded, private projections of the current recipe collection.

The recipe files and normalized tables remain authoritative. The index only
holds card data and review counts. Never cache an authenticated HTML response.
"""
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from datetime import date
from functools import lru_cache
from pathlib import Path

from flask import current_app, has_request_context
from itsdangerous import BadData, URLSafeSerializer

from . import durable_document_runtime_service as durable
from . import ingredient_assessments, ingredient_relationships, recipe_master_data_service as master
from . import storage_service as storage


def _digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), default=str).encode()).digest()


def _stat(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_mtime_ns, info.st_ctime_ns, info.st_size


def _tree(directory):
    # On Windows scandir supplies timestamps and sizes without opening every file.
    try:
        entries = os.scandir(directory)
    except FileNotFoundError:
        return ()
    with entries:
        return sorted((e.name, _tree(e.path) if e.is_dir(follow_symlinks=False) else _stat(e))
                      for e in entries)


def _db(path):
    return str(path), _stat(path), _stat(Path(str(path) + "-wal"))


def _versions(root):
    extractor = root / "recipe-extractor"
    data = extractor / "data"
    return (
        _db(master.RECIPE_MASTER_DB_PATH), _db(root / "ingredient_assessments.sqlite3"),
        _stat(root / "cookbooks.json"), _stat(data / "recipe_ingredients.json"),
        _tree(data / "output"), _tree(data / "pdf"), _tree(extractor / "uploads" / "recipe_covers"),
    )


def _evidence():
    state = ingredient_assessments.snapshot()
    if state.get("unavailable"):
        return None
    # A stored assessment can become stale without a database write. Food
    # disclosures expire by local date. Don't freeze a pending job's state.
    now = time.time()
    if any(ingredient_assessments.live(started, error, now)
           for _, started, error in state.get("requests", {}).values()):
        return None
    current = tuple(0 <= now - row["checked"] < ingredient_assessments.TTL
                    for key in ("rows", "pairs") for row in state.get(key, {}).values())
    return date.today(), state.get("model"), current


@lru_cache(maxsize=1)
def _review_revision():
    # A deployment can change the meaning of a food check independently of
    # the user's data. Fingerprint the code once per worker, not per card.
    services = Path(__file__).parent
    paths = sorted(services.glob("*.py")) + [services.parent / "routes" / "main_routes.py"]
    return _digest([(p.name, _stat(p)) for p in paths])


def _review_store(root, scope, policy):
    # Keep only opaque input fingerprints and counts across worker restarts.
    # Authenticate the snapshot and bind it to its account and review inputs.
    if not current_app.secret_key:
        return None
    try:
        salt = _digest(("library-reviews-v1", scope, policy, _review_revision()))
    except OSError:
        return None
    return root / ".cache" / "recipe-reviews.json", URLSafeSerializer(current_app.secret_key, salt=salt)


def _restore_reviews(store):
    if store:
        path, serializer = store
        try:
            return serializer.loads(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, BadData, ValueError, TypeError):
            pass
    return {}


class _Projection:
    def __init__(self, previous, rules_key, assessments, evidence, media=()):
        self.previous = previous
        self.rows = {}
        self.reviews = {}
        self.restored = {}
        self.media = media
        self.policy = (rules_key, assessments, evidence, _digest(ingredient_relationships.catalog()))

    def lookup(self, recipe, saved, metadata):
        key = _digest((recipe, saved, metadata))
        url = recipe["url"]
        old = self.previous
        if old and old.media == self.media and old.policy == self.policy and url in old.rows:
            if old.rows[url][0] == key:
                self.rows[url] = old.rows[url]
                self.reviews[url] = old.reviews[url]
                return deepcopy(old.rows[url][1])
        self.rows[url] = (key, None)
        return None

    def review(self, url, saved, compute):
        # Ratings, cookbook moves and covers don't change ingredient evidence.
        key = _digest((url, {k: v for k, v in saved.items() if k not in (
            "rating", "favorite", "cover_image", "updated_at", "last_modified")})).hex()
        old = self.previous
        if old and self.policy == old.policy and url in old.reviews and old.reviews[url][0] == key:
            status = old.reviews[url][1]
        elif key in self.restored:
            status = self.restored[key]
        else:
            result = compute()
            status = {k: result.get(k) for k in
                      ("needs_review", "count", "conflicts", "alternative_conflicts")}
        self.reviews[url] = key, status
        return status

    def store(self, url, row):
        self.rows[url] = self.rows[url][0], deepcopy(row)


class _Collection:
    def __init__(self):
        self.lock = threading.Lock()
        self.key = self.projection = self.context = None


_collections = OrderedDict()
_lock = threading.Lock()


def recent_projection(rules):
    """Reuse validated review counts on Home without scanning or rebuilding the library."""
    if not has_request_context() or not storage.active_user_id() or durable.durable_backend_mode() != "json":
        return None
    root = storage.user_data_root()
    scope = (storage.active_user_id(), str(root), str(master.RECIPE_MASTER_DB_PATH))
    try:
        evidence = _evidence()
        assessments = _db(root / "ingredient_assessments.sqlite3")
    except OSError:
        return None
    if evidence is None:
        return None
    projection = _Projection(None, _digest(rules), assessments, evidence)
    projection.restored = _restore_reviews(_review_store(root, scope, projection.policy))
    return projection


def materialize(recipes, rules, build):
    """One writer per account. Revalidate even when another worker made the edit."""
    if not has_request_context() or not storage.active_user_id() or durable.durable_backend_mode() != "json":
        return build(None)
    root = storage.user_data_root()
    scope = (storage.active_user_id(), str(root), str(master.RECIPE_MASTER_DB_PATH))
    with _lock:
        collection = _collections.setdefault(scope, _Collection())
        _collections.move_to_end(scope)
        if len(_collections) > 16:
            _collections.popitem(last=False)

    with collection.lock:
        try:
            versions = _versions(root)
            evidence = _evidence()
        except OSError:
            return build(None)
        if evidence is None:
            return build(None)
        rules_key = _digest(rules)
        key = (_digest(recipes), rules_key, versions, evidence)
        if key == collection.key:
            return deepcopy(collection.context)
        projection = _Projection(collection.projection, rules_key, versions[1], evidence, versions[5:])
        store = _review_store(root, scope, projection.policy)
        if collection.projection is None:
            projection.restored = _restore_reviews(store)
        context = build(projection)
        projection.previous = None
        changed = (collection.projection is None or collection.projection.policy != projection.policy
                   or collection.projection.reviews != projection.reviews)
        counts = dict(projection.reviews.values())
        publish = store and changed and counts != projection.restored
        projection.restored = {}
        # Don't publish a mixture of two different revisions during an import.
        try:
            if versions == _versions(root):
                collection.key, collection.projection, collection.context = key, projection, deepcopy(context)
                if publish:
                    path, serializer = store
                    durable.atomic_write_json(path, serializer.dumps(counts))
        except OSError:
            pass
        return context
