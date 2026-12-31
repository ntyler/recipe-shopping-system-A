"""Attachment batches are private and atomic for all three feedback forms."""
import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage, MultiDict

from PushShoppingList.app import create_app
from PushShoppingList.services import feedback_attachments as uploads
from PushShoppingList.services import feedback_service as feedback
from test_feedback_mark_read_route import configure_feedback, sign_in


@pytest.fixture
def client(monkeypatch, tmp_path):
    configure_feedback(monkeypatch, tmp_path)
    monkeypatch.setattr(feedback, "queue_support_notification", lambda *args: None)
    client = create_app().test_client()
    sign_in(client, "user-1")
    return client


def image_bytes(fmt="PNG", color="green"):
    output = BytesIO()
    Image.new("RGB", (12, 8), color).save(output, fmt)
    return output.getvalue()


def submit(client, **files):
    return client.post("/feedback/submit", data={
        "feedback_type": "Bug Report", "subject": "Shopping list",
        "description": "Details", **files,
    }, headers={"X-Requested-With": "XMLHttpRequest"})


def file_tuple(name, contents):
    return BytesIO(contents), name


def url(attachment):
    return "/feedback/FB-1002/attachments/" + attachment["attachment_id"]


def record():
    return feedback.load_feedback_payload()["feedback"][-1]


def test_owner_and_admin_can_download_only_from_matching_ticket(client):
    png = image_bytes()
    response = submit(client, attachment=[
        file_tuple("meal.png", png), file_tuple("receipt.jpg", image_bytes("JPEG")),
        file_tuple("order notes.txt", b"hello"), file_tuple("list.csv", b"sku,count\na,3"),
    ])
    assert response.json["ok"]
    original = record()["attachments"]
    assert len(original) == 4
    assert original[2]["original_name"] == "order notes.txt"
    assert all(file["original_name"] not in file["path"] for file in original)
    assert client.get(url(original[0]) + "?preview=thumb").mimetype == "image/png"
    assert client.get(url(original[1]) + "?preview=full").mimetype == "image/png"
    assert client.get(url(original[2]) + "?preview=full").status_code == 404
    assert client.get(url(original[0]).replace("FB-1002", "FB-1001")).status_code == 404
    assert client.get("/static/uploads/feedback/" + original[0]["path"]).status_code == 404
    client.post("/feedback/FB-1002/comment", data={
        "commentText": "Details", "attachment": [file_tuple("a.txt", b"a"), file_tuple("b.txt", b"b")],
    })
    sign_in(client, "admin-1")
    client.post("/feedback/FB-1002/admin", data={
        "status": "Investigating", "support_comment": "Reply",
        "admin_attachment": [file_tuple("reply.png", png), file_tuple("links.txt", b"links")],
    })
    ticket = record()
    assert ticket["attachments"] == original
    assert ticket["admin_attachments"] == []
    user, support = ticket["comments"]
    assert [f["original_name"] for f in user["attachments"]] == ["a.txt", "b.txt"]
    assert [f["original_name"] for f in support["attachments"]] == ["reply.png", "links.txt"]
    for user_id in ["admin-1", "user-1", "user-2"]:
        sign_in(client, user_id)
        for attachment in original + user["attachments"] + support["attachments"]:
            with client.get(url(attachment)) as download:
                if user_id == "user-2":
                    assert download.status_code == 404
                    continue
                assert download.status_code == 200
                assert len(download.data) == attachment["size"]
                assert "attachment" in download.headers["Content-Disposition"]
                assert "no-store" in download.headers["Cache-Control"]
                assert download.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get(url(original[0]) + "?preview=thumb").status_code == 404
    assert create_app().test_client().get(url(original[0])).status_code != 200


def test_legacy_static_metadata_without_id_remains_readable(client):
    path = feedback.FEEDBACK_UPLOAD_DIR / "FB-1001" / "historic.txt"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"Notes")
    old = json.loads(feedback.FEEDBACK_FILE.read_text())
    old["feedback"][0]["attachments"] = [
        {"path": "uploads/feedback/FB-1001/historic.txt", "original_name": "original.txt"},
        {"path": "uploads/feedback/FB-1001/../other.txt"},
    ]
    feedback.FEEDBACK_FILE.write_text(json.dumps(old))
    first, unsafe = record()["attachments"]
    link = "/feedback/FB-1001/attachments/"
    with client.get(link + first["attachment_id"]) as response:
        assert response.data == b"Notes"
    assert client.get(link + unsafe["attachment_id"]).status_code == 404
    sign_in(client, "user-2")
    assert client.get(link + first["attachment_id"]).status_code == 404


@pytest.mark.parametrize("data,name,mime", [
    (b"", "empty.txt", "text/plain"),
    (b"no", "file.exe", "application/octet-stream"),
    (b"%PDF-1.4\n%%EOF", "bad.pdf", "application/pdf"),
    (b"plain text", "false.png", "image/png"),
    (b"plain text", "bad.xls", "application/vnd.ms-excel"),
    (b"PK\x03\x04bad", "bad.docx", "application/octet-stream"),
    (b"<script>alert(1)</script>", "script.txt", "text/plain"),
    (b"MZ\x00", "bad.txt", "text/plain"),
    (image_bytes(), "wrong.jpg", "image/jpeg"),
    (image_bytes(), "wrong.png", "text/plain"),
])
def test_invalid_file_does_not_publish_any_part_of_batch(client, data, name, mime):
    before = feedback.FEEDBACK_FILE.read_bytes()
    response = submit(client, attachment=[file_tuple("valid.txt", b"ok"), (BytesIO(data), name, mime)])
    assert response.status_code == 422
    assert name in response.json["errors"][0]
    assert list(response.json["file_errors"]) == ["1"]
    assert feedback.FEEDBACK_FILE.read_bytes() == before
    assert not feedback.FEEDBACK_UPLOAD_DIR.exists()


