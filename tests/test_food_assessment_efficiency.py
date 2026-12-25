"""Regression coverage for scoped work, recovery, consent and reporting. Mock providers only."""
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from flask import session

from PushShoppingList.services import (
    ingredient_assessment_jobs as jobs,
    ingredient_assessments as knowledge,
    job_service,
    recipe_food_review,
    rule_analysis,
    rule_analysis_jobs as worker,
)
from test_ingredient_assessments import studio, enable, check, post, execute, large_profile, API
from test_rule_analysis import matrix, preview, run
from test_ingredient_image_lightbox import run_browser
from test_ingredient_restrictions import wheat_recipe
from test_recipe_food_review import reviewed, URL
from test_mobile_recipes import recipe_client
from test_rules_editor import rules_app, data_dir


def save_rules(matrix, count):
    matrix.rules = dict(avoid=[dict(label=f"Rule {i}", terms=[f"spice {i}"]) for i in range(count)])
    matrix.path.write_text(json.dumps(matrix.rules))


def work(matrix, queue):
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        for job in queue:
            execute(job)


def test_parallel_contexts_share_composition_only(matrix, monkeypatch):
    queue = []
    enable(matrix, custom=True)
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    for context in ("thai", "thai", "grilled"):
        run(matrix, names=["Broth"], context=context)
    assert len(queue) == 2
    work(matrix, queue[::-1])
    assert sorted(req["culinary_context"] for req in matrix.calls) == ["grilled", "thai"]
    assert sum(req["composition"] for req in matrix.calls) == 1
    assert not run(matrix, names=["Broth"], context="grilled")["jobs"]


def test_same_context_pending_rule_delta(matrix, monkeypatch):
    queue = []
    enable(matrix, custom=True)
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    run(matrix)
    matrix.rules["avoid"].append(dict(label="Soy", terms=["soy"]))
    matrix.path.write_text(json.dumps(matrix.rules))
    run(matrix)
    work(matrix, queue)
    assert [len(req["rules"]) for req in matrix.calls] == [3, 1]
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed": 12}


def test_two_tabs_share_atomic_claim(matrix, monkeypatch):
    enable(matrix, custom=True)
    queue = []
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    gate = Barrier(2)

    def tab(_):
        with matrix.app.test_request_context("/"):
            session["user_id"] = "user-a"
            knowledge.snapshot()
            gate.wait(timeout=20)
            return jobs.schedule(["broth"], matrix.rules, manual=True, analyze=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(tab, [1, 2]))
    assert claims[0] == claims[1] and len(queue) == 1
    work(matrix, queue)
    assert len(matrix.calls) == 1


@pytest.mark.parametrize("change", ["disabled", "rules", "cancelled"])
def test_check_authority_after_response(matrix, monkeypatch, change):
    enable(matrix, custom=True)
    original = worker.research

    def change_while_busy(*args):
        result = original(*args)
        if change == "rules":
            save_rules(matrix, 1)
        elif change == "cancelled":
            job_service.cancel_job(knowledge.pending_jobs()[0])
        else:
            with matrix.app.app_context(), matrix.app.test_request_context("/"):
                session["user_id"] = "user-a"
                knowledge.settings(False)
        return result

    monkeypatch.setattr(worker, "research", change_while_busy)
    job = run(matrix)["jobs"][0]
    assert post(matrix, "progress", job=job)["status"] in ("cancelled", "cancel_requested")
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not knowledge.snapshot()["pairs"]


def test_queued_composition_never_substitutes_new_terms(studio, large_profile, tmp_path, monkeypatch):
    queue = []
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    check(studio, "Candy")
    (data_dir(tmp_path) / "food_rules.json").write_text(
        json.dumps({"avoid": [dict(label="Other", terms=["spice"])]})
    )
    work(studio, queue)
    assert not studio.calls


def test_composition_retry_resumes_validated_terms(studio, large_profile, monkeypatch):
    original = jobs.research

    def interrupted(names, terms):
        if studio.calls:
            raise TimeoutError()
        return original(names, terms)

    monkeypatch.setattr(jobs, "research", interrupted)
    check(studio, "Broth")
    assert len(studio.calls) == 1
    monkeypatch.setattr(jobs, "research", original)
    post(studio, "bulk", names=["Broth"], confirm_usage=True)
    assert [term for req in studio.calls for term in req["food_terms"]] == large_profile
    assert len(studio.usage) == 2


