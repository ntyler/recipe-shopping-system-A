"""Private receipt storage, using only isolated workspaces and a fake object store."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from flask import session

from PushShoppingList.services import pantry_service as pantry, private_receipt_r2 as r2
from PushShoppingList.services import receipt_storage as store, purchase_history
from test_rules_editor import rules_app
from test_pantry_workspace import inventory
from test_pantry_receipts import UPLOAD, COMMIT, HEADERS, TEXT, run_browser
from test_receipt_photos import mock_ocr, upload as photos, image

API = "/api/pantry/receipt-storage"
real_config = r2.config


class Bucket:
    def __init__(self):
        self.data = {}
        self.corrupt = self.offline = False

    def put_object(self, Bucket, Key, Body, **kwargs):
        assert Bucket == "test-private" and "ACL" not in kwargs
        self.data[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": BytesIO(b"invalid" if self.corrupt else self.data[Key])}

    def delete_object(self, Bucket, Key):
        if self.offline:
            raise OSError("storage not connected")
        self.data.pop(Key, None)


@pytest.fixture(autouse=True)
def bucket(monkeypatch):
    fake = Bucket()
    settings = r2.Config("c"*32, "test-private", "test", "test", b"x"*32)
    monkeypatch.setattr(r2, "config", lambda: settings)
    monkeypatch.setattr(r2, "client", lambda config: fake)
    return fake


def state(c):
    reply = c.get(API)
    assert reply.status_code == 200 and "no-store" in reply.headers["Cache-Control"]
    return reply.get_json()


def act(c, action, *, snapshot=None, code=200, **data):
    current = snapshot or state(c)
    reply = c.post(API, json=dict(action=action, confirm=action, revision=current["revision"], **data),
                   headers={"X-CSRF-Token": current["csrf"]})
    assert reply.status_code == code, reply.data[:200]
    return reply.get_json()


def choose(c, mode):
    return act(c, "settings", mode=mode, days=0)


def upload(c, data=TEXT):
    return c.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(data.encode()), "personal.txt")}).get_json()


def confirm(c, rid, action="all"):
    return c.post(COMMIT, headers=HEADERS, data={"receipt_id": rid, "action": action})


def file(rid):
    return f"/pantry/receipts/{rid}/file"


def test_storage_isolation_and_cancellation(rules_app, inventory, monkeypatch):
    c = inventory
    monkeypatch.setattr(r2, "config", lambda: None)
    first = state(c)
    assert first["settings"] == {"mode": "local", "days": 0} and not first["cloud_ready"]
    assert c.post(API, json={"action":"delete"}).status_code == 403
    act(c, "settings", mode="cloud", days=0, code=409)
    rid = upload(c)["receipt_id"]
    saved = state(c)
    assert saved["records"][0]["bytes"] == len(TEXT.encode())
    assert "stored_path" not in str(saved)
    act(c, "delete", id=rid, snapshot=first, code=409)
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert not state(other)["records"] and other.get(file(rid)).status_code == 404
    act(other, "delete", id=rid, code=409)
    with c.get(file(rid)+"?download=1") as download:
        assert "attachment" in download.headers["Content-Disposition"]
        assert download.data.decode() == TEXT and "no-store" in download.headers["Cache-Control"]
    assert confirm(c, rid, "cancel").status_code == 200
    assert not state(c)["records"] and c.get(file(rid)).status_code == 404
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))


def test_delete_and_history_only_keep_purchase_and_match(rules_app, inventory):
    c = inventory
    rid = upload(c)["receipt_id"]
    assert confirm(c, rid).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = pantry.load_pantry_inventory()
    assert not act(c, "delete", id=rid)["records"]
    assert c.get(file(rid)).status_code == 404
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = pantry.receipt_history_record(rid)
        assert "text_excerpt" not in saved and saved["checkout"]["file_digest"]
        assert pantry.load_pantry_inventory() == before
        assert len(purchase_history.for_display(spending_only=True)) == 1
        added = next(i for i in before["items"] if i.get("source_receipt_id") == rid)
        assert pantry.delete_pantry_items([added["id"]])["ok"]
    again = upload(c)
    assert again["duplicate"]["kind"] == "exact"
    assert confirm(c, again["receipt_id"]).status_code == 409
    confirm(c, again["receipt_id"], "cancel")
    choose(c, "history")
    other = TEXT.replace("WHOLE MILK", "GREEN BEANS").replace("5.29", "6.35")
    reply = c.post(UPLOAD, headers=HEADERS, data={"receipt_text": other}).get_json()
    assert confirm(c, reply["receipt_id"]).status_code == 200
    assert not state(c)["records"]
    again = c.post(UPLOAD, headers=HEADERS, data={"receipt_text": other}).get_json()
    assert again["duplicate"]["kind"] == "exact"


def test_cloud_encryption_round_trip_and_offline_cleanup(rules_app, inventory, bucket, monkeypatch):
    c = inventory
    choose(c, "cloud")
    mock_ocr(monkeypatch)
    rid = photos(c, 1, 2, 3).get_json()["receipt_id"]
    assert len(bucket.data) == 3
    assert all("user-a" not in k and rid not in k and not v.startswith(b"\x89PNG") for k,v in bucket.data.items())
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert other.get(file(rid)+"?photo=1").status_code == 404
    assert c.get(file(rid)+"?photo=1").data == image(1)
    with ZipFile(BytesIO(c.get(file(rid)+"?download=1").data)) as z:
        assert [z.read(n) for n in z.namelist()] == [image(i) for i in (1,2,3)]
    assert confirm(c, rid).status_code == 200
    assert act(c, "move", id=rid, target="local")["records"][0]["location"] == "local"
    assert not bucket.data and c.get(file(rid)+"?photo=3").data == image(3)
    bucket.corrupt = True
    act(c, "move", id=rid, target="cloud", code=409)
    assert not bucket.data and c.get(file(rid)+"?photo=2").data == image(2)
    bucket.corrupt = False
    assert act(c, "move", id=rid, target="cloud")["records"][0]["location"] == "cloud"
    bucket.offline = True
    act(c, "delete", id=rid, code=409)
    assert state(c)["records"][0]["cleanup"] and c.get(file(rid)).status_code == 404
    bucket.offline = False
    assert not act(c, "retry")["records"] and not bucket.data
    assert photos(c, 2).get_json()["duplicate"]["kind"] == "photo"


def test_retention_uses_upload_date_and_needs_consent(rules_app, inventory):
    c = inventory
    rid = upload(c)["receipt_id"]
    confirm(c, rid)
    now = datetime.now(timezone.utc)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        h = pantry.load_receipt_history()
        h["receipts"][0]["created_at"] = (now - timedelta(days=31)).isoformat()
        pantry.save_receipt_history(h)
    assert choose(c, "history")["records"]
    act(c, "settings", mode="local", days=30, code=409)
    curr = state(c)
    resp = c.post(API, json=dict(action="settings", confirm="retention", revision=curr["revision"],
                                 mode="local", days=30), headers={"X-CSRF-Token":curr["csrf"]})
    assert resp.status_code == 200 and not resp.get_json()["records"]
    assert c.get(file(rid)).status_code == 404
    assert upload(c)["duplicate"]


def test_cloud_account_deletion_only_removes_verified_owner(rules_app, inventory, bucket):
    choose(inventory, "cloud")
    first = upload(inventory)["receipt_id"]
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    choose(other, "cloud")
    second = upload(other)["receipt_id"]
    assert len(bucket.data) == 2
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        store.purge_account(rules_app, "user-a")
        assert session["user_id"] == "user-b"
    assert len(bucket.data) == 1
    assert other.get(file(second)).data == TEXT.encode()
    assert inventory.get(file(first)).status_code == 503


def test_inflight_uploads_keep_their_original_policy(rules_app, inventory):
    c = inventory
    pending = upload(c)["receipt_id"]
    choose(c, "history")
    assert confirm(c, pending).status_code == 200
    assert c.get(file(pending)).data == TEXT.encode()
    temporary = upload(c, TEXT.replace("5.29", "9.79").replace("WHOLE MILK", "RAISIN BRAN"))["receipt_id"]
    choose(c, "local")
    assert confirm(c, temporary).status_code == 200
    assert c.get(file(temporary)).status_code == 404


def test_storage_browser(rules_app, inventory, monkeypatch):
    c = inventory
    rid = upload(c)["receipt_id"]
    assert confirm(c, rid).status_code == 200
    cookie = c.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "receipt_storage.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name":cookie.key, "value":cookie.value}, timeout=230)
    assert result["errors"] == []
    assert not state(c)["records"]


def test_setup_keeps_secrets_private_and_refuses_to_replace_key(tmp_path, monkeypatch, bucket, capsys):
    from scripts import configure_receipt_storage as wizard
    config = tmp_path / ".env.receipts"
    monkeypatch.setattr(r2, "CONFIG_PATH", config)
    monkeypatch.setattr(r2, "config", real_config)
    for name in ("ACCOUNT_ID", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY", "ENCRYPTION_KEY", "BUCKET_NAME"):
        monkeypatch.delenv("RECEIPT_R2_"+name, raising=False)
    monkeypatch.setenv("R2_BUCKET_NAME", "public-documents")
    assert not real_config()
    prompts = iter(["d"*32,"test-private"])
    credentials = iter(["test-id","test-credential"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(prompts))
    monkeypatch.setattr(wizard, "getpass", lambda prompt: next(credentials))
    wizard.main()
    assert not bucket.data and "test-credential" not in capsys.readouterr().out
    assert len(real_config().key) == 32 and real_config().bucket == "test-private"
    original = config.read_bytes()
    with pytest.raises(SystemExit):
        wizard.main()
    assert config.read_bytes() == original
    monkeypatch.setenv("R2_BUCKET_NAME","test-private")
    assert not real_config()


def test_cloud_upload_failure_never_switches_to_local(rules_app, inventory, bucket):
    choose(inventory,"cloud")
    bucket.corrupt = True
    reply = inventory.post(UPLOAD, headers=HEADERS, data={
        "receipt_file":(BytesIO(TEXT.encode()), "order.txt")})
    assert reply.status_code == 400 and not state(inventory)["records"] and not bucket.data
    with rules_app.test_request_context("/"):
        session["user_id"]="user-a"
        assert not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))
