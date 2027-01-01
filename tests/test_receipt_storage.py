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
        self.puts = []
        self.deletes = []
        self.corrupt = self.offline = False

    def put_object(self, Bucket, Key, Body, **kwargs):
        assert Bucket == "test-private" and "ACL" not in kwargs
        self.puts.append(Key)
        self.data[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": BytesIO(b"invalid" if self.corrupt else self.data[Key])}

    def delete_object(self, Bucket, Key):
        self.deletes.append(Key)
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


def test_private_pdf_duplicate_reuses_legacy_object_after_stock_removed(rules_app, inventory, bucket):
    from test_pantry_workspace import VIEW

    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    c = inventory
    choose(c, "cloud")
    stream = BytesIO()
    doc = canvas.Canvas(stream)
    for i, line in enumerate(TEXT.splitlines()):
        doc.drawString(30, 700 - 22*i, line)
    doc.save()
    pdf = stream.getvalue()

    def send(name):
        return c.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(pdf), name)}).get_json()

    keeper = send("original.pdf")["receipt_id"]
    assert confirm(c, keeper).status_code == 200
    saved = dict(bucket.data)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        history = pantry.load_receipt_history()
        history["receipts"][0].pop("cloud_parts")  # Same layout as pre-upgrade receipts.
        pantry.save_receipt_history(history)
        ids = [i["id"] for i in pantry.load_pantry_inventory()["items"] if i.get("source_receipt_id") == keeper]
        assert ids and pantry.delete_pantry_items(ids)["ok"]
        before = pantry.load_pantry_inventory()

    result = send("renamed.pdf")
    rid = result["receipt_id"]
    assert rid != keeper and result["duplicate"]["kind"] == "exact"
    assert c.get(file(rid)).data == pdf
    assert b"24 hours" in c.get(VIEW + "receipts&id=" + rid).data
    assert confirm(c, rid).status_code == 409
    status = state(c)
    assert status["cloud_originals"] == 1 and status["cloud_bytes"] == len(pdf)
    assert all(row["shared"] for row in status["records"])
    assert "cloud_parts" not in str(status)
    assert confirm(c, rid, "cancel").status_code == 200
    assert c.get(file(rid)).status_code == 404 and c.get(file(keeper)).data == pdf
    assert len(bucket.puts) == 1 and not bucket.deletes and bucket.data == saved
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory() == before
        assert not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))


def test_cloud_abandoned_duplicate_expires_without_browser_or_retention(rules_app, inventory, bucket):
    c = inventory
    choose(c, "cloud")
    keeper = upload(c)["receipt_id"]
    confirm(c, keeper)
    other = upload(c, TEXT.replace("WHOLE MILK", "BANANAS").replace("5.29", "8.43"))["receipt_id"]
    duplicate = upload(c)["receipt_id"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        history = pantry.load_receipt_history()
        now = datetime.now(timezone.utc)
        for row in history["receipts"]:
            row["created_at"] = (now - timedelta(hours=24)).isoformat()
        pantry.save_receipt_history(history)
        store.cleanup_due(history, now - timedelta(seconds=1))
        assert history["receipts"][-1]["status"] == "pending"
        assert not pantry.receipt_review({"receipt_id":duplicate})
    assert c.get(file(duplicate)).status_code == 404
    assert confirm(c, duplicate).status_code == 400
    store.run_due(rules_app)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        canceled = pantry.receipt_history_record(duplicate)
        assert canceled["status"] == "cancelled" and "pending_candidates" not in canceled
        assert not store.location(canceled) and "checkout" not in canceled
        assert pantry.receipt_history_record(other)["status"] == "pending"
    assert c.get(file(keeper)).data == TEXT.encode()
    assert len(bucket.puts) == 2 and len(bucket.data) == 2 and not bucket.deletes
    assert upload(c)["duplicate"]["kind"] == "exact"


def test_cloud_shared_owner_move_and_last_reference_deletion(rules_app, inventory, bucket):
    c = inventory
    choose(c, "cloud")
    first = upload(c)["receipt_id"]
    assert confirm(c, first).status_code == 200
    repeat = upload(c)
    second = repeat["receipt_id"]
    result = c.post(COMMIT, headers=HEADERS, data=dict(receipt_id=second, action="all",
                    duplicate_confirmation=repeat["duplicate"]["confirmation"]))
    assert result.status_code == 200 and len(bucket.puts) == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(days=2))
    assert c.get(file(second)).data == TEXT.encode()
    act(c, "move", id=first, target="local")
    assert c.get(file(second)).data == c.get(file(first)).data == TEXT.encode()
    act(c, "move", id=first, target="cloud")
    act(c, "delete", id=first)
    assert len(bucket.puts) == 1 and not bucket.deletes
    assert c.get(file(first)).status_code == 404 and c.get(file(second)).data == TEXT.encode()
    bucket.offline = True
    act(c, "delete", id=second, code=409)
    assert len(bucket.data) == 1 and state(c)["records"][0]["cleanup"]
    bucket.offline = False
    assert not act(c, "retry")["records"] and not bucket.data


