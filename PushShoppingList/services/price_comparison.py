"""List-scoped comparisons of saved offers. Never infer a price or change demand."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import math
import re

from flask import current_app, g
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import shopping_workspace as shop, shopping_totals as totals, pantry_balance as balance
from . import food_rules_service as food, history_workspaces as history, meal_plan_service as meals
from . import product_selection_service as products
from .shopping_estimates import quantity_key
from .store_settings_service import valid_store_keys
from .store_directory_service import _link
from .recipe_quantity_service import format_fraction

MAX_AGE = timedelta(days=7)
MAX_PACKS = 9999


def timestamp(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def capacity(size, count, name):
    """An explicit N x size and a package_count describe the same multiplier."""
    size = str(size or "").strip()
    match = re.fullmatch(r"(\d+)\s*[x×]\s*(.+)", size, re.I)
    factor = str(count or "1").strip()
    if match:
        if factor not in ("1", match[1]):
            return None
        factor, size = match.groups()
    if not re.fullmatch(r"[1-9]\d{0,3}", factor):
        return None
    pair = totals._parse(re.sub(r"(?i)(?<=\d)\s*(ct|count|units?)$", " each", size), name)
    if not pair or not pair[1] or pair[0] > 10**7:
        return None
    return pair[0] * int(factor), pair[1]


def _price(offer, raw, now):
    """Only use unconditional, in-date sale prices for this package."""
    cents = offer["cents"]
    until = timestamp(raw.get("sale_end") or raw.get("sale_expires_at"))
    start = timestamp(raw.get("sale_start"))
    sale = shop.money(raw.get("sale_price"))
    if (
        sale
        and until
        and now < until
        and (not raw.get("sale_start") or start and start <= now)
        and not any(raw.get(k) for k in ("requires_membership", "coupon_required", "minimum_quantity"))
        and cents
        and sale < cents
    ):
        return sale, True
    return cents, False


def _quote(offer, raw, row, target, now, rules, store_label, method, locked):
    name = offer["name"]
    cents, sale = _price(offer, raw, now)
    stamp = timestamp(offer["updated"])
    age = (
        "undated"
        if not stamp or stamp > now + timedelta(minutes=5)
        else (
            "outdated"
            if now - stamp > MAX_AGE
            else "current"
            if now - stamp < timedelta(days=1)
            else "cached"
        )
    )
    disabled = ""
    warnings = []
    if offer["disabled"] or offer["available"] is False:
        disabled = "Unavailable"
    elif not cents or not offer["currency"]:
        disabled = "Missing price"
    elif age == "outdated":
        disabled = "Outdated price"
    if age == "undated":
        warnings.append("Price date unknown")
    if offer["available"] is not True:
        warnings.append("Check availability")
    if not offer["address"]:
        warnings.append("Check store location")
    if offer[method] is False:
        disabled = "Unavailable for " + method

    unit = row["unit"]
    pack = capacity(offer["size"], offer["count"], name)
    per = None
    if pack and unit and balance.measure(pack[1])[0] == balance.measure(unit)[0]:
        per = pack[0] * balance.measure(pack[1])[1] / balance.measure(unit)[1]
    if not per:
        disabled = disabled or ("Check package size" if not pack else "Check unit")
    amount = balance.number(row["amount"], zero=True) if row["amount"] else None
    count = math.ceil(amount / per) if amount and per else None
    if not count or count > MAX_PACKS:
        disabled = disabled or "Check quantity"
    if row["covered"] or row["purchased"]:
        disabled = "Already covered"
    compact = name
    for decoration in (offer["size"], offer["brand"]):
        if decoration:
            compact = re.sub(
                r"(^" + re.escape(decoration) + r"\s+|\s*[-,(]?\s*" + re.escape(decoration) + r"\)?$)",
                "",
                compact,
                flags=re.I,
            ).strip()
    exact = balance.identity(compact) == balance.identity(target) or balance.identity(
        name
    ) == balance.identity(target)
    if (
        locked
        and locked["package"] != offer["package"]
        and (locked["family"] != offer["family"] or locked["variant"] != offer["variant"])
    ):
        warnings.append("Different product or variant")
    elif not exact and not (locked and locked["package"] == offer["package"]):
        warnings.append("Verify product match")
    if raw.get("source") == "search-page-fallback":
        disabled = "Unverified product"
    if not disabled:
        status = food.annotate_product_food_rules(raw, rules)["food_rule_status"]
        if status.get("blocked_by") or not status["ok"]:
            disabled = "Food rule conflict"
        elif status.get("needs_review") or status.get("review") or status.get("insufficient"):
            warnings.append("Check food rules")
    return dict(
        id=offer["id"],
        store=offer["store"],
        label=store_label,
        address=offer["address"],
        name=name,
        brand=offer["brand"],
        variant=offer["variant"],
        size=offer["size"],
        sale=sale,
        multiplier=offer["count"],
        image=next(iter(offer["photos"].values()), ""),
        cents=cents,
        currency=offer["currency"],
        updated=offer["updated"],
        age=age,
        available=offer["available"],
        disabled=disabled,
        warnings=warnings,
        per=format_fraction(per) if per else "",
        per_number=float(per) if per else None,
        count=count,
        total=count * cents if count and cents else None,
    )


def _snapshot(user, before, body):
    ctx = {}
    data = shop.workspace(include_amounts=True, comparison=ctx)
    active, method = data["active"], data["method"]
    if active == "current":
        shop.hydrate_cart(data)
    rows = balance.cart_rows(data)
    # Allocate the whole list once, before selecting or filtering.
    balance.reconcile(rows, active)
    settings = shop.load_store_settings(include_credentials=False)
    enabled = settings["enabled_stores"]
    keys = body.get("store_keys", enabled)
    scoped = "store_keys" in body
    if scoped and (not valid_store_keys(keys) or not set(keys).issubset(settings["stores"])):
        raise ValueError("Choose one or more existing stores to compare.")
    stores = {k: settings["stores"].get(k, {}).get("label") or k for k in keys}
    record = ctx["lists"][active]
    now = datetime.now(timezone.utc)
    rules = food.load_food_rules(list_id=active)
    by_item = defaultdict(dict)
    by_id = {v["id"]: v for v in data["offers"]}
    for offer in data["offers"]:
        if offer["store"] in stores:
            for ingredient in offer["ingredients"]:
                by_item[balance.identity(ingredient)][offer["id"]] = offer
    items, targets = [], {}
    for native in rows:
        p = native["pantry"]
        name = p["name"]
        mapping = totals.purchase_mapping_for_item(name, before["state"])
        group = mapping["purchase_group_key"]
        choice = ctx["choices"].get("items", {}).get(group)
        choice = choice if isinstance(choice, dict) else {}
        selected = choice.get("selected_product")
        selected = selected if isinstance(selected, dict) else {}
        selected_id = choice.get("selected_product_id") or selected.get("id")
        retail = native.get("id")
        candidates = by_item[balance.identity(group)].copy()
        if retail:
            original = by_id.get(retail, native)
            for ingredient in original.get("ingredients", []):
                candidates.update(by_item[balance.identity(ingredient)])
        members = [data["rows"][i] for i in native["positions"]] if "positions" in native else [native]
        preferred = (
            native.get("store")
            or (
                before["state"].get(group, {}).get("store")
                if active == "current"
                else record.get("preferred_stores", {}).get(quantity_key(members[0], active))
            )
        ) or ""
        pinned = record.get("price_picks", {}).get(p["key"], {})
        current = retail or next(
            (
                k
                for k, v in candidates.items()
                if selected_id
                and v["candidate"] == selected_id
                and (not selected.get("store_key") or v["store"] == selected["store_key"])
            ),
            "",
        )
        if pinned and (
            pinned["store"] != preferred
            or any(pinned[k] != data[k] for k in ("location", "method"))
            or any(pinned[k] != p[k] for k in ("name", "unit", "amount"))
        ):
            pinned = {}
        if pinned and not retail:
            current = pinned["offer"]
        item = {
            k: p[k]
            for k in (
                "key",
                "name",
                "have",
                "need",
                "buy",
                "amount",
                "unit",
                "reserved",
                "filters",
                "purchased",
                "reason",
            )
        }
        item.update(
            section=native.get("section") or "Other",
            target=mapping["buy_as"],
            preferred=preferred,
            current=current,
            manual=bool(retail or choice.get("manual_override") or pinned and current == pinned["offer"]),
            retail=bool(retail),
            covered="enough" in p["filters"],
            members=[native["package_member"]]
            if native.get("package_member")
            else native.get("members", [native["name"]]),
            checked=bool(native.get("checked") or native.get("mixed")),
            sources=sorted({s["label"] for s in native.get("sources", []) if s.get("label")}),
        )
        quotes = []
        for uid, offer in candidates.items():
            quote = _quote(
                offer,
                ctx["raw"][uid],
                item,
                item["target"],
                now,
                rules,
                stores[offer["store"]],
                method,
                by_id.get(current),
            )
            if item["checked"]:
                quote["disabled"] = "Already checked"
            if retail and uid != retail:
                quote["disabled"] = "Different retail package"
            if (
                uid == current
                and pinned
                and pinned.get("amount") == p["amount"]
                and pinned.get("unit") == p["unit"]
            ):
                quote["saved_count"] = pinned["count"]
            quotes.append(quote)
        item["offers"] = sorted(
            quotes, key=lambda v: (bool(v["disabled"]), bool(v["warnings"]), v["total"] or math.inf, v["id"])
        )
        if p["key"] in targets:
            raise shop.Changed("Review duplicate items in the shopping list first.")
        targets[p["key"]] = members
        items.append(item)
    snapshot = dict(
        active=active,
        list_name=record["name"],
        method=method,
        location=data["location"],
        stores=[dict(key=k, label=v) for k, v in stores.items()],
        items=items,
    )
    if scoped:
        snapshot["scoped"] = True
        on = set(enabled)
        available = {v["store"] for r in items for v in r["offers"] if not v["disabled"]}
        for store in snapshot["stores"]:
            k = store["key"]
            store.update(enabled=k in on, available=k in available,
                         refreshable=bool(_link(settings["stores"][k].get("url"))))
    snapshot["version"] = shop.key(user, data["revision"], before["state"], snapshot)
    return snapshot, targets


def _review(snapshot, entries):
    if not isinstance(entries, list) or not entries or len(entries) > len(snapshot["items"]):
        raise ValueError("Choose shopping items to review.")
    available = {r["key"]: r for r in snapshot["items"]}
    lines = []
    temporary = {s["key"] for s in snapshot["stores"] if s.get("enabled") is False}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("key"), str):
            raise ValueError("Invalid price selection.")
        row = available.pop(entry["key"], None)
        offer = row and next((v for v in row["offers"] if v["id"] == entry.get("offer")), None)
        if not offer or offer["disabled"]:
            raise ValueError("Select a valid offer for each item only once.")
        count = entry.get("count")
        if type(count) is not int or not offer["count"] <= count <= MAX_PACKS:
            raise ValueError("Choose enough whole packages to cover the amount needed.")
        replace = row["manual"] and row["current"] != offer["id"]
        if (replace or offer["warnings"]) and entry.get("confirm") is not True:
            raise ValueError("Confirm the product and review any warnings first.")
        lines.append(
            dict(
                key=row["key"],
                name=row["name"],
                amount=row["amount"],
                unit=row["unit"],
                offer=offer["id"],
                product=offer["name"],
                size=offer["size"],
                store=offer["store"],
                label=offer["label"],
                count=count,
                currency=offer["currency"],
                cents=offer["cents"],
                warnings=offer["warnings"],
                total=count * offer["cents"],
                method=snapshot["method"],
                location=snapshot["location"],
                **({"temporary_store": True} if offer["store"] in temporary else {}),
            )
        )
    if len({line["currency"] for line in lines}) != 1:
        raise ValueError("Compare prices in one currency at a time.")
    return lines


def _apply(before, snapshot, targets, lines):
    after = deepcopy(before)
    doc = history._unproject(after["plans"])
    active = snapshot["active"]
    record = next((r for r in doc["lists"] if r["id"] == active), None)
    if record is None:
        if active != "current":
            raise shop.Changed("Reopen the shopping list.")
        record = dict(id=active, name=snapshot["list_name"], contributions=[], checked={})
        doc["lists"].append(record)
    assignments = {}
    for line in lines:
        for row in targets[line["key"]]:
            if row.get("id"):
                continue
            if active == "current":
                for member in row.get("members", [row["name"]]):
                    group = totals.purchase_mapping_for_item(member, after["state"])["purchase_group_key"]
                    if assignments.setdefault(group, line["store"]) != line["store"]:
                        raise ValueError("Choose the same store for items purchased together.")
                    after["state"].setdefault(group, {})["store"] = line["store"]
            else:
                record.setdefault("preferred_stores", {})[quantity_key(row, active)] = line["store"]
        record.setdefault("price_picks", {})[line["key"]] = line
    after["plans"] = history._project(doc)
    if before == after:
        raise ValueError("These choices are already saved.")
    g.shopping_selection_label = f"Choose prices · {len(lines)} selected"
    history._save_shopping(before, after)
    return dict(message=g.shopping_selection_label)


def _refresh(body, user):
    keys = body.get("keys")
    if (
        body.get("confirm") is not True
        or not isinstance(keys, list)
        or not keys
        or not all(isinstance(k, str) for k in keys)
    ):
        raise ValueError("Confirm which prices to refresh.")
    with history.lock("shopping"), meals.MEAL_PLAN_LOCK:
        initial, _ = _snapshot(user, history.read("shopping"), body)
        if body.get("version") != initial["version"] or body.get("list") != initial["active"]:
            raise shop.Changed("Reload the list before refreshing prices.")
        wanted = set(keys)
        chosen = [r for r in initial["items"] if r["key"] in wanted]
        if len(keys) != len(chosen) or not initial["stores"]:
            raise ValueError("Choose valid items and enable a store.")
        names = list(
            dict.fromkeys(
                r["name"] for r in chosen if not r["purchased"] and not r["checked"] and not r["covered"]
            )
        )
        if not names:
            raise ValueError("Select items you still need to buy.")
    lookup = [s["key"] for s in initial["stores"] if s.get("refreshable", True)]
    if not lookup:
        raise ValueError("No selected stores support a price lookup.")
    # No list locks during provider requests. Lookup alone never saves product picks.
    try:
        options = {"store_keys": lookup} if initial.get("scoped") else {}
        result = products.grab_best_products(items=names, comparison_only=True, **options)
    except Exception as exc:
        raise ValueError("Could not refresh prices. Saved offers are unchanged.") from exc
    enabled = set(lookup)
    updated = 0
    with history.lock("shopping"), meals.MEAL_PLAN_LOCK:
        latest, _ = _snapshot(user, history.read("shopping"), body)
        if latest["version"] != initial["version"]:
            raise shop.Changed("Shopping details changed during the lookup. Reload the list.")
        state = products.load_product_choices()
        for record in result.get("results", []):
            key = record.get("item_key")
            if not key:
                continue
            stamp = record.get("updated_at")
            quotes = {}
            for raw in shop.candidates(record):
                if (
                    not isinstance(raw, dict)
                    or not raw.get("product_name")
                    or raw.get("store_key") not in enabled
                    or raw.get("source") == "search-page-fallback"
                    or raw.get("rejected")
                    or raw.get("viable") is False
                    or not shop.money(raw.get("price"))
                    and raw.get("available") is not False
                ):
                    continue
                identity = raw["store_key"], raw.get("id") or shop.key(raw)
                quotes.setdefault(
                    identity,
                    dict(
                        raw,
                        updated_at=raw.get("updated_at") or stamp,
                        home_address=raw.get("home_address") or record.get("home_address"),
                    ),
                )
            if not quotes:
                continue
            choice = state["items"].setdefault(key, dict(item_key=key, ingredient=record.get("ingredient")))
            stores = {k[0] for k in quotes}
            kept = [v for v in choice.get("comparison_offers", []) if v.get("store_key") not in stores]
            choice["comparison_offers"] = [*quotes.values(), *kept]
            updated += 1
        if updated:
            products.save_product_choices(state)
    return dict(
        message=f"Updated {updated} of {len(names)} searches. Unmatched items retain their saved prices."
    )


def execute(body, user):
    if body["action"] not in ("price_index", "price_refresh", "price_review", "price_apply"):
        raise ValueError("Choose a valid price action.")
    if body["action"] == "price_refresh":
        return _refresh(body, user)
    with history.lock("shopping"), meals.MEAL_PLAN_LOCK:
        before = history.read("shopping")
        snapshot, targets = _snapshot(user, before, body)
        if body["action"] == "price_index":
            return snapshot
        if body.get("list") != snapshot["active"] or body.get("version") != snapshot["version"]:
            raise shop.Changed("Shopping items, stock or prices changed. Reload and review again.")
        lines = _review(snapshot, body.get("entries"))
        signer = URLSafeTimedSerializer(current_app.secret_key, salt="shopping-price-review")
        fingerprint = shop.key(user, snapshot["version"], lines)
        if body["action"] == "price_review":
            return dict(lines=lines, token=signer.dumps(fingerprint), total=sum(l["total"] for l in lines))
        try:
            if (
                not isinstance(body.get("token"), str)
                or signer.loads(body["token"], max_age=600) != fingerprint
            ):
                raise BadSignature("Review changed")
        except BadSignature:
            raise shop.Changed("Review the selected prices again before saving.") from None
        return _apply(before, snapshot, targets, lines)


def attach_picks(data, rows, ctx):
    """Only display a saved choice while its price, store and demand still match."""
    active = data["active"]
    record = ctx["lists"][active]
    picks = record.get("price_picks")
    if not picks:
        return
    offers = {v["id"]: v for v in data["offers"]}
    settings = shop.load_store_settings(include_credentials=False)
    enabled = set(settings["enabled_stores"])
    state = products.load_item_state() if active == "current" else {}
    rules = food.load_food_rules(list_id=active)
    now = datetime.now(timezone.utc)
    for row in rows:
        p = row["pantry"]
        pick = picks.get(p["key"])
        if not pick or p["purchased"] or row.get("checked") or row.get("mixed"):
            continue
        v = offers.get(pick["offer"])
        if (
            not v
            or v["disabled"]
            or v["store"] not in (settings["stores"] if pick.get("temporary_store") else enabled)
            or any(pick[k] != p[k] for k in ("amount", "unit", "name"))
            or any(pick[k] != data[k] for k in ("method", "location"))
        ):
            continue
        purchase = totals.purchase_mapping_for_item(p["name"], state)
        store = row.get("store") or state.get(purchase["purchase_group_key"], {}).get("store")
        if store != pick["store"]:
            continue
        quote = _quote(
            v,
            ctx["raw"][v["id"]],
            dict(p, covered="enough" in p["filters"]),
            purchase["buy_as"],
            now,
            rules,
            pick["label"],
            data["method"],
            v,
        )
        if (
            quote["disabled"]
            or quote["cents"] != pick["cents"]
            or quote["count"] > pick["count"]
            or set(quote["warnings"]) - set(pick.get("warnings", []))
        ):
            continue
        p.update(pick=pick, packages=pick["count"], per_package=quote["per"])
