"""Opt-in, account-local restaurant checks shared by every association of a menu."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from threading import Thread
import time
import uuid

from . import cookbook_service as books, menu_store_service as store, menu_version_service as history
from . import menu_monitor_source as source, menu_monitor_changes as changes, menu_comparison_service as compare
from .durable_document_runtime_service import atomic_write_json
from .file_lock_service import process_lock, workspace_write_lock
from .storage_service import active_user_id, workspace_data_root

PERIODS = {"manual":0, "daily":1, "weekly":7, "monthly":30}
CHANNELS = ("restaurant","pickup","delivery")
TOPIC = "menu_updates"


def _path():
    return workspace_data_root() / "menu_monitors.json"


def _lock():
    return process_lock(_path().parent / ".locks" / "menu-monitors.guard", timeout_seconds=8)


def load():
    path = _path()
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def discard(key):
    with _lock():
        records = load()
        if records.pop(key,None):
            atomic_write_json(_path(),records)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _next(record, stamp):
    days = PERIODS[record["frequency"]]
    return (stamp + timedelta(days=days)).isoformat() if days and record["enabled"] else ""


def _defaults(detail):
    menu, restaurant = detail["menu"], detail.get("restaurant") or {}
    urls = []
    for candidate in [menu.get("source_url"), restaurant.get("source_menu_url"),
                      restaurant.get("restaurant_website_url"), restaurant.get("website_url"),
                      restaurant.get("menu_order_url")]:
        try:
            url = source.address(candidate)
        except ValueError:
            continue
        if url not in urls:
            urls.append(url)
    return dict(url=next(iter(urls),""),channel="restaurant",frequency="weekly",enabled=False,
                mode="all",topics=list(changes.GROUPS),favorites=[]), urls


def _token(detail, record):
    return history._digest([history._fingerprint(detail),record.get("revision")])


def _log(r, message, at):
    r["history"] = [dict(at=at, message=message)] + r.get("history",[])[:59]


def _revision(records, key, record):
    record["revision"] = uuid.uuid4().hex
    records[key] = record
    atomic_write_json(_path(), records)


def _describe(counts):
    labels = dict(added="added",removed="removed",prices="price change",hours="service change",details="dish edit")
    return " · ".join(f"{counts[k]} {name}" + ("s" if counts[k]!=1 and k not in ("added","removed") else "")
                      for k,name in labels.items() if counts.get(k))


def summary(record):
    if not record:
        return {}
    return dict(enabled=record["enabled"], frequency=record["frequency"],checked=record.get("checked",""),
                next=record.get("next",""),count=sum(record.get("counts",{}).values()),
                counts=record.get("counts",{}),issue=bool(record.get("error") or record.get("warnings")),
                checking=record.get("busy","") > now().isoformat(),channel=record["channel"])


def _compare(detail,r):
    if not r.get("page"):
        return [],[],[]
    found,warnings,stats = changes.difference(detail,r["page"])
    ignore = set(r.get("ignored",[]))
    return [c for c in found if c["id"] not in ignore],warnings,stats


def _project(key,detail,r):
    defaults, urls = _defaults(detail)
    pending,warnings,stats = _compare(detail,r)
    page = r.get("page",{})
    meta = summary(r)
    names = {v["name"] for v in compare.dishes(detail) if v["name"]}
    names.update(i["item_name"] for s in page.get("sections",[]) for i in s["items"])
    return dict(key=key, name=detail["menu"].get("menu_title") or "Menu",token=_token(detail,r),
                dishes=sorted(names,key=str.casefold), watched=r.get("watched",[]),
                settings={k:r.get(k,v) for k,v in defaults.items()}, sources=urls, status=meta,
                warnings=warnings,error=r.get("error",""),history=r.get("history",[]),
                changes=pending, stats=stats, prices=r.get("prices",[]), ignored=len(r.get("ignored",[])),
                method=page.get("method",""), resolved=page.get("url",""), lastSuccess=r.get("success",""),
                copyOnly=bool(key.startswith("cookbook:") or detail["menu"].get("studio")),
                snooze=r.get("snooze",""))


def _sync(r, pending, warnings, stamp, *, remind=False):
    previous = set(r.get("signals",[]))
    counts = Counter(c["group"] for c in pending)
    r.update(counts=dict(counts),warnings=warnings)
    allowed = set(r["topics"]) if r["mode"]=="selected" else set(changes.GROUPS)
    if r["mode"]=="favorites":
        allowed = {"issues"}
    relevant = [c for c in pending if c["group"] in allowed]
    r["alert_counts"] = dict(Counter(c["group"] for c in relevant))
    signals = {c["id"] for c in relevant}
    signals.update(r.get("watched",[]))
    if "issues" in allowed:
        signals.update(warnings)
        if r.get("error"):
            signals.add(r["error"])
    if not signals:
        r.pop("notice",None)
        r.pop("snooze",None)
    elif remind or signals - previous:
        r["notice"] = dict(id=uuid.uuid4().hex,at=stamp.isoformat())
        r.pop("snooze",None)
    r["signals"] = sorted(signals)


def _configure(data, r, stamp):
    settings = data.get("settings")
    if not isinstance(settings,dict):
        raise ValueError("Choose monitoring settings.")
    url = source.address(settings.get("url",""))
    channel, frequency, mode = (settings.get(k) for k in ("channel","frequency","mode"))
    topics = settings.get("topics")
    favorites = settings.get("favorites",[])
    if (not isinstance(favorites,list) or len(favorites)>100 or (mode=="favorites" and not favorites)
            or any(not isinstance(name,str) or not name.strip() or len(name)>200 for name in favorites)):
        raise ValueError("Choose between 1 and 100 dishes for favorite alerts.")
    if (channel not in CHANNELS or not isinstance(frequency,str) or frequency not in PERIODS
            or mode not in ("all","selected","favorites","digest") or not isinstance(topics,list)
            or any(t not in changes.GROUPS for t in topics) or (mode=="selected" and not topics)):
        raise ValueError("Choose a frequency, source type and at least one alert category.")
    if r and (url!=r["url"] or channel!=r["channel"]):
        if data.get("reset") is not True:
            raise ValueError("Confirm changing the source. This resets the website comparison and price history.")
        r.clear()
    changed = not r or not r["enabled"] or r["frequency"]!=frequency
    if favorites!=r.get("favorites",[]):
        r.pop("watched",None)
        r["availability"] = {name:v for name,v in r.get("availability",{}).items() if name in favorites}
    r.update(url=url, channel=channel,frequency=frequency,mode=mode,topics=topics,enabled=True,favorites=favorites)
    if changed:
        r["next"] = (stamp.isoformat() if not r.get("checked") else _next(r,stamp)) if PERIODS[frequency] else ""
    _log(r,"Monitoring saved · "+frequency, stamp.isoformat())


def _favorites(r, detail, pending, warnings, at):
    """Use the last verified listing, even if the personal copy kept a different price."""
    r["watched"] = []
    if not r.get("favorites") or not r["page"]["sections"]:
        return
    listed = defaultdict(list)
    for item in compare.dishes(r["page"]):
        listed[item["key"]].append(item["price"])
    baseline = {v["key"]:v["price"] for v in compare.dishes(detail)}
    previous = r.setdefault("availability",{})
    alerts = []
    for name in r["favorites"]:
        key = compare.fold(name)
        prices = listed[key]
        if len(prices)>1:
            continue
        before = previous.get(name,baseline.get(key))
        if not prices:
            if not any(c["kind"]=="removed" and compare.fold(c["name"])==key for c in pending):
                continue
            if before is not None:
                alerts.append(name+" is no longer listed")
            previous[name] = None
        else:
            price = prices[0]
            if name in previous and before is None:
                alerts.append(name+" is back on the menu")
            elif before and price and compare._price(before,price)[0]=="decrease":
                alerts.append(name+" dropped from "+before+" to "+price)
            previous[name] = price or before or ""
    r["watched"] = alerts
    for item in alerts:
        _log(r,item,at)


def _record_prices(r, pending, stamp):
    # Record a move only when the website value changes, even when a local edit was kept.
    page = r["page"]
    if not page["sections"]:
        return
    current = {(v["group"],v["key"]):v for v in compare.dishes(page) if v["price"]}
    previous = r.get("last_prices",{})
    observed = {}
    entries = []
    for (group,key),row in current.items():
        uid = history._digest([group,key])[:20]
        value = row["price"]
        old = previous.get(uid)
        if not previous:
            old = next((c["before"] for c in pending if c["kind"] in changes.PRICES and c["name"]==row["name"]
                        and c["categories"][1]==row["category"]), None)
        if old and compare._price(old,value)[0]:
            entries.append(dict(at=stamp,name=row["name"],section=row["category"],before=old,after=value,
                                percent=compare._price(old,value)[1]))
        observed[uid] = value
    r["last_prices"] = observed
    r["prices"] = (entries+r.get("prices",[]))[:500]


def _check(key, r, app_logger=None):
    # No workspace lock is held during network I/O. A save, pause, or delete invalidates this lease.
    try:
        page = source.fetch(r["url"], r.get("page"))
        error = ""
    except source.Unavailable as exc:
        error = str(exc)
    except Exception:
        if app_logger:
            app_logger.exception("Restaurant menu read failed")
        error = "Could not read this menu. Verify that the page is public and try again."
    with _lock():
        records = load()
        current = records.get(key)
        if not current or current["revision"] != r["revision"]:
            raise history.Changed("Monitoring settings changed. Reopen this menu.")
        try:
            detail = changes.detail_for(key,store.load_menu_store())
        except LookupError:
            del records[key]
            atomic_write_json(_path(),records)
            raise
        stamp = now()
        at = stamp.isoformat()
        r.update(checked=at, next=_next(r,stamp),error=error)
        r.pop("busy",None)
        if not error:
            r.update(page=page,success=at)
            all_rows,warnings,_ = changes.difference(detail,page)
            found = {c["id"] for c in all_rows}
            r["ignored"] = [i for i in r.get("ignored",[]) if i in found]
            pending = [c for c in all_rows if c["id"] not in r["ignored"]]
            _record_prices(r, all_rows, at)
            _favorites(r,detail,all_rows,warnings,at)
            message = _describe(Counter(c["group"] for c in pending)) or ("Needs review" if warnings else "No new changes")
            _log(r,page["method"]+" · "+message, at)
        else:
            pending,warnings,_ = _compare(detail,r)
            _log(r,error,at)
        _sync(r,pending,warnings,stamp)
        r["name"] = detail["menu"].get("menu_title") or "Menu"
        _revision(records,key,r)
        return _project(key,detail,r)


def _claim(records, key, r, stamp):
    if r.get("busy","") > stamp.isoformat():
        raise history.Changed("A website check is already running.")
    if r.get("checked") and (stamp-datetime.fromisoformat(r["checked"])).total_seconds()<60:
        raise ValueError("This menu was just checked. Please wait a minute before checking again.")
    r["busy"] = (stamp+timedelta(minutes=3)).isoformat()
    _revision(records,key,r)


def manage(data):
    if not isinstance(data,dict) or not isinstance(data.get("key"),str):
        raise ValueError("Choose a menu.")
    key, action = data["key"], data.get("action","get")
    if action=="get":
        return _project(key,changes.detail_for(key,store.load_menu_store()),load().get(key,{}))
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK, _lock():
        payload = store.load_menu_store()
        detail = changes.detail_for(key,payload)
        records = load()
        r = records.get(key,{})
        stamp = now()
        at = stamp.isoformat()
        from_bell = (action in ("snooze","dismiss") and r.get("notice") and
                     data.get("notice")==r["notice"]["id"] and r.get("enabled"))
        if not from_bell and data.get("token") != _token(detail,r):
            raise history.Changed("Your menu or website results changed. Reopen the review before continuing.")
        if action=="save":
            _configure(data,r,stamp)
        elif not r:
            raise ValueError("Save a menu source first.")
        elif action=="pause":
            r.update(enabled=False,next="")
            r.pop("busy",None)
            _log(r,"Monitoring paused",at)
        elif action=="forget":
            del records[key]
            atomic_write_json(_path(),records)
            return _project(key,detail,{})
        elif action=="check":
            if not r["enabled"]:
                raise ValueError("Resume monitoring before checking.")
            _claim(records,key,r,stamp)
        elif action=="snooze":
            r["snooze"] = (stamp+timedelta(days=1)).isoformat()
            r["notice"] = dict(id=uuid.uuid4().hex,at=r["snooze"])
        elif action=="dismiss":
            r.pop("notice",None)
            r.pop("snooze",None)
        elif action=="reset":
            r["ignored"] = []
        elif action in ("ignore","apply","copy"):
            pending,_,_ = _compare(detail,r)
            ids = data.get("ids")
            if (not isinstance(ids,list) or not ids or not all(isinstance(i,str) for i in ids)
                    or not set(ids) <= {c["id"] for c in pending}):
                raise ValueError("Select current website changes to review.")
            if action!="ignore":
                if r.get("error") or data.get("confirmed") is not True:
                    raise ValueError("Confirm the changes after a successful check.")
                if any(c["id"] in ids and c["kind"]=="review" for c in pending) and data.get("matched") is not True:
                    raise ValueError("Confirm the uncertain dish matches first.")
                saved = changes.publish(key,payload,detail,r["page"],pending,set(ids),action=="copy",
                                        store.clean_text(data.get("name"))[:80])
                if action=="apply":
                    detail = changes.detail_for(key,payload)
                _log(r,("Saved a copy" if saved["copy"] else "Updated menu")+f" · {len(ids)} selected",at)
            else:
                _log(r,f"Kept local values · {len(ids)} ignored",at)
            if action!="apply":
                r["ignored"] = sorted(set(r.get("ignored",[])) | set(ids))
        else:
            raise ValueError("Unknown monitoring action.")
        if from_bell:
            if r.get("busy","")>at:
                raise history.Changed("A website check is still running. Try again when it finishes.")
            _revision(records,key,r)
            return dict(ok=True)
        if action!="check":
            r.pop("busy",None)
            if action=="copy" and key.startswith("cookbook:"):
                # Saving the first real imported menu replaces its cookbook-only card.
                del records[key]
                key = saved["id"]
                detail = changes.detail_for(key,payload)
                r["ignored"] = [value for value in r.get("ignored",[]) if value not in ids]
            pending,warnings,_ = _compare(detail,r)
            _sync(r,pending,warnings,stamp)
            _revision(records,key,r)
            result = _project(key,detail,r)
            if action in ("apply","copy"):
                result["saved"] = saved
            return result
    return _check(key,r)


def events(uid):
    if not uid or active_user_id()!=uid:
        return
    stamp = now()
    digests = defaultdict(list)
    for key,r in load().items():
        notice = r.get("notice")
        if not notice or not r["enabled"] or r.get("snooze","")>stamp.isoformat():
            continue
        if r["mode"]=="digest":
            day = notice["at"][:10]
            if day < stamp.date().isoformat():
                digests[day].append((key,r))
            continue
        summary_text = " · ".join(filter(None,[*r.get("watched",[])[:3],_describe(r.get("alert_counts",{}))]))
        issues = r["mode"]!="selected" or "issues" in r["topics"]
        issue = (r.get("error") or ("Check incomplete results" if r.get("warnings") else "")) if issues else ""
        yield dict(id=notice["id"],category="menu",topic=TOPIC,view="mine", menu=key,reference="Review menu",
                   title=r["name"]+" · "+("Website check" if issue else "Menu changes found"),
                   subject=" · ".join(filter(None,[summary_text,issue])),created_at=notice["at"])
    for day,rows in digests.items():
        yield dict(id=history._digest([uid,day,"menu digest"])[:32],category="menu",topic=TOPIC,view="mine",
                   menu="",reference="Review menus",title="Daily menu digest · "+day,
                   subject=", ".join(r["name"] for _,r in rows)[:220],
                   created_at=max(r["notice"]["at"] for _,r in rows))


def run_due(app):
    from .budget_push import account_context
    from . import user_account_service as accounts
    for user in accounts.load_users().get("users",[]):
        uid = user.get("user_id")
        if not uid or not accounts.account_can_sign_in(user):
            continue
        with account_context(app,uid) as viewer:
            if not viewer or not _path().exists():
                continue
            for key in load():
                try:
                    with _lock():
                        records = load()
                        r = records.get(key)
                        stamp = now()
                        if (not r or not r.get("enabled") or not r.get("next") or r["next"]>stamp.isoformat()
                                or r.get("busy","")>stamp.isoformat()):
                            continue
                        try:
                            changes.detail_for(key,store.load_menu_store())
                        except LookupError:
                            del records[key]
                            atomic_write_json(_path(),records)
                            continue
                        _claim(records,key,r,stamp)
                    _check(key,r,app.logger)
                except (history.Changed,LookupError):
                    continue
                except Exception:
                    app.logger.exception("Could not finish a scheduled menu check")


def start_monitor(app):
    def loop():
        while True:
            try:
                run_due(app)
            except Exception:
                app.logger.exception("Could not check menu monitoring schedules")
            time.sleep(300)
    Thread(target=loop,name="restaurant-menu-monitor",daemon=True).start()
