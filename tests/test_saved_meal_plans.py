import copy

import pytest

from PushShoppingList.routes import main_routes
from PushShoppingList.services import meal_plan_service as service
from test_meal_plan_bulk_add import entry
from test_meal_prep_batches import isolated_plan, scoped_client, sign_in


def create_plan(meal_type="lunch", urls=("recipe://soup", "recipe://bread"), snapshot=False):
    entries = [entry(url) for url in urls]
    for row in entries:
        row["batch"]["planned_yield"] = 18
        row["batch"].pop("batch_servings", None)
        row["allocations"][-1]["date"] = "2026-11-02"
        for meal in row["allocations"]:
            meal["meal_type"] = meal_type
    batches, _ = service.add_meal_prep_batches(entries, {"version": 1, "recipes": [{} for _ in entries]} if snapshot else None)
    return service.saved_meal_plan_detail(batches[0]["plan_id"])


def editable(detail):
    return [{"batch_id": batch["id"],
             "batch": {key: batch[key] for key in ("recipe_url", "recipe_name", "planned_yield", "portion_mode", "prep_notes", "prep_steps")},
             "allocations": [{key: meal[key] for key in ("id", "date", "meal_type", "planned_servings", "portion_mode", "member_portions", "prep_notes") if key in meal} for meal in batch["allocations"]]}
            for batch in copy.deepcopy(detail["batches"])]


def test_group_identity_full_schedule_and_separate_saves(isolated_plan):
    first, second = create_plan(snapshot=True), create_plan("dinner")
    assert first["plan"]["id"] != second["plan"]["id"]
    assert first["plan"]["created_at"].endswith("Z")
    assert len(service.load_meal_plan()["plans"]) == 2
    assert first["editor_state"]["recipes"][0]["batchId"] == first["batches"][0]["id"]
    for batch in first["batches"]:
        assert batch["planned_yield"] == 18
        assert batch["plan_id"] == first["plan"]["id"]
        assert batch["allocations"][-1]["date"] == "2026-11-02"
        assert all(meal["plan_id"] == first["plan"]["id"] for meal in batch["allocations"])


def test_group_edit_is_one_write_retains_identity_and_other_plan(isolated_plan, monkeypatch):
    first, separate = create_plan(), create_plan("dinner")
    changes = editable(first)
    changes[0]["batch"]["planned_yield"] = 24
    changes[0]["allocations"][0].update(date="2026-10-15", planned_servings=2.5, prep_notes="Individual adjustment")
    changes[1]["allocations"][-1]["meal_type"] = "snack"
    writes, save = [], service.save_meal_plan
    monkeypatch.setattr(service, "save_meal_plan", lambda payload: (writes.append(payload), save(payload))[1])
    updated = service.update_saved_meal_plan(first["plan"]["id"], changes, first["plan"]["revision"])
    assert len(writes) == 1
    assert updated["plan"]["created_at"] == first["plan"]["created_at"]
    assert {m["id"] for b in updated["batches"] for m in b["allocations"]} == {m["id"] for b in first["batches"] for m in b["allocations"]}
    assert updated["batches"][0]["planned_yield"] == 24
    assert any(m["prep_notes"] == "Individual adjustment" for m in updated["batches"][0]["allocations"])
    assert service.saved_meal_plan_detail(separate["plan"]["id"]) == separate
    again = service.update_saved_meal_plan(first["plan"]["id"], editable(updated), updated["plan"]["revision"])
    assert again == updated


@pytest.mark.parametrize("invalid", ["date", "portions", "foreign-batch", "duplicate-batch", "foreign-meal", "stale", "snapshot"])
def test_group_edit_failure_is_atomic(isolated_plan, invalid):
    first, separate = create_plan(), create_plan("dinner")
    rows = editable(first)
    rows[0]["batch"]["planned_yield"] = 24
    revision, snapshot = first["plan"]["revision"], None
    if invalid == "date": rows[1]["allocations"][0]["date"] = "bad"
    if invalid == "portions": rows[1]["allocations"][0]["planned_servings"] = 0
    if invalid == "foreign-batch": rows[1]["batch_id"] = separate["batches"][0]["id"]
    if invalid == "duplicate-batch": rows[1]["batch_id"] = rows[0]["batch_id"]
    if invalid == "foreign-meal": rows[1]["allocations"][0]["id"] = separate["batches"][0]["allocations"][0]["id"]
    if invalid == "stale": revision = "old"
    if invalid == "snapshot": snapshot = {"version": 1, "recipes": []}
    before = isolated_plan.read_bytes()
    with pytest.raises(ValueError):
        service.update_saved_meal_plan(first["plan"]["id"], rows, revision, snapshot)
    assert isolated_plan.read_bytes() == before


def test_repeated_recipe_rows_share_group_but_keep_batches(isolated_plan):
    detail = create_plan(urls=("recipe://soup", "recipe://soup"))
    rows = editable(detail)
    rows[0]["allocations"][0]["planned_servings"] = 1.5
    updated = service.update_saved_meal_plan(detail["plan"]["id"], rows, detail["plan"]["revision"])
    assert len(updated["batches"]) == 2
    assert len({m["id"] for b in updated["batches"] for m in b["allocations"]}) == 6


