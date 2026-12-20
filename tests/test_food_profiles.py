"""Private profile ownership and effective food rules use one account-scoped document."""
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from PushShoppingList.services import food_rules_service as food, user_account_service as accounts
from PushShoppingList.services.product_selection_service import product_analysis_rules_payload
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import data_dir, rules_app
from test_store_permissions import sign_in


@pytest.fixture
def client(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    return client


def draft(client):
    response = client.get("/sections/rules")
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    data = json.loads(response.get_data(as_text=True).split('id="rulesEditorData">')[1].split("</script>")[0])
    return {key: data[key] for key in ("food_rules", "dietary")}


def add_rule(data, kind="review"):
    rid = uuid4().hex
    data["food_rules"][kind].append({"label": "Check kelp", "terms": ["kelp"]})
    data["dietary"]["rows"][kind].append(dict(id=rid, independent=False, origin="guidance"))
    return rid


def add_profile(data, rid, name="Hashimoto’s Disease", kind="Medical condition"):
    profile = dict(id=uuid4().hex, name=name, kind=kind, enabled=True, rule_ids=[rid])
    data["dietary"]["profiles"].append(profile)
    return profile


def save(client, data):
    return client.post("/api/food_rules", json=data)


def test_private_traceability_consent_legacy_and_isolation(client, tmp_path, monkeypatch):
    path = data_dir(tmp_path) / "food_rules.json"
    before = path.read_bytes()
    data = draft(client)
    assert data == draft(client) and path.read_bytes() == before
    assert all(row["independent"] and row["origin"] == "legacy"
               for rows in data["dietary"]["rows"].values() for row in rows)
    p = add_profile(data, add_rule(data))
    p.update(intake="private answer", url="https://untrusted.example", diagnosis="private note")
    assert save(client, data).status_code == 400
    assert path.read_bytes() == before
    data["approvals"] = {"consent": [p["id"]]}
    result = save(client, data)
    assert result.status_code == 200 and b"Hashimoto" not in result.data
    assert save(client, data).status_code == 409
    saved = draft(client)["dietary"]["profiles"][0]
    assert saved["created_at"] == saved["updated_at"]
    assert saved["name"] == p["name"]
    for text in ("private answer", "private note", "untrusted.example", "approvals"):
        assert text not in path.read_text(encoding="utf-8")
    assert b"niddk.nih.gov" in client.get("/sections/rules").data
    for route in ("/", "/api/food_rules", "/api/products"):
        response = client.get(route)
        assert response.status_code == 200
        assert b"Hashimoto" not in response.data and p["id"].encode() not in response.data
    with client:
        client.get("/api/food_rules")
        payload = product_analysis_rules_payload()["food_rules"]
        assert payload == {k: data["food_rules"][k] for k in ("require", "avoid")}
        status = food.product_matches_food_rules({"name": "Organic", "ingredients": "kelp"})
        assert status["review"] == ["Check kelp"] and not status["blocked_by"]
        assert "Hashimoto" not in json.dumps(status)
    sign_in(client, "user-b")
    assert not draft(client)["dietary"]["profiles"]
    assert save(client, data).status_code == 409
    monkeypatch.setattr(accounts, "USER_DATA_DIR", tmp_path / "user-data")
    assert accounts.delete_user_workspace("user-a")
    assert not path.exists() and (data_dir(tmp_path, "user-b") / path.name).exists()


def test_shared_rule_only_evaluated_once_and_dormant_until_reenabled(client):
    data = draft(client)
    rid = add_rule(data, "prefer")
    a = add_profile(data, rid, "Plant based", "Dietary preference")
    add_profile(data, rid, "Local", "Other")
    assert len(save(client, data).json["food_rules"]["prefer"]) == 1
    data = draft(client)
    data["dietary"]["profiles"][0]["enabled"] = False
    assert len(save(client, data).json["food_rules"]["prefer"]) == 1
    data = draft(client)
    data["dietary"]["profiles"][1]["enabled"] = False
    assert save(client, data).json["food_rules"]["prefer"] == []
    assert client.get("/api/food_rules").json["food_rules"]["prefer"] == []
    assert save(client, {"food_rules": data["food_rules"]}).status_code == 409
    assert save(client, {"food_rules": {"require": [], "avoid": []}}).status_code == 200
    data = draft(client)
    assert data["dietary"]["profiles"][0]["id"] == a["id"]
    assert data["food_rules"]["prefer"][0]["terms"] == ["kelp"]
    data["dietary"]["rows"]["prefer"][0]["independent"] = True
    assert len(save(client, data).json["food_rules"]["prefer"]) == 1


@pytest.mark.parametrize("independent", [True, False])
def test_pause_overrides_enabled_profiles_preserves_assignment_and_resumes(client, independent):
    data = draft(client)
    rid = add_rule(data, "prefer")
    profile = add_profile(data, rid, "Local", "Other")
    row = data["dietary"]["rows"]["prefer"][0]
    row.update(independent=independent, paused=True)
    assert save(client, data).json["food_rules"]["prefer"] == []
    assert client.get("/api/food_rules").json["food_rules"]["prefer"] == []
    data = draft(client)
    assert data["dietary"]["profiles"][0]["rule_ids"] == profile["rule_ids"]
    assert data["dietary"]["rows"]["prefer"] == [row]
    # An older editor omitting the new field cannot silently turn a paused rule on.
    data["dietary"]["rows"]["prefer"][0].pop("paused")
    assert save(client, data).json["food_rules"]["prefer"] == []
    data = draft(client)
    data["dietary"]["rows"]["prefer"][0]["paused"] = "false"
    assert save(client, data).status_code == 400
    data["dietary"]["rows"]["prefer"][0]["paused"] = False
    assert save(client, data).json["food_rules"]["prefer"] == data["food_rules"]["prefer"]
    assert draft(client)["dietary"]["rows"]["prefer"][0]["independent"] is independent


def test_pausing_and_resuming_protected_rule_requires_confirmation(client):
    data = draft(client)
    rid = add_rule(data, "avoid")
    profile = add_profile(data, rid)
    data["approvals"] = {"consent": [profile["id"]], "eligibility": [rid]}
    assert save(client, data).status_code == 200
    for paused, action in [(True, "Deactivate"), (False, "Activate")]:
        data = draft(client)
        data["dietary"]["rows"]["avoid"][-1]["paused"] = paused
        response = save(client, data)
        assert response.status_code == 409
        assert response.json["checks"][0]["action"] == action
        data["approvals"] = {"eligibility": [rid]}
        assert save(client, data).status_code == 200


def test_private_name_keeps_intake_out_of_saved_settings_and_allows_food_names(client, tmp_path):
    data = draft(client)
    rid = add_rule(data)
    p = add_profile(data, rid, "Personal dietary preference")
    p["text"] = "Hashimoto's"
    data["food_rules"]["review"][0] = {"label":"Check kidney beans", "terms":["kidney beans"]}
    assert save(client, data).status_code == 400
    data["approvals"] = {"consent": [p["id"]]}
    assert save(client, data).status_code == 200
    assert b"Hashimoto" not in (data_dir(tmp_path) / "food_rules.json").read_bytes()
    assert b"niddk.nih.gov" not in client.get("/sections/rules").data
    assert b"kidney beans" in client.get("/api/food_rules").data


def test_required_or_avoid_changes_need_explicit_confirmation(client):
    data = draft(client)
    rid = add_rule(data, "avoid")
    profile = add_profile(data, rid)
    data["approvals"] = {"consent": [profile["id"]]}
    result = save(client, data)
    assert result.status_code == 409 and result.json["checks"][0]["id"] == rid
    data["approvals"]["eligibility"] = [rid]
    assert save(client, data).status_code == 200
    assert save(client, {"food_rules": {"require": [], "avoid": []}}).status_code == 409
    data = draft(client)
    data["dietary"]["profiles"][0]["enabled"] = False
    assert save(client, data).json["checks"][0]["action"] == "Deactivate"
    data["approvals"] = {"eligibility": [rid]}
    assert len(save(client, data).json["food_rules"]["avoid"]) == 3
    assert len(draft(client)["food_rules"]["avoid"]) == 4


def test_invalid_links_private_labels_and_interrupted_save_do_not_change_rules(client, tmp_path, monkeypatch):
    path = data_dir(tmp_path) / "food_rules.json"
    before = path.read_bytes()
    data = draft(client)
    rid = add_rule(data)
    p = add_profile(data, uuid4().hex, "Weekly", "Other")
    assert save(client, data).status_code == 400
    p["rule_ids"] = [rid]
    row = data["food_rules"]["review"][0]
    row["terms"] = ["Hashimoto's"]
    assert save(client, data).status_code == 400
    row["terms"] = ["kelp"]
    replace = os.replace

    def fail(source, dest, *args, **kwargs):
        if Path(dest) == path:
            raise OSError("storage offline")
        return replace(source, dest, *args, **kwargs)

    monkeypatch.setattr(os, "replace", fail)
    assert save(client, data).status_code == 503
    assert path.read_bytes() == before


def test_profile_editor(rules_app):
    script = Path(__file__).with_name("browser") / "food_profiles.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