def test_large_or_rule_retry_keeps_every_term(matrix, monkeypatch):
    enable(matrix, custom=True)
    terms = [f"spice {i}" for i in range(57)]
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="Long", terms=terms + terms)])))
    original = worker.research

    def once(*args):
        if matrix.calls:
            raise TimeoutError()
        return original(*args)

    monkeypatch.setattr(worker, "research", once)
    job = run(matrix, names=["Bouillon cubes"])["jobs"][0]
    assert post(matrix, "progress", job=job)["status"] == "failed"
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"failed": 1, "missing": 2}
    monkeypatch.setattr(worker, "research", original)
    run(matrix, names=["Bouillon cubes"])
    sent = [term for req in matrix.calls for r in req["rules"] for term in r["terms"]]
    assert sorted(sent) == sorted(terms)
    assert all(len(r["terms"]) <= 25 for req in matrix.calls for r in req["rules"])
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed": 1, "missing": 2}
    assert not run(matrix, names=["Bouillon cubes"])["jobs"]


def test_adaptive_batch_packing_and_warm_cache(matrix):
    enable(matrix, custom=True)
    save_rules(matrix, 25)
    names = [f"Blend {i}" for i in range(25)]
    result = run(matrix, names=names + names)
    assert 0 < len(matrix.calls) < 25
    assert all(len(c["ingredients"]) * len(c["rules"]) <= worker.PAIR_LIMIT for c in matrix.calls)
    assert sum(len(c["ingredients"]) * len(c["rules"]) for c in matrix.calls) == 625
    assert len(matrix.usage) == len(matrix.calls)
    assert post(matrix, "progress", job=result["jobs"][0])["provider_requests"] == len(matrix.calls)
    warm = run(matrix, names=names)
    assert not warm["jobs"] and warm["scheduling"]["reused_pairs"] == 625


def test_stale_claim_recoverable_and_queue_pressure_explicit(matrix, monkeypatch):
    queue = []
    enable(matrix, custom=True)
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    monkeypatch.setattr(job_service, "queued_limit_per_owner_type", lambda: 1)
    run(matrix, names=["First"])
    second = run(matrix, names=["Second"])
    assert not second["jobs"] and second["scheduling"]["deferred"] == 1
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with knowledge.write() as db:
            db.execute("UPDATE requests SET started=0")
    run(matrix, names=["First"])
    assert len(queue) == 2
    work(matrix, queue)
    assert len(matrix.calls) == 1


def test_duplicate_occurrences_coverage_and_local_decisions(matrix):
    enable(matrix, custom=True)
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        groups = [dict(options=[dict(id="x", items=[dict(ingredient=n)])]) for n in ["Wheat", "wheat", "Rice"]]
        report = recipe_food_review.preview(groups)["assessment"]["matrix"]
        assert report["unique_ingredients"] == 2
        assert report["total"] == 9 and report["local_decisive"] >= 2
        assert report["eligible_pairs"] == 9
        assert report["ai_remaining"] == 9
        assert report["unresolved"] >= 0
    assert not matrix.calls


def test_rejected_personal_or_mixed_rule_is_local_only(matrix):
    enable(matrix, custom=True)
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="Private", terms=["soy", "my medication"])])))
    assert not run(matrix)["jobs"]
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"local_only": 3}
    assert not matrix.calls


def test_changed_authorization_between_pages_needs_fresh_confirmation(matrix):
    enable(matrix, custom=True)
    scope = preview(matrix)["assessment"]["scope_token"]
    save_rules(matrix, 3)
    response = matrix.client.post(
        API, json=dict(action="analyze", names=["broth"], scope_token=scope, confirm_usage=True)
    )
    assert response.status_code == 409 and not matrix.calls