def test_add_remove_and_replace_recipe_only_within_group(isolated_plan):
    detail, separate = create_plan(), create_plan("dinner")
    rows = editable(detail)
    rows = rows[:1] + [entry("recipe://rice")]
    updated = service.update_saved_meal_plan(detail["plan"]["id"], rows, detail["plan"]["revision"])
    assert [b["recipe_url"] for b in updated["batches"]] == ["recipe://soup", "recipe://rice"]
    assert updated["batches"][0]["id"] == detail["batches"][0]["id"]
    assert not any(m["batch_id"] == detail["batches"][1]["id"] for m in service.load_meal_plan()["meals"])
    assert service.saved_meal_plan_detail(separate["plan"]["id"]) == separate


def test_individual_edit_invalidates_snapshot_preserves_group(isolated_plan):
    detail = create_plan(snapshot=True)
    meal = detail["batches"][0]["allocations"][0]
    service.update_meal(meal["id"], {"prep_notes": "Edited separately"})
    current = service.saved_meal_plan_detail(detail["plan"]["id"])
    assert current["editor_state"] is None
    assert current["plan"]["revision"] != detail["plan"]["revision"]
    assert current["batches"][0]["allocations"][0]["plan_id"] == detail["plan"]["id"]


def test_omitting_a_batch_without_meals_preserves_its_remaining_prep_tasks(isolated_plan):
    detail = create_plan()
    empty = detail["batches"][1]
    for meal in empty["allocations"]:
        service.delete_meal(meal["id"])
    current = service.saved_meal_plan_detail(detail["plan"]["id"])
    updated = service.update_saved_meal_plan(detail["plan"]["id"], editable(current)[:1], current["plan"]["revision"])
    retained = next(batch for batch in updated["batches"] if batch["id"] == empty["id"])
    assert retained["allocations"] == []
    assert retained["prep_steps"] == empty["prep_steps"]


def test_historical_batches_are_never_guessed_into_groups(isolated_plan):
    rows = [entry("recipe://soup"), entry("recipe://bread")]
    for row in rows:
        service.add_meal_prep_batch(row["batch"], row["allocations"])
    payload = service.load_meal_plan()
    assert payload["plans"] == []
    assert all("plan_id" not in row for row in payload["batches"] + payload["meals"])


def test_family_assignments_archived_people_and_completed_tasks_survive(isolated_plan):
    member = service.add_meal_plan_member("Sam")
    row = entry()
    row["batch"].update(portion_mode="family", planned_yield=12)
    for meal in row["allocations"]:
        meal["member_portions"] = [{"member_id": member["id"], "servings": meal["planned_servings"]}]
    batches, _ = service.add_meal_prep_batches([row], {"version": 1, "recipes": [{}]})
    plan_id, batch_id = batches[0]["plan_id"], batches[0]["id"]
    service.update_meal_prep_step(batch_id, batches[0]["prep_steps"][0]["id"], True)
    service.update_meal_plan_member(member["id"], archived=True)
    detail = service.saved_meal_plan_detail(plan_id)
    assert detail["editor_state"] is None
    rows = editable(detail)
    rows[0]["allocations"][1]["planned_servings"] = 0.5
    rows[0]["allocations"][1]["member_portions"][0]["servings"] = 0.5
    updated = service.update_saved_meal_plan(plan_id, rows, detail["plan"]["revision"])
    assert updated["batches"][0]["prep_steps"][0]["completed"] is True
    assert all(meal["member_portions"][0]["member_id"] == member["id"] for meal in updated["batches"][0]["allocations"])
    rows = editable(updated)
    rows[0]["allocations"].append({"date": "2026-12-01", "meal_type": "dinner", "member_portions": [{"member_id": member["id"], "servings": 1}]})
    with pytest.raises(ValueError):
        service.update_saved_meal_plan(plan_id, rows, updated["plan"]["revision"])


def test_group_routes_scope_and_saved_recipe_removed_from_collection(scoped_client, monkeypatch):
    monkeypatch.setattr(main_routes, "meal_plan_recipe_option_rows", lambda _: [{"url": "recipe://soup", "name": "Soup"}])
    sign_in(scoped_client, "alice")
    row = entry()
    result = scoped_client.post('/api/meal-plan/batches/bulk', json={"batches": [{**row["batch"], "planned_yield": 18, "allocations": row["allocations"]}]}).json
    url = '/api/meal-plan/plans/' + result["plan"]["id"]
    detail = scoped_client.get(url).json
    assert len(detail["batches"][0]["allocations"]) == 3
    assert scoped_client.get(url + '?viewer_user_id=bob').status_code == 403
    sign_in(scoped_client, "bob")
    assert scoped_client.get(url).status_code == 404
    assert scoped_client.patch(url, json={}).status_code == 404
    sign_in(scoped_client, "alice")
    monkeypatch.setattr(main_routes, "meal_plan_recipe_option_rows", lambda _: [])
    row = editable(detail)[0]
    response = scoped_client.patch(url, json={"revision": detail["plan"]["revision"], "batches": [{**row["batch"], "batch_id": row["batch_id"], "allocations": row["allocations"]}]})
    assert response.status_code == 200, response.json
    assert response.json["plan"]["id"] == detail["plan"]["id"]
