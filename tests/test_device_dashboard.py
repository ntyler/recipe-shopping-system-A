"""Device directory regressions. All writes, guest data and identities use temporary storage."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import pytest

from PushShoppingList.services import device_status_service as devices
from PushShoppingList.services import guest_session_service as guests
from PushShoppingList.services import user_account_service as accounts
from test_admin_support_service import configure_admin_support, configure_device_status, target_user
from test_ingredient_image_lightbox import run_browser
from test_model_navigation import nav_app


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    configure_admin_support(monkeypatch, tmp_path)
    configure_device_status(monkeypatch, tmp_path)
    accounts.save_users({"users": [target_user(), dict(target_user(), user_id="second", email="two@example.com")]})
    guests.save_guest_sessions({"guest_sessions": []})


def test_first_seen_survives_repeated_reports_rotation_and_login(isolated, monkeypatch):
    monkeypatch.setattr(devices, "DEVICE_STATUS_MAX_EVENTS", 2)
    first = "2026-04-15T10:00:00Z"
    monkeypatch.setattr(devices, "now_iso", lambda: first)
    devices.record_device_status_event({"device_id": "desktop", "first_seen_at": "1990-01-01T00:00:00Z"},
                                       session_user_id="customer")
    monkeypatch.setattr(devices, "now_iso", lambda: "2026-04-16T10:00:00Z")
    for _ in range(4):
        devices.record_device_status_event({"device_id": "desktop"}, session_user_id="customer")
    log = devices.load_device_status_events(user_id="customer")
    assert len(log) == 2 and all(row["first_seen_at"] == first for row in log)
    monkeypatch.setattr(devices, "now_iso", lambda: "2026-04-16T11:00:00Z")
    devices.record_device_status_event({"device_id": "desktop"}, session_user_id="second")
    devices._file_summary.cache_clear()
    row, = devices.device_status_summary()
    assert row["first_seen_at"] == first and not row["first_seen_inferred"]
    assert row["user_id"] == "second"
    devices.record_device_status_event({"device_id": "desktop", "timestamp": "2026-04-17T10:00:00Z"})
    row, = devices.device_status_summary()
    assert row["account_type"] == "unlinked" and row["shared_browser"]
    assert not row.get("previous_account") and not row["user_id"]


def test_unknown_identity_and_old_history_do_not_claim_a_creation_date(isolated):
    devices.save_device_status_events([
        {"device_id": "legacy", "created_at": "2026-02-01T11:00:00+01:00"},
        {"device_id": "legacy", "created_at": "2026-03-01T10:00:00Z"},
        {"device_id": "undated", "timestamp": "invalid", "user_id": "customer"},
    ])
    devices.record_device_status_event({"device_id": "gone"}, session_user_id="missing")
    before = devices.device_status_events_path().read_bytes()
    rows = {event["device_id"]: event for event in devices.device_status_summary()}
    assert devices.device_status_events_path().read_bytes() == before
    assert rows["legacy"]["first_seen_at"] == "2026-02-01T10:00:00Z"
    assert rows["legacy"]["first_seen_inferred"]
    assert not rows["undated"]["first_seen_at"] and rows["undated"]["activity_key"] == "unknown"
    assert all(row["account_type"] == "unlinked" for row in rows.values())
    event = devices.record_device_status_event({"device_id": "legacy"})
    assert event["first_seen_inferred"] and event["first_seen_at"] == rows["legacy"]["first_seen_at"]


def test_quiet_device_retains_its_date_between_busy_browser_reports(isolated, monkeypatch):
    monkeypatch.setattr(devices, "DEVICE_STATUS_MAX_EVENTS", 2)
    monkeypatch.setattr(devices, "now_iso", lambda: "2026-05-01T09:00:00Z")
    devices.record_device_status_event({"device_id": "quiet"})
    monkeypatch.setattr(devices, "now_iso", lambda: "2026-05-02T12:00:00Z")
    for _ in range(3):
        devices.record_device_status_event({"device_id": "busy"})
    assert {row["device_id"] for row in devices.load_device_status_events()} == {"busy"}
    assert devices.record_device_status_event({"device_id": "quiet"})["first_seen_at"] == "2026-05-01T09:00:00Z"
    devices.record_device_status_event({"device_id": "third"})
    history = json.loads(devices.device_status_events_path().read_text(encoding="utf-8"))
    assert set(history["first_seen_by_device"]) == {"quiet", "third"}
    assert len(history["entries"]) == 2


def test_counts_filter_sort_and_page_all_retained_browsers(isolated):
    devices.save_device_status_events([{"device_id": "oldest", "created_at": "2026-01-10T00:00:00Z",
        "last_active_at": "2026-01-10T06:30:00Z", "user_agent": "iPhone Safari/605.1"},
        {"device_id": "other", "timestamp": "2026-04-01T00:00:00Z"}], user_id="customer")
    devices.save_device_status_events([{"device_id": f"device-{idx}", "timestamp": "2026-05-10T00:00:00Z",
        "last_active_at": "2026-05-10T00:00:00Z"} for idx in range(500)])
    rows = devices.device_status_summary()
    assert len(rows) == 502
    first = devices.device_report_page(rows, {})
    assert len(first["events"]) == 25 and first["counts"]["registered"] == 2
    assert first["counts"]["unlinked"] == 500 and first["pages"] == 21
    last = devices.device_report_page(rows, {"size": "100", "page": "99"})
    assert len(last["events"]) == 2 and last["page"] == 6
    assert last["events"][-1]["device_id"] == "other"
    for q in ("oldest", "safari", "IPHoNe", "CUSTOMER@"):
        result = devices.device_report_page(rows, {"q": q, "type": "registered", "sort": "first_asc"})
        assert result["events"][0]["device_id"] == "oldest"
    for key in ("first_seen_at", "last_active_at"):
        result = devices.device_report_page(rows, {key + "_from": "2026-01-10T00:00:00Z",
                                                   key + "_until": "2026-01-11T00:00:00Z"})
        assert result["total"] == 1
    assert devices.device_report_page(rows, {"sort": "active_asc"})["events"][0]["device_id"] == "oldest"
    assert devices.device_report_page(rows, {"activity": "unknown"})["total"] == 1


def test_guest_dates_and_session_without_browser(isolated, monkeypatch):
    monkeypatch.setattr(devices, "current_utc", lambda: datetime(2026, 7, 4, 3, 30, tzinfo=timezone.utc))
    guests.save_guest_sessions({"guest_sessions": [
        {"id": "trial", "created_at": "2026-07-03T04:30:00Z", "expires_at": "2026-07-04T04:30:00Z", "is_active": True},
        {"id": "old", "ended_at": "2026-07-03T04:30:00Z", "is_active": False},
    ]})
    for key in ("one", "two"):
        devices.record_device_status_event({"device_id": key}, guest_session_id="trial")
    rows = devices.device_status_summary()
    assert len(rows) == 3
    trial = next(row for row in rows if row["device_id"])
    assert trial["guest_session_created_at"] == "2026-07-03T04:30:00Z"
    assert trial["guest_session_remaining_label"] == "01:00"
    page = devices.device_report_page(rows, {"guest": "expired"})
    assert page["counts"]["guest"] == page["counts"]["devices"] == 2
    old, = page["events"]
    assert old["guest_session_ended_at"] == "2026-07-03T04:30:00Z"
    assert not old["device_id"] and not old["timestamp"] and not old["first_seen_at"]


def test_device_dashboard_browser(nav_app, monkeypatch, tmp_path):
    configure_device_status(monkeypatch, tmp_path)
    monkeypatch.setattr(guests, "GUEST_SESSION_DB_PATH", tmp_path / "guest-test.sqlite3")
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def stamp(minutes):
        return (now - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")

    users = accounts.load_users()
    users["users"].append(dict(target_user(), first_name="Taylor", last_name="Brooks"))
    accounts.save_users(users)
    guests.save_guest_sessions({"guest_sessions": [
        {"id": "trial12345", "created_at": stamp(120), "expires_at": stamp(-1320), "is_active": True},
        {"id": "expired12345", "created_at": stamp(1500), "expires_at": stamp(60), "is_active": False},
    ]})
    windows = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/145.0 Edg/145.0"
    devices.save_device_status_events([{
        "device_id": "desktop-qa-200011", "first_seen_at": stamp(46500), "last_active_at": stamp(3),
        "timestamp": stamp(1), "user_agent": windows, "route": "/?token=private-token#settingsDisplayPanel",
        "stale_reason": "active-heartbeat", "minutes_hidden": 2,
    }], user_id="customer")
    devices.save_device_status_events([{
        "device_id": "phone-991122", "timestamp": stamp(9), "last_active_at": stamp(10),
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7) Version/18.0 Mobile Safari/604.1",
    }], guest_session_id="trial12345")
    devices.save_device_status_events([{
        "device_id": f"browser-{n:06}", "first_seen_at": stamp(4000+n), "timestamp": stamp(500+n),
        "last_active_at": stamp(500+n), "user_agent": windows if n % 2 else "Android Mobile Chrome/145.0",
    } for n in range(30)])
    scenario = Path(__file__).with_name("browser") / "device_dashboard.cjs"
    report = run_browser(nav_app, f"require({json.dumps(str(scenario.resolve()))})", {"screens": os.getenv("DEVICE_QA")})
    assert report["errors"] == []
    assert report["writes"] == []