def test_mixed_fields_share_limits_and_reject_duplicate_content(client, monkeypatch):
    png = image_bytes()
    result = submit(client, screenshot=file_tuple("a.png", png), attachment=file_tuple("copy.png", png))
    assert "duplicate" in result.json["errors"][0]
    ten = [file_tuple(f"{i}.txt", str(i).encode()) for i in range(10)]
    result = submit(client, screenshot=file_tuple("a.png", png), attachment=ten)
    assert "10 files" in result.json["errors"][0]
    assert (uploads.MAX_BYTES, uploads.MAX_TOTAL) == (10 * 1024**2, 50 * 1024**2)
    monkeypatch.setattr(uploads, "MAX_BYTES", 10)
    monkeypatch.setattr(uploads, "MAX_TOTAL", 50)
    assert "10 MB" in submit(client, attachment=file_tuple("a.txt", b"x"*11)).json["errors"][0]
    def entries(n):
        return [file_tuple(f"{i}.txt", str(i).encode() * 10) for i in range(n)]
    assert "50 MB" in submit(client, attachment=entries(6)).json["errors"][0]
    # Werkzeug spools this oversized request to disk before Flask rejects it.
    with submit(client, attachment=file_tuple("a.txt", b"x"*1100000)) as response, response.request.input_stream:
        assert response.status_code == 413
    assert not feedback.FEEDBACK_UPLOAD_DIR.exists()
    assert submit(client, attachment=entries(5)).json["ok"]


@pytest.mark.parametrize("stage", ["file", "record"])
def test_write_failure_rolls_back_only_new_files(client, monkeypatch, stage):
    assert submit(client, attachment=file_tuple("first.txt", b"original")).json["ok"]
    before = feedback.FEEDBACK_FILE.read_bytes()
    def fail(*args, **kwargs):
        raise OSError("Storage unavailable")
    if stage == "record":
        monkeypatch.setattr(feedback, "save_feedback_payload", fail)
    else:
        from pathlib import Path
        original_open = Path.open
        def fail_second(path, mode="r", *args, **kwargs):
            if mode == "xb" and path.suffix == ".csv":
                fail()
            return original_open(path, mode, *args, **kwargs)
        monkeypatch.setattr(Path, "open", fail_second)
    result = client.post("/feedback/FB-1002/comment", data={
        "commentText": "Test", "attachment": [file_tuple("notes.txt", b"A"), file_tuple("list.csv", b"B")],
    }, headers={"X-Requested-With": "XMLHttpRequest"})
    assert result.status_code == 422
    assert feedback.FEEDBACK_FILE.read_bytes() == before
    assert [p.read_bytes() for p in feedback.FEEDBACK_UPLOAD_DIR.rglob("*") if p.is_file()] == [b"original"]


@pytest.mark.parametrize("ext,part,tag", [("docx", "word/document.xml", "document"), ("xlsx", "xl/workbook.xml", "workbook")])
def test_office_containers_must_match_type_and_have_no_macros(ext, part, tag):
    for macro in [False, True]:
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            mime = uploads.MIME_TYPES[ext][0]
            schema = "wordprocessingml" if ext == "docx" else "spreadsheetml"
            archive.writestr("[Content_Types].xml", f'<Types><Override PartName="/{part}" ContentType="{mime}.main+xml"/></Types>')
            archive.writestr(part, f'<{tag} xmlns="http://schemas.openxmlformats.org/{schema}/2006/main"/>')
            if macro:
                archive.writestr("vbaProject.bin", b"macro")
        stream.seek(0)
        files = MultiDict([("attachment", FileStorage(stream, filename="notes." + ext))])
        accepted, errors = uploads.validate(files)
        assert bool(accepted) is not macro
        assert bool(errors) is macro


def test_iphone_photo_can_be_previewed_and_downloaded_in_original_format(client):
    import pillow_heif
    pillow_heif.register_heif_opener()
    data = image_bytes("HEIF")
    result = submit(client, attachment=(BytesIO(data), "photo.heic", "image/heic"))
    assert result.json["ok"]
    link = url(record()["attachments"][0])
    assert client.get(link + "?preview=thumb").mimetype == "image/png"
    with client.get(link) as response:
        assert response.data == data


def test_rejected_admin_reply_does_not_send_notification_or_change_ticket(client, monkeypatch):
    sign_in(client, "admin-1")
    events = []
    monkeypatch.setattr(feedback, "queue_support_notification", lambda _, event: events.append(event))
    before = feedback.FEEDBACK_FILE.read_bytes()
    client.post("/feedback/FB-1001/admin", data={
        "status": "Resolved", "support_comment": "Please review",
        "admin_attachment": [file_tuple("valid.txt", b"ok"), file_tuple("bad.png", b"fake")],
    })
    assert events == []
    assert feedback.FEEDBACK_FILE.read_bytes() == before
    assert not feedback.FEEDBACK_UPLOAD_DIR.exists()