def test_overlapping_categories_and_nested_changes(matrix):
    matrix.rules.update(require=[dict(label="Rice", terms=["rice"])], review=[dict(label="Milk", terms=["milk"])])
    matrix.path.write_text(json.dumps(matrix.rules))
    post(matrix, "settings", enabled=True, custom=True, consent=True, options=dict(analyze=True))
    original = dict(ingredients=[dict(ingredient="Soup", components=["water", "broth", "Broth"])])
    changed = dict(ingredients=[dict(ingredient="Soup", components=["stock", "broth"])])
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        jobs.on_import(original)
        assert {r["category"] for r in matrix.calls[0]["rules"]} == {"avoid", "review", "prefer", "require"}
        assert sum(len(req["ingredients"]) for req in matrix.calls) == 3
        calls = len(matrix.calls)
        jobs.on_import(original, original)
        jobs.on_import(changed, original)
        assert len(matrix.calls) == calls + 1
        assert matrix.calls[-1]["ingredients"] == [dict(index=0, name="stock")]
        jobs.on_import(dict(ingredients=[]), changed)
        assert len(matrix.calls) == calls + 1


@pytest.mark.parametrize("fault", ["invalid", "duplicate", "missing", "rate_limit"])
def test_bad_reply_fails_once_without_automatic_retry(matrix, monkeypatch, fault):
    enable(matrix, custom=True)
    original = jobs.throttled_chat_completion
    attempts = []

    def broken(*args, **kw):
        attempts.append(1)
        if fault == "rate_limit":
            from PushShoppingList.services.recipe_discovery import DiscoveryError

            raise DiscoveryError("Allowance reached", 429)
        response = original(*args, **kw)
        message = response.choices[0].message
        value = json.loads(message.content)
        if fault == "duplicate":
            value["checks"][-1] = value["checks"][0]
        if fault == "missing":
            value["checks"].pop()
        message.content = "{" if fault == "invalid" else json.dumps(value)
        return response

    monkeypatch.setattr(jobs, "throttled_chat_completion", broken)
    job = run(matrix, names=["Bouillon cubes"])["jobs"][0]
    progress = post(matrix, "progress", job=job)
    assert progress["status"] == "failed" and progress["provider_requests"] == 1
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not jobs.schedule(["bouillon cubes"], matrix.rules, context="peruvian", analyze=True)
        valid = {"duplicate": 1, "missing": 2}.get(fault, 0)
        assert len(knowledge.snapshot()["pairs"]) == valid
    assert attempts == [1]
    monkeypatch.setattr(jobs, "throttled_chat_completion", original)
    run(matrix, names=["Bouillon cubes"])
    assert len(matrix.calls[-1]["rules"]) == 3 - valid
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed": 3, "missing": 6}


def test_preview_pair_selection_only_narrows_admitted_work(matrix):
    enable(matrix, custom=True)
    report = preview(matrix)["assessment"]
    selection = report["matrix"]["plan"]
    assert "potatoes" not in selection
    assert "bouillon cubes" in selection
    one = {"bouillon cubes": selection["bouillon cubes"][:1]}
    params = dict(names=list(one), context=report["context"], scope_token=report["scope_token"], selection=one)
    estimate = post(matrix, "preflight", operation="analyze", **params)["estimate"]
    assert estimate["queued_pairs"] == estimate["eligible_pairs"] == 1 and not matrix.calls
    post(matrix, "analyze", confirm_usage=True, **params)
    assert len(matrix.calls) == 1 and len(matrix.calls[0]["rules"]) == 1
    assert not post(matrix, "analyze", confirm_usage=True, **params)["jobs"]
    assert matrix.client.post(API, json=dict(params, action="analyze", confirm_usage=True,
                              selection={"bouillon cubes":["unknown"]})).status_code == 400


def test_workspace_retry_browser(matrix, monkeypatch):
    """One bad cell, a fresh projection, then an explicitly confirmed single-cell retry."""
    enable(matrix, custom=True)
    original = jobs.throttled_chat_completion

    def invalid_sibling(*args, **kwargs):
        response = original(*args, **kwargs)
        if len(matrix.calls) > 1:
            return response
        message = response.choices[0].message
        body = json.loads(message.content)
        body["checks"][0].update(finding="potential_conflict", reason="invalid/text", verify="Check ingredient.")
        message.content = json.dumps(body)
        return response

    monkeypatch.setattr(jobs, "throttled_chat_completion", invalid_sibling)
    cookie = matrix.client.get_cookie(matrix.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_rule_workspace.cjs"
    result = run_browser(matrix.app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value, "retry": True})
    assert result == {"errors": [], "confirmed": 1}
    assert len(matrix.calls) == 2
    assert len(matrix.calls[-1]["ingredients"]) == len(matrix.calls[-1]["rules"]) == 1
    assert matrix.calls[0]["culinary_context"] == matrix.calls[1]["culinary_context"]


