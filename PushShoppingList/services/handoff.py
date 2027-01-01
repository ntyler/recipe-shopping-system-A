"""Shopping handoff state machine. Only the owner can create, approve or post purchases."""
import io
import re
import secrets

from flask import current_app, session

from . import food_rules_service, handoff_store as store, pantry_transactions
from . import shopping_totals, shopping_workspace, user_account_service as accounts
from .handoff_store import TripError


def text(value, size=160, required=False):
    if not isinstance(value, str) or len(value) > size or (required and not value.strip()):
        raise TripError("Check the length and contents of the fields.")
    return value.strip()


def preview(list_id):
    context = dict(list=text(list_id, 160, True), trip_preview=True)
    info = pantry_transactions.execute(dict(action="review", context=context))
    rows = []
    for line in info["lines"]:
        if line["purchased"] or line["amount"] == "0" and not line["checked"]:
            continue
        amount = line["amount"] or line["required"]
        unit = line["unit"] or "each"
        unit = shopping_totals._SHORT.get(unit) or unit
        rows.append(dict(id=str(len(rows)), key=line["key"], name=line["name"],
                         amount=amount, unit=unit, qty=line["buy"] or line["need"],
                         section=line["section"] or "Other", checked=bool(line["checked"]),
                         members=line["members"]))
    if not rows:
        raise TripError("No outstanding items. Add groceries or review pantry coverage first.")
    rules = food_rules_service.load_food_rules(list_id=list_id)
    return dict(list=list_id, title=info["title"], rows=rows, rules=rules,
                fingerprint=shopping_workspace.key(rows, rules, info["title"]))


def start(owner, body):
    data = preview(body.get("list"))
    if body.get("fingerprint") != data.pop("fingerprint"):
        raise TripError("Your list or rules changed. Reopen Send to shopper.", 409)
    checks = body.get("checks", [])
    if not isinstance(checks, list) or len(checks) > len(data["rows"]):
        raise TripError("Invalid selection.")
    if data["list"] == "current":
        for line in data["rows"]:
            if line["id"] in checks:
                line["checked"] = True
    data.update(shopper=text(body.get("shopper", ""), 40) or "Shopper",
                ai=body.get("ai") is True, note=text(body.get("note", ""), 240))
    with store.connection(True) as db:
        return store.create(db, owner, data)


def public(trip, owner=False):
    result = {k: v for k, v in trip.items() if k not in
              ("owner", "rules", "photos", "rows", "list", "reads", "reading", "id")}
    result["labels"] = [x["label"] for rules in trip["rules"].values() for x in rules]
    result["rows"] = [{k: v for k, v in row.items() if k not in ("key", "members")} for row in trip["rows"]]
    if owner:
        result.update(id=trip["id"], list=trip["list"])
    return result


def event(trip, kind, label, **fields):
    trip["events"].insert(0, dict(time=store.now(), kind=kind, label=label, **fields))


def row_for(trip, body):
    for row in trip["rows"]:
        if row["id"] == body.get("row"):
            return row
    raise TripError("Choose an item on this list.")


