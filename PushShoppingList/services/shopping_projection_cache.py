"""Bounded reuse of pure calculations. Never cache authority or mutable drafts."""
from collections import OrderedDict
import hashlib
import json
from threading import Lock

from .storage_service import active_user_id


def _encode(value):
    # Preserve order: it can affect source indexes and the selected option.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


class ProjectionCache:
    """One process, with account and all calculation inputs in the digest."""

    def __init__(self, limit=24 * 1024 * 1024):
        self.limit = limit
        self.size = 0
        self.entries = OrderedDict()
        self.lock = Lock()

    def scope(self, *dependencies):
        user = active_user_id()
        if user:
            try:
                return hashlib.sha256(_encode([user, dependencies])).digest()
            except (TypeError, ValueError):
                return None

    def compute(self, scope, inputs, build):
        if not scope:
            return build()
        try:
            key = hashlib.sha256(scope + _encode(inputs)).digest()
        except (TypeError, ValueError):
            # Legacy in-memory projections can contain non-JSON quantities.
            return build()
        with self.lock:
            hit = self.entries.get(key)
            if hit is not None:
                self.entries.move_to_end(key)
        if hit is not None:
            return json.loads(hit)

        result = build()
        try:
            encoded = _encode(result)
        except (TypeError, ValueError):
            return result
        # Bound both the serialized data and the number of tiny entries.
        if len(encoded) <= min(self.limit, 512 * 1024):
            with self.lock:
                if key not in self.entries:
                    self.entries[key] = encoded
                    self.size += len(encoded)
                    while self.size > self.limit or len(self.entries) > 12000:
                        self.size -= len(self.entries.popitem(last=False)[1])
        return result


# A large list's summaries must not evict all the recipe calculations that
# produced it before the next lookup. Both budgets apply across all accounts.
recipe_projections = ProjectionCache(32 * 1024 * 1024)
summaries = ProjectionCache(16 * 1024 * 1024)
