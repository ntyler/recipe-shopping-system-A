import os
from pathlib import Path

import pytest
from flask import session
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_preview_quick_edit import run_quick_edit

from test_pdf_health import (URL, LIBRARY, BASE, BAD, GOOD, RECIPE, damaged, isolate, library, rules_app,
                            row_for, r2, edit, health, mock_cloud, public_stub, extract)

ENDPOINT = "/pdfs/publication"


def post(client, **body):
    csrf = client.get(LIBRARY).json["csrf"]
    return client.post(ENDPOINT, json=body, headers={"X-CSRF-Token": csrf})


@pytest.fixture(autouse=True)
def configured(isolate, monkeypatch):
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)


def test_publish_repair_reopen(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    first = post(library, url=URL)
    assert first.status_code == 200, first.json
    assert first.json["public_url"].startswith(BASE + "/recipe-pdfs/")
    assert damaged.read_bytes() == GOOD
    assert row_for(library)["cloud_state"] == "synced"
    second = post(library, url=URL)
    assert second.json["cached"], second.json
    assert second.json["public_url"] == first.json["public_url"] and cloud["uploads"] == 1


@pytest.mark.parametrize("existing", [True, False])
def test_first_publication(damaged, library, monkeypatch, rules_app, existing):
    monkeypatch.setattr(r2, "delete_local_pdf_after_upload", lambda: True)
    damaged.write_bytes(GOOD)
    if existing:
        row = row_for(library)
        token = library.post("/pdfs/share", json={"pdf_filename": row["filename"], "storage": "workspace"}).json["token"]
        plan = post(library, plan="missing").json
        assert plan["counts"]["new_public"] == 1, plan
        assert post(library, id=row["id"]).json["confirmation"]["new_public"]
        payload = {"id":row["id"], "approval":plan["items"][0]["approval"]}
    else:
        damaged.unlink()
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            edit.save_recipe_output(URL, RECIPE.copy())
        proposal = post(library, url=URL).json["confirmation"]
        assert not damaged.exists()
        payload = {"url":URL, "id":proposal["id"], "approval":proposal["approval"]}
    assert post(library, url=URL, approval="tampered").status_code == 409
    heads = iter([{"ok": True, "exists": False},
                  {"ok": True, "exists": True, "etag": "published", "size_bytes": len(GOOD)}])
    monkeypatch.setattr(r2, "head_pdf_object", lambda key: next(heads))
    def upload(path, **kw):
        assert not kw["overwrite"] and kw["object_key"].count("/") == 2
        return {"ok": True, "verified": True, "etag": "published"}
    monkeypatch.setattr(r2, "upload_pdf", upload)
    monkeypatch.setattr(r2, "read_pdf_object_bytes", lambda *a, **kw: {"ok": True, "bytes": GOOD})
    public_stub(monkeypatch, 200, lambda: GOOD)
    response = post(library, **payload)
    assert response.status_code == 200, response.json
    assert "pdf_path" not in response.json
    if existing:
        assert rules_app.test_client().get("/share/pdf/" + token).data == GOOD
        assert row_for(library)["link"]["token"] == token
    assert row_for(library)["cloud_state"] == "synced"


def test_invalid_public_response_retries_without_overwriting_twice(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    public_stub(monkeypatch, 200, lambda: BAD)
    response = post(library, url=URL)
    assert response.status_code == 409 and "public link" in response.json["error"]
    assert damaged.read_bytes() == GOOD and cloud["data"] == GOOD
    assert row_for(library)["cloud_state"] == "failed"
    public_stub(monkeypatch, 200, lambda: GOOD)
    result = post(library, url=URL)
    assert result.json["cached"] and cloud["uploads"] == 1


def test_worker_generates_local_then_publishes_once(damaged, library, rules_app, monkeypatch):
    damaged.unlink()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, RECIPE.copy())
        result = edit.generate_editable_recipe_pdf_file(URL)
        assert result["ok"] and damaged.read_bytes() == GOOD
        state = {"data": None, "uploads": 0}
        def head(key):
            if not state["uploads"]:
                return {"ok": True, "exists": False}
            return {"ok": True, "exists": True, "etag": "new", "size_bytes": len(GOOD)}
        def upload(path, **kwargs):
            assert not kwargs["overwrite"]
            state.update(data=path.read_bytes(), uploads=state["uploads"] + 1)
            return {"ok": True, "verified": True, "etag": "new"}
        monkeypatch.setattr(r2, "head_pdf_object", head)
        monkeypatch.setattr(r2, "upload_pdf", upload)
        monkeypatch.setattr(r2, "read_pdf_object_bytes", lambda *a, **kw: {"ok":True, "bytes":state["data"]})
        public_stub(monkeypatch, 200, lambda:state["data"])
        result = edit.upload_recipe_pdf_to_cloudflare(URL, health.GENERATED)
        assert result["ok"] and result["public_url"].startswith(BASE), result
        again = edit.create_editable_recipe_pdf(URL)
        assert again["cached"] and state["uploads"] == 1
    assert row_for(library)["cloud_state"] == "synced"


def test_publication_failure_preserves_existing_cloud_and_local(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    monkeypatch.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok":False, "code":"overwrite_precondition_failed"})
    result = post(library, url=URL)
    assert result.status_code == 409 and "public_url" not in result.json
    assert damaged.read_bytes() == GOOD and cloud["data"] == BAD
    assert row_for(library)["cloud_state"] == "failed"


def test_outdated_and_stale_plan(damaged, library, rules_app, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    assert post(library, url=URL).status_code == 200
    def change(description):
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            saved = edit.load_recipe_output_metadata(URL)
            edit.save_recipe_output(URL, {**saved, "description": description})
    change("New version")
    assert row_for(library)["cloud_state"] == "outdated"
    plan = post(library, plan="outdated").json
    assert plan["counts"]["outdated"] == 1 and plan["counts"]["new_public"] == 0
    change("Newer version")
    assert post(library, id=plan["items"][0]["id"], approval=plan["items"][0]["approval"]).status_code == 409


def test_private_and_approval_boundaries(damaged, library):
    damaged.write_bytes(GOOD)
    assert library.post(ENDPOINT, json={"url": URL}).status_code == 403
    assert post(library, url=URL, recipe={"title": "draft"}).status_code == 400
    assert post(library, url=URL, object_key="recipe-pdfs/custom.pdf").status_code == 400
    assert post(library, id="other").status_code == 409
    item = row_for(library)["id"]
    assert post(library, id=item, preference="private").json["ok"]
    assert row_for(library)["cloud_state"] == "private"
    assert post(library, id=item).status_code == 409
    assert post(library, plan="missing").json["counts"]["private"] == 1
    assert post(library, id=item, preference="manual").json["ok"]
    assert post(library, id=item).json["confirmation"]["new_public"]


def test_same_name_distinct_recipes_and_originals(library, rules_app, monkeypatch):
    title = "Papas a la Huancaína"
    url = "https://fromtherestaurant.com/menu/123#category=1&menu_item=14"
    other = "https://piscomarindy.com/menu/123#category=1&menu_item=14"
    good = one_page_text_pdf("Papas a la Huancaina. Ingredients: medium potatoes. Boil the potatoes.")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        source = Path(edit.recipe_pdf_path(url, health.SOURCE))
        generated = Path(edit.recipe_pdf_path(url, health.GENERATED))
        private = Path(edit.recipe_pdf_path(other, health.GENERATED))
        source.write_bytes(good)
        generated.write_bytes(BAD)
        private.write_bytes(good)
        edit.save_recipe_output(other, {"source_url":other, "recipe_title":title,
            "generated_pdf_path":str(private), "ingredients":[], "instructions":[]})
        edit.save_recipe_output(url, {"source_url":url, "recipe_title":title,
            "generated_pdf_path":str(generated), "source_pdf_path":str(source),
            "ingredients":["medium potatoes"] * 9, "instructions":["Boil the potatoes"] * 4,
            "recipe_notes":["do not publish"]})
        for kind,path in [(health.SOURCE,source),(health.GENERATED,generated)]:
            key = edit.stable_recipe_pdf_r2_object_key(url, kind)
            assert edit.save_recipe_pdf_storage_metadata(url, {"object_key":key, "public_url":BASE+"/"+key},path,kind)["ok"]
    remote = {"data":BAD, "etag":"first"}
    def render(actual, html, _, destination, **kwargs):
        assert url == actual and "recipe_notes" not in kwargs["expected_recipe"]
        assert "recipe-preview-card" in html
        destination.write_bytes(good)
    def head(target):
        assert target == key
        return {"ok":True, "exists":True, "size_bytes":len(remote["data"]), "etag":remote["etag"]}
    def upload(path, **kw):
        assert kw["expected_etag"] == "first" and kw["object_key"] == key
        remote.update(data=path.read_bytes(), etag="second")
        return {**head(key), "verified":True}
    monkeypatch.setattr(extract,"write_recipe_page_pdf",render)
    monkeypatch.setattr(r2,"head_pdf_object",head)
    monkeypatch.setattr(r2,"read_pdf_object_bytes",lambda *a, **kw: {"ok":True, "bytes":remote["data"]})
    monkeypatch.setattr(r2,"upload_pdf",upload)
    public_stub(monkeypatch,200,lambda:remote["data"])
    assert post(library,url=other).status_code == 409
    response = post(library,url=url)
    assert response.status_code == 200, response.json
    assert response.json["public_url"] == BASE+"/"+key
    assert generated.read_bytes() == source.read_bytes() == private.read_bytes() == good
    rows = [r for r in library.get(LIBRARY).json["pdfs"] if r["recipe"] in (url,other)]
    assert len(rows) == 3 and len({r["recipe_group"] for r in rows}) == 2
    assert not next(r for r in rows if r["recipe"] == other)["public_url"]


def test_preview_publication_popup(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        const payloads = [];
        await page.route(base + '/pdfs/publication', route => {
            assert(route.request().headers()['x-csrf-token']);
            payloads.push(route.request().postDataJSON());
            if (payloads.length === 1 || payloads.length === 2)
                return route.fulfill({json:{confirmation:{id:'saved',title:'Corn Spoon Bread',approval:'mock'}}});
            return route.fulfill({json:{ok:true,public_url:'https://public.example.com/test.pdf'}});
        });
        await page.context().route('https://public.example.com/test.pdf',
            route => route.fulfill({contentType:'text/plain',body:'Mock publication'}));
        await preview.getByRole('button',{name:'Preview PDF',exact:true}).waitFor();
        const open = preview.getByRole('button',{name:'Open PDF',exact:true});
        const [cancel] = await Promise.all([page.waitForEvent('popup'),open.click()]);
        await cancel.getByRole('button',{name:'Cancel'}).click();
        await preview.locator('.recipe-pdf-status').filter({hasText:'cancelled'}).waitFor();
        assert.equal(payloads.length,1);
        const [tab] = await Promise.all([page.waitForEvent('popup'),open.click()]);
        await tab.getByRole('button',{name:'Publish PDF'}).click();
        await tab.waitForURL('https://public.example.com/test.pdf',{timeout:7000});
        assert.deepEqual(Object.keys(payloads[0]),['url']);
        assert.deepEqual(payloads[2],{url:payloads[0].url,id:'saved',approval:'mock'});
        assert.equal(await tab.evaluate(()=>window.opener),null);
        await tab.close();
        assert.equal(saves,0);
    """)


@pytest.mark.skipif(os.getenv("AI_PANTRY_TEST_PDF") != "1", reason="Requires the Chrome PDF renderer")
def test_print_saved_layout(monkeypatch, tmp_path, rules_app):
    from PushShoppingList.services.recipe_preview_service import render_saved_recipe_pdf
    from PyPDF2 import PdfReader
    monkeypatch.setattr(extract, "write_recipe_page_pdf", PRINT)
    monkeypatch.setenv("RECIPE_PDF_TEMP_DIR", str(tmp_path))
    path = tmp_path / "print.pdf"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        render_saved_recipe_pdf(URL, {**RECIPE, "recipe_notes":["Private note"], "rating":5}, path)
    assert extract.validate_generated_recipe_pdf(path, RECIPE, require_recipe_evidence=True)["ok"]
    assert "Private note" not in PdfReader(str(path)).pages[0].extract_text()


PRINT = extract.write_recipe_page_pdf