def test_no_full_history_scans_between_batches(matrix, monkeypatch):
    enable(matrix, custom=True)
    save_rules(matrix, 50)
    calls = []
    original = knowledge.snapshot

    def tracked(**kwargs):
        from flask import g

        if not g.get("ingredient_ai_snapshot") or kwargs.get("refresh"):
            calls.append(1)
        return original(**kwargs)

    monkeypatch.setattr(knowledge, "snapshot", tracked)
    run(matrix, names=[f"Blend {i}" for i in range(12)])
    assert len(matrix.calls) >= 17 and len(calls) < 6


def test_validated_part_survives_new_request_and_never_certifies_partial_rule(matrix, monkeypatch):
    enable(matrix, custom=True)
    terms = [f"spice {i}" for i in range(29)] + ["citric acid"]
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="Seasoning", terms=terms)])))
    original = worker.research

    def interrupt(*args):
        if matrix.calls:
            raise TimeoutError()
        return original(*args)

    monkeypatch.setattr(worker, "research", interrupt)
    run(matrix, names=["Bouillon cubes"])
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not knowledge.snapshot()["pairs"]
    monkeypatch.setattr(worker, "research", original)
    run(matrix, names=["Bouillon cubes"])
    cell = preview(matrix)["assessment"]["matrix"]["rows"][0]["checks"][0]
    assert cell["ai"]["coverage"] == "assessed" and cell["state"] == "potential_conflict"


def test_request_bytes_bound_and_no_partial_rules():
    specs = {str(i): dict(category="avoid", terms=[("芥" * 56) + str(j) for j in range(25)]) for i in range(14)}
    names = [f"Item {i}" for i in range(21)]
    seen = set()
    for batch, blocks in worker.batches(names, tuple(specs), specs):
        for subset, part in blocks:
            assert part is None
            assert len(json.dumps(list(subset.values()), ensure_ascii=False).encode()) <= worker.MAX_RULE_BYTES
            for name in batch:
                for key in subset:
                    assert (name, key) not in seen
                    seen.add((name, key))
    assert len(seen) == len(names) * len(specs)


def test_worker_redelivery_resumes_remaining_rules_without_repeating_composition(matrix, monkeypatch):
    queue = []
    messages = []
    enable(matrix, custom=True)
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    monkeypatch.setattr(worker, "PAIR_LIMIT", 2)
    original = jobs.throttled_chat_completion

    def capture(client, body, **kwargs):
        messages.append(body["messages"][0]["content"])
        return original(client, body, **kwargs)

    monkeypatch.setattr(jobs, "throttled_chat_completion", capture)
    run(matrix, names=["Broth"])
    job = queue[0]

    class Restart(BaseException):
        pass

    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        job_service.start_job(job["id"])
        with monkeypatch.context() as patch:
            research = worker.research

            def interrupt(*args):
                if messages:
                    raise Restart()
                return research(*args)

            patch.setattr(worker, "research", interrupt)
            with pytest.raises(Restart):
                jobs.run_assessment(job["id"], {})
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        jobs.run_assessment(job["id"], {})
    progress = post(matrix, "progress", job=job["id"])
    assert progress["status"] == "completed" and progress["provider_requests"] == 2
    assert [len(c["rules"]) for c in matrix.calls] == [2, 1]
    assert jobs.PROMPT in messages[0] and jobs.PROMPT not in messages[1]


def test_paged_assessment_browser(matrix):
    cookie = matrix.client.get_cookie(matrix.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(
        matrix.app,
        f"require({json.dumps(str(script.resolve()))})",
        {"name": cookie.key, "value": cookie.value, "scenario": "assessment-pages"},
    )
    assert not result["errors"] and not matrix.calls
    print("Report rendering", result["rendering"])