def test_cloud_second_tab_finishes_first(rules_app, inventory, bucket):
    choose(inventory, "cloud")
    first = upload(inventory)["receipt_id"]
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-a"
    second = upload(other)["receipt_id"]
    assert first != second and len(bucket.puts) == 1
    assert confirm(other, second).status_code == 200
    assert confirm(inventory, first).status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(days=2))
        assert pantry.receipt_history_record(first)["status"] == "cancelled"
        assert pantry.receipt_history_record(second)["status"] == "added"
    assert inventory.get(file(second)).data == TEXT.encode() and not bucket.deletes


def test_cloud_duplicate_expiration_retries_unique_file_only(rules_app, inventory, bucket):
    choose(inventory, "cloud")
    keeper = upload(inventory)["receipt_id"]
    assert confirm(inventory, keeper).status_code == 200
    saved = dict(bucket.data)
    different_file = upload(inventory, TEXT.replace("\n", "\r\n"))
    assert different_file["duplicate"] and len(bucket.data) == 2
    bucket.offline = True
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(hours=25))
    assert inventory.get(file(different_file["receipt_id"])).status_code == 404
    assert any(row["cleanup"] for row in state(inventory)["records"])
    bucket.offline = False
    store.run_due(rules_app)
    assert bucket.data == saved and set(bucket.deletes).isdisjoint(saved)
    assert inventory.get(file(keeper)).data == TEXT.encode()


def test_cloud_photo_parts_share_in_order_with_safe_partial_rollback(inventory, bucket, monkeypatch):
    c = inventory
    choose(c, "cloud")
    mock_ocr(monkeypatch)
    original = photos(c, 1, 2, 1).get_json()["receipt_id"]
    assert len(bucket.puts) == 2
    again = photos(c, 2, 1).get_json()["receipt_id"]
    assert len(bucket.puts) == 2 and state(c)["cloud_bytes"] == len(image(1)) + len(image(2))
    assert c.get(file(again)+"?photo=1").data == image(2)
    assert c.get(file(again)+"?photo=2").data == image(1)
    assert confirm(c, again, "cancel").status_code == 200
    saved = dict(bucket.data)
    real_write = r2.Vault.write

    def interrupted(self, rid, number, data):
        real_write(self, rid, number, data)
        raise r2.StorageError("Interrupted")

    monkeypatch.setattr(r2.Vault, "write", interrupted)
    assert photos(c, 1, 3).status_code == 400
    assert bucket.data == saved and set(bucket.deletes).isdisjoint(saved)
    assert c.get(file(original)+"?photo=3").data == image(1)
    monkeypatch.setattr(r2.Vault, "write", real_write)
    partial = photos(c, 1, 3).get_json()["receipt_id"]
    assert len(bucket.data) == 3
    act(c, "delete", id=partial)
    assert bucket.data == saved
    act(c, "delete", id=original)
    assert not bucket.data


def test_cloud_same_text_different_bytes_never_alias(inventory, bucket):
    c = inventory
    choose(c, "cloud")
    first = upload(c)["receipt_id"]
    assert confirm(c, first).status_code == 200
    other = TEXT.replace("\n", "\r\n")
    second = upload(c, other)["receipt_id"]
    assert len(bucket.puts) == 2 and c.get(file(second)).data == other.encode()
    assert confirm(c, second, "cancel").status_code == 200
    assert len(bucket.data) == 1 and c.get(file(first)).data == TEXT.encode()


def test_cloud_unreadable_match_fails_without_replacing_original(inventory, bucket):
    c = inventory
    choose(c, "cloud")
    rid = upload(c)["receipt_id"]
    bucket.corrupt = True
    reply = c.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(TEXT.encode()), "retry.txt")})
    assert reply.status_code == 400 and len(bucket.puts) == 1 and not bucket.deletes
    bucket.corrupt = False
    assert c.get(file(rid)).data == TEXT.encode()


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
