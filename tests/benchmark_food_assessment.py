"""Run explicitly with pytest -s tests/benchmark_food_assessment.py. No external AI."""
import gc
import json
import sqlite3
import sys
from time import perf_counter

import pytest
from flask import g, session

from PushShoppingList.services import ingredient_assessment_jobs as jobs, ingredient_assessments as knowledge
from PushShoppingList.services import recipe_food_review, job_service, job_tasks
from test_rule_analysis import matrix, studio, wheat_recipe, reviewed, recipe_client, rules_app, enable


def memory(obj):
    """Approximate retained Python object size, counting shared references once."""
    seen = set()

    def size(value):
        if id(value) in seen:
            return 0
        seen.add(id(value))
        total = sys.getsizeof(value)
        if isinstance(value, dict):
            total += sum(size(k) + size(v) for k, v in value.items())
        elif isinstance(value, (list, tuple, set)):
            total += sum(map(size, value))
        return total

    return round(size(obj) / 1048576, 2)


@pytest.mark.parametrize("n,r", [(10, 10), (25, 25), (50, 50), (100, 100), (250, 100), (500, 200)])
def test_workload(matrix, monkeypatch, n, r):
    rules = {"avoid": [dict(label=f"Topic {i}", terms=[f"spice {i}"]) for i in range(r)]}
    matrix.path.write_text(json.dumps(rules))
    enable(matrix, custom=True)
    names = [f"blend {i}" for i in range(n)]
    groups = [dict(options=[dict(id="main", items=[dict(ingredient=name)])]) for name in names]
    stats = dict(n=n, r=r, calls=0, sql=0, scans=0, input_bytes=0, output_bytes=0)
    connect = sqlite3.connect
    generate = jobs.throttled_chat_completion

    def trace(sql):
        stats["sql"] += 1
        if "FROM rule_analysis" in sql and "WHERE" not in sql:
            stats["scans"] += 1

    def observe(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if "ingredient_assessments.sqlite3" in str(path):
            db.set_trace_callback(trace)
        return db

    def measured(client, body, **kwargs):
        result = generate(client, body, **kwargs)
        stats["calls"] += 1
        stats["input_bytes"] += len(json.dumps([body["messages"], body["response_format"]]).encode())
        stats["output_bytes"] += len(result.choices[0].message.content.encode())
        matrix.calls.clear()
        matrix.usage.clear()
        if stats["calls"] % 500 == 0:
            print("checkpoint", n, stats["calls"], round(perf_counter() - start, 2), flush=True)
        return result

    monkeypatch.setattr(sqlite3, "connect", observe)
    monkeypatch.setattr(jobs, "throttled_chat_completion", measured)
    # Isolate the assessment DB and worker from queue transport and dashboard polling.
    monkeypatch.setattr(job_service, "update_job_progress", lambda *a, **k: None)
    monkeypatch.setattr(job_tasks, "ensure_not_cancelled", lambda job: None)
    queue = []
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        # Simulate the authenticated request after the app's identity middleware.
        g.session_identity_validated = True
        g.authenticated_user_id = "user-a"
        start = perf_counter()
        estimate = jobs.preflight(names, rules, analyze=True)
        stats["preflight_ms"] = round((perf_counter() - start) * 1000)
        assert not queue and not stats["calls"]
        stats["preflight_scans"] = stats["scans"]
        stats["sql"] = stats["scans"] = 0
        g.pop("ingredient_ai_snapshot", None)
        gc.collect()
        start = perf_counter()
        report = recipe_food_review.preview(groups)["assessment"]["matrix"]
        stats["local_ms"] = round((perf_counter() - start) * 1000)
        stats["matrix_mib"] = memory(report)
        assert report["total"] == n * r
        del report
        print("local", stats, flush=True)
        start = perf_counter()
        ids = jobs.schedule(names, rules, manual=True, analyze=True)
        assert len(ids) == len(queue) == 1
        job_service.start_job(ids[0])
        jobs.run_assessment(ids[0], queue[0]["input_payload"])
        stats["worker_ms"] = round((perf_counter() - start) * 1000)
        assert job_service.get_job(ids[0])["status"] == "completed"
        assert stats["calls"] == estimate["provider_requests"] > 0
        start = perf_counter()
        assert not jobs.schedule(names, rules, manual=True, analyze=True)
        stats["warm_ms"] = round((perf_counter() - start) * 1000)
        stats["covered"] = len(knowledge.snapshot()["pairs"])
        print("BENCH", json.dumps(stats), flush=True)
        assert stats["covered"] == n * r
