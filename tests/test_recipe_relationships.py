"""Private recipe relationships through the real session, URL list, JSON files and SQLite."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from flask import session

from PushShoppingList.services import recipe_relationships as links, recipe_edit_service as edit
from test_mobile_recipes import recipe_client, rules_app

A, B, C = [f"https://example.com/dish{i}" for i in range(3)]
BASE = "/api/recipe_preview/related"
VIEW = "?viewer_user_id=user-a"
API = BASE + "/links" + VIEW


def read(client, source=A):
    result = client.post(BASE + VIEW, json=dict(url=source, recommendations=True))
    assert result.status_code == 200 and result.cache_control.no_store and result.cache_control.private
    return result.json


def send(client, token, action="create", source=A, target=B, status=200, **fields):
    result = client.post(API, headers={"X-CSRF-Token": token},
                         json=dict(action=action, url=source, target=target, **fields))
    assert result.status_code == status, result.data[:300]
    assert result.cache_control.no_store
    return result.json


def path(url):
    return edit.recipe_output_json_path(url, output_folder=edit.OUTPUT_FOLDER)


def test_private_search_and_invalid_requests_do_not_change_recipes(recipe_client):
    client = recipe_client
    before = {file: file.read_bytes() for file in edit.OUTPUT_FOLDER.glob("*.json")}
    initial = read(client)["links"]
    assert len(initial["types"]) == 8 and initial["recipes"] == []
    token = initial["csrf"]
    data = {"url": A, "target": B, "action": "create"}
    assert client.post(API, json=data).status_code == 403
    headers = {"X-CSRF-Token": token}
    assert client.post(API.replace("user-a", "user-b"), json=data, headers=headers).status_code == 403
    assert client.post(API, json=data, headers=dict(headers, Origin="https://elsewhere.test")).status_code == 403
    rows = send(client, token, "search", query="PISCO mar")["recipes"]
    assert len(rows) == 13 and all(r["url"] != A and "notes" not in r for r in rows)
    assert send(client, token, "search", source=B, query="huancaina")["recipes"][0]["url"] == A
    for fields in (dict(target=A), dict(type="unknown"), dict(note=42), dict(note="a"*501)):
        send(client, token, status=400, **fields)
    send(client, token, target="https://another.test", status=404)
    send(client, token, target="https://[invalid", status=404)
    send(client, token, source="https://another.test", status=404)
    assert all(file.read_bytes() == data for file, data in before.items())
    assert not links._path("user-a").exists()


def test_links_from_both_sides_and_optimistic_writes(recipe_client):
    client = recipe_client
    initial = read(client)
    token = initial.pop("links")["csrf"]
    before = json.loads(path(A).read_text(encoding="utf-8"))
    row, = send(client, token, type="uses", note="  <b>shared note</b> ")["recipes"]
    assert row["url"] == B and row["relationship"]["type"] == "uses"
    after = json.loads(path(A).read_text(encoding="utf-8"))
    assert after.pop("_relationship_uid") and after == before
    assert "shared note" not in path(B).read_text(encoding="utf-8")
    refreshed = read(client)
    refreshed.pop("links")
    assert refreshed == initial
    assert send(client, token, "search", query="Recipe 1")["recipes"][0]["linked"]
    reverse, = read(client, B)["links"]["recipes"]
    old = reverse["relationship"]
    assert reverse["url"] == A and old == dict(row["relationship"], type="used_in")
    assert old["note"] == "<b>shared note</b>"
    send(client, token, source=B, target=A, type="variation", status=409)
    for kind, (_, inverse, _) in links.TYPES.items():
        updated, = send(client, token, "update", B, A, **dict(old, type=kind))["recipes"]
        current, = read(client)["links"]["recipes"]
        assert current["relationship"]["type"] == inverse
        assert current["relationship"]["id"] == old["id"]
        send(client, token, "remove", B, A, status=409, **old)
        old = updated["relationship"]
    assert send(client, token, "remove", B, A, **old)["recipes"] == []
    assert read(client)["links"]["recipes"] == []
    assert path(A).exists() and path(B).exists()


def test_rename_archive_restore_merge_and_delete(recipe_client):
    client = recipe_client
    token = read(client)["links"]["csrf"]
    send(client, token, type="variation")
    def get(url):
        return json.loads(path(url).read_text(encoding="utf-8"))

    def save(url, **changes):
        path(url).write_text(json.dumps(dict(get(url), **changes)), encoding="utf-8")

    save(B, recipe_title="Updated", recipe_id="new-editor-id", archived_at="today")
    assert not read(client)["links"]["recipes"]
    send(client, token, target=B, status=404)
    save(B, archived_at="")
    assert read(client)["links"]["recipes"][0]["title"] == "Updated"
    with client.application.test_request_context("/"):
        session["user_id"] = "user-a"
        primary = get(C)
        links.prepare_merge("user-a", primary, [get(B)])
        save(C, **primary)
        links.reassign("user-a", [get(B)], primary)
    row, = read(client)["links"]["recipes"]
    assert row["url"] == C and row["relationship"]["type"] == "variation"
    links.reassign("user-a", [get(C)])
    assert not read(client)["links"]["recipes"]
    with sqlite3.connect(links._path("user-a")) as db:
        assert db.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0


def test_cross_user_membership_and_purge(recipe_client):
    client = recipe_client
    token = read(client)["links"]["csrf"]
    send(client, token, type="pairs", note="Private")
    with client.session_transaction() as current:
        current["user_id"] = "user-b"
    assert client.post(API, json={"action": "search", "url": A},
                       headers={"X-CSRF-Token": token}).status_code == 403
    with client.session_transaction() as current:
        current["user_id"] = "user-a"
    response = client.post("/purge_recipe", json={"url": B}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 200 and response.json["ok"]
    assert read(client)["links"]["recipes"] == []
    with sqlite3.connect(links._path("user-a")) as db:
        assert db.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0


def test_native_ids_survive_url_changes_and_merge_keeps_primary_links(recipe_client):
    client = recipe_client
    for url, uid in [(A, "a"), (B, "b"), (C, "c")]:
        original = json.loads(path(url).read_text(encoding="utf-8"))
        path(url).write_text(json.dumps(dict(original, recipe_id=uid)), encoding="utf-8")
    token = read(client)["links"]["csrf"]
    unchanged = path(A).read_bytes()
    send(client, token, type="uses")
    send(client, token, target=C, type="variation")
    send(client, token, source=B, target=C, type="pairs")
    assert path(A).read_bytes() == unchanged
    moved = "https://example.com/renamed"
    with client.application.test_request_context("/"):
        session["user_id"] = "user-a"
        raw = json.loads(path(B).read_text(encoding="utf-8"))
        edit.save_recipe_output(moved, dict(raw, source_url=moved))
        links.related.urls.save_recipe_urls([A, moved, C])
    assert {r["url"] for r in read(client)["links"]["recipes"]} == {moved, C}
    links.reassign("user-a", [{"recipe_id": "c"}], {"recipe_id": "b"})
    only, = read(client, moved)["links"]["recipes"]
    assert only["url"] == A and only["relationship"]["type"] == "used_in"


def test_simultaneous_opposite_links_and_storage_outage(recipe_client, monkeypatch):
    client = recipe_client
    token = read(client)["links"]["csrf"]
    together = Barrier(2)

    def add(source, target):
        other = client.application.test_client()
        with other.session_transaction() as current:
            current.update(user_id="user-a", admin_csrf=token)
        together.wait(timeout=10)
        return other.post(API, json=dict(action="create", url=source, target=target),
                          headers={"X-CSRF-Token": token}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(add, A, B), pool.submit(add, B, A)
        assert sorted([first.result(), second.result()]) == [200, 409]
    saved = read(client)
    assert len(saved["links"]["recipes"]) == 1

    def offline(*args):
        raise sqlite3.OperationalError("unavailable")

    monkeypatch.setattr(links, "_rows", offline)
    partial = read(client)
    assert partial["links"]["unavailable"]
    assert partial["pairings"] == saved["pairings"]