def change(db, trip, body, owner, photos=None):
    action = body.get("action")
    if owner and action == "revoke":
        store.delete(db, trip["id"])
        return
    if trip["state"] != "active":
        raise TripError("The shopper has finished.", 409)
    if action == "message":
        if len(trip["messages"]) >= 150:
            raise TripError("The message limit for this trip has been reached.")
        trip["messages"].append(dict(time=store.now(), owner=owner,
                                     text=text(body.get("text"), 500, True)))
        return
    if action == "open" and not owner:
        if not trip.get("opened"):
            trip["opened"] = store.now()
            event(trip, "open", "Opened the list")
        return
    if action == "finish" and not owner:
        if trip.get("reading", 0) > store.now():
            raise TripError("Wait for the current label scan to finish.", 409)
        if trip["rev"] != body.get("rev"):
            raise TripError("Something changed. Check the latest list and try again.", 409)
        if any(r.get("pending") for r in trip["rows"]):
            raise TripError("Resolve or withdraw pending substitutions first.")
        trip.update(state="finished", finished=store.now())
        event(trip, "finish", "Finished shopping")
        return
    row = row_for(trip, body)
    name = row["name"]
    replacement = row.get("pending")
    if owner:
        if action not in ("approve", "skip", "decline") or not replacement or replacement["id"] != body.get("request"):
            raise TripError("This request is no longer available.", 409)
        if action == "approve":
            row.update(original=name, replacement=replacement, name=replacement["name"],
                       amount=replacement["amount"], unit=replacement["unit"],
                       qty=replacement["amount"]+" "+replacement["unit"], checked=False,
                       scan=replacement.get("scan"), skipped=False)
        if action == "skip":
            row["skipped"] = True
        row["decision"] = action
        del row["pending"]
        event(trip, action, {"approve": "Approved ", "decline": "Declined ", "skip": "Skipped "}[action]
              + (name if action == "skip" else replacement["name"]), row=row["id"])
        return
    if body.get("name") != name:
        raise TripError("The item changed. Check the list again.", 409)
    if row.get("scanning", 0) > store.now():
        raise TripError("Wait for the current label scan to finish.", 409)
    if action == "withdraw" and replacement:
        del row["pending"]
        event(trip, "withdraw", "Withdrew request for "+name)
        return
    if replacement:
        raise TripError("Waiting for a decision. Withdraw this request to continue.", 409)
    if action in ("check", "skip"):
        if type(body.get("value")) is not bool:
            raise TripError("Choose a valid checkmark.")
        skip = action == "skip" and body["value"]
        checked = action == "check" and body["value"]
        if checked and row.get("scan") and row["scan"]["status"] == "conflict":
            raise TripError("That label conflicts with a rule. Scan a different package or ask for a replacement.")
        row.update(checked=checked, skipped=skip)
        if not skip and row.get("decision") == "skip":
            row.pop("decision")
        event(trip, "check" if checked else "skip" if skip else "undo",
              ("Added " if checked else "Unavailable · " if skip else "Reopened ")+name)
    elif action == "substitute":
        if row["checked"]:
            raise TripError("Uncheck the item before requesting a replacement.")
        from . import pantry_balance
        amount = text(body.get("amount"), 25, True)
        pantry_balance.number(amount)
        suggestion = dict(id=secrets.token_hex(8), name=text(body.get("product"), 100, True),
                          amount=amount, unit=text(body.get("unit"), 32, True),
                          note=text(body.get("note", ""), 300), time=store.now())
        if photos:
            suggestion["photo"] = store.attach(db, trip, photos)[0]
        if body.get("scan"):
            scan = next((s for s in trip["scans"] if s["id"] == body["scan"] and s["row"] == row["id"]), None)
            if not scan or scan["status"] == "conflict":
                raise TripError("Check the proposed product again.")
            suggestion["scan"] = scan
        row.update(pending=suggestion, decision="", skipped=False)
        event(trip, "request", "Requested a substitute for "+name)
    else:
        raise TripError("Unknown shopping action.")


def in_owner_context(owner, callback):
    # Isolate the existing account-scoped scanner from the link visitor's cookies.
    # Never mutate the visitor's session or dispatch a web request as the owner.
    app = current_app._get_current_object()
    with app.app_context(), app.test_request_context("/"):
        if not accounts.account_can_sign_in(accounts.find_user_by_id(owner)):
            raise TripError("This shopper link is no longer active.", 410)
        session["user_id"] = owner
        return callback()


def normalized_photos(files):
    from .food_label_scanner import _normalize
    from PIL import Image
    if len(files) > 4:
        raise TripError("Choose up to four photos for one product.")
    blobs = []
    for file in files:
        with Image.open(io.BytesIO(_normalize(file, 0))) as image:
            image.thumbnail((1440, 1440))
            output = io.BytesIO()
            image.save(output, "JPEG", quality=86)
            blobs.append(output.getvalue())
    if sum(map(len, blobs)) > 5*1024*1024:
        raise TripError("Retake the label photos closer to the package.")
    return blobs


def read_photos(blobs):
    from . import entitlement_service, food_question_jobs
    entitlement_service.enforce(entitlement_service.current_policy(), ai=True, scans=1)
    data, _ = food_question_jobs.generate("label", {"photos": list(range(len(blobs)))}, trip_photos=blobs)
    return data["label"]


def assess(rules, label):
    from . import food_label_scanner, product_food_checks
    class Anonymous:
        @staticmethod
        def names(_):
            return ""
    # Matching uses the same ingredient relationships as the recipe scanner.
    context = {k: [dict(rule, people=[]) for rule in rules.get(k, [])]
               for k in product_food_checks.CATEGORIES}
    for finding in label["findings"]:
        finding["accepted"] = True
    report = food_label_scanner.checks(label, (Anonymous(), context, ""))
    notes, concerns, cautions = [], [], []
    for check in report["checks"]:
        hits = check["matches"]
        detail = ", ".join(dict.fromkeys(label["findings"][hit["index"]]["value"] for hit in hits))
        category, title = check["category"], check["label"]
        if hits and category == "avoid":
            concerns.append(title+" · "+detail)
        elif category == "require" and not hits:
            cautions.append(title+" · not confirmed")
        elif category == "review" and hits:
            cautions.append(title+" · "+detail)
        elif check["status"] == "Unknown" and category != "prefer":
            cautions.append(title+" · check label")
        elif hits:
            notes.append(title+" · "+detail)
    if not report["checks"]:
        cautions.append("No food rules on this list.")
    if label["quality"] != "complete" or not label["findings"]:
        cautions.insert(0, "Incomplete label. Take another photo or verify manually.")
    return ("conflict" if concerns else "review" if cautions else "match",
            (concerns+cautions+notes)[:20])


def scan(uid, body, files):
    ai = body.get("ai") is True
    with store.connection(True) as db:
        trip = store.load(db, uid)
        row = row_for(trip, body)
        if row["name"] != body.get("name") or row.get("pending"):
            raise TripError("Refresh the list before scanning.", 409)
        if len(trip["scans"]) >= 60:
            raise TripError("This trip has reached its scan limit.")
        if len(trip["photos"]) + len(files) > 75:
            raise TripError("This trip has reached its photo limit. Review the label manually.")
        if ai and (not trip["ai"] or body.get("consent") is not True or not files):
            raise TripError("AI photo reading requires permission and a photo.", 403)
        if trip.get("reading", 0) > store.now():
            raise TripError("A label is already being read.", 409)
        if ai:
            if trip["reads"] >= 12:
                raise TripError("AI readings used up for this trip. Review manually.")
            store.limit(db, trip["owner"], "ai", 48, store.DAY)
            trip["reads"] += 1
        trip["reading"] = store.now()+150
        row["scanning"] = trip["reading"]
        store.save(db, trip)
    # Release the database lock while decoding or waiting for the provider.
    try:
        photos = normalized_photos(files)
        def evaluate():
            if ai:
                label = read_photos(photos)
            else:
                raw = text(body.get("ingredients"), 3000, True)
                findings = [dict(kind="ingredient", value=term.strip(), photo=1)
                            for term in re.split(r"[,;\n]", raw) if term.strip()]
                label = dict(quality="complete" if body.get("complete") is True else "partial",
                             findings=findings, panels=[dict(text=raw)])
            status, notes = assess(trip["rules"], label)
            return dict(id=secrets.token_hex(8), time=store.now(), row=row["id"], name=row["name"],
                        ai=ai, status=status, details=notes, product=label.get("name") or "",
                        text="\n".join(panel["text"] for panel in label["panels"])[:4500])
        result = in_owner_context(trip["owner"], evaluate)
    except Exception as exc:
        with store.connection(True) as db:
            latest = store.load(db, uid)
            line = row_for(latest, body)
            if line.get("scanning") == latest.get("reading") == trip["reading"]:
                line.pop("scanning", None)
                latest.pop("reading", None)
                store.save(db, latest)
        if isinstance(exc, (TripError, ValueError)) and not ai:
            raise
        raise TripError("Couldn’t read the label. Try clearer photos or review manually.", 422) from exc
    with store.connection(True) as db:
        latest = store.load(db, uid)
        active = row_for(latest, body)
        if (active.get("scanning") != trip["reading"] or latest.get("reading") != trip["reading"]
                or active["name"] != row["name"]):
            raise TripError("This product changed. Check the list before retrying.", 409)
        active.pop("scanning", None)
        latest.pop("reading", None)
        result["photos"] = store.attach(db, latest, photos)
        latest["scans"].insert(0, result)
        if not body.get("alternative"):
            active["scan"] = result
            if result["status"] == "conflict" and active["checked"]:
                active["checked"] = False
                event(latest, "undo", "Reopened "+active["name"]+" after a rule conflict")
        event(latest, "scan", "Checked "+row["name"], scan=result["id"])
        store.save(db, latest)
        return latest, result["id"]


def confirm(trip, body):
    """Apply only explicitly reviewed purchases, using inventory's retry-safe ledger."""
    if trip["state"] != "finished":
        raise TripError("Wait until shopping is complete.", 409)
    selected = body.get("entries")
    if not isinstance(selected, list) or not selected or len(selected) > len(trip["rows"]):
        raise TripError("Select purchases to add.")
    entries, replacements = [], {}
    for values in selected:
        if not isinstance(values, dict):
            raise TripError("Check your purchases.")
        row = row_for(trip, values)
        if not row["checked"]:
            raise TripError("Only checked items can be added.")
        key = row["key"]
        entries.append(dict(key=key, amount=text(values.get("amount"), 32, True),
                            unit=text(values.get("unit"), 40, True)))
        if row.get("replacement"):
            replacements[key] = row["name"]
    context = dict(list=trip["list"], selected=[e["key"] for e in entries])
    preview = pantry_transactions.execute(dict(action="review", context=context))
    pantry_transactions.execute(dict(action="purchase", operation=trip["id"], entries=entries,
                                     context=context, revision=preview["revision"]),
                                trip_replacements=replacements)
