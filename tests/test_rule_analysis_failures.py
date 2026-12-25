"""Offline regression tests. Run directly with python -I -S -B tests/test_rule_analysis_failures.py."""
import json
import sqlite3
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from types import ModuleType, SimpleNamespace as Record
from unittest.mock import Mock, patch


class AnalysisFailures(unittest.TestCase):
    def setUp(self):
        # Import only the workers and their pure helpers. Never initialize the app or SDK.
        package = ModuleType("offline_rules")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "PushShoppingList" / "services")]
        self.calls = Mock()
        self.usage = Mock()
        self.logger = Mock()
        self.service = Mock()
        self.cancelled = type("Cancelled", (Exception,), {})
        stubs = {
            "storage_service": Record(active_user_id=lambda: "owner"),
            "job_runtime_context": Record(model_value_for_env=lambda _: ("test", "")),
            "job_queue_service": Record(),
            "job_service": self.service,
            "food_rules_service": Record(load_food_rules=lambda: {}),
            "food_answers": Record(),
            "ingredient_relationships": Record(CHILD_FIELDS=(), catalog=lambda: ({}, {}),
                                               child_groups=lambda item: (), qualification=lambda item: ""),
            "product_food_checks": Record(CATEGORIES=["test"], configuration_conflicts=lambda *_: [],
                                         evaluate_product=lambda *_: dict(checks=[dict(outcome="unknown")])),
            "job_tasks": Record(JobCancelled=self.cancelled, ensure_not_cancelled=Mock()),
            "recipe_discovery": Record(DiscoveryError=type("Stopped", (Exception,), {}), check_allowance=Mock()),
            "recipe_extract_service": Record(openai_client_with_timeout=Mock(),
                                             build_openai_chat_payload=lambda *a, **kw: ({}, False, "test")),
            "openai_throttle_service": Record(throttled_chat_completion=self.calls),
            "openai_usage_service": Record(record_openai_usage=self.usage),
        }
        modules = {
            "offline_rules": package,
            "flask": Record(current_app=Record(logger=self.logger), g=Mock(), has_request_context=lambda: True),
        }
        modules.update({"offline_rules." + name: stub for name, stub in stubs.items()})
        isolated = patch.dict(sys.modules, modules)
        isolated.start()
        self.addCleanup(isolated.stop)
        with patch("os.getenv", lambda name, default=None: default):
            from offline_rules import ingredient_assessment_jobs as jobs, rule_analysis_jobs as worker

        self.names = [f"test {i}" for i in range(12)]
        self.checks = [dict(ingredient=i, rule=0, finding="no_indication", reason="", verify="") for i in range(12)]
        self.rows = [dict(index=i, category="Test", edges=[], variable=False, uncertain=False,
                          explanation="Synthetic.", confidence="medium") for i in range(12)]
        self.choice = Record(message=Record(content=None, refusal=None), finish_reason="stop")
        self.calls.return_value = Record(choices=[self.choice])
        payload = dict(ingredients=self.names, analyze=True, context="", model="test", scoped=True, custom=False)
        self.service.get_job.return_value = dict(id="job", user_id="owner", job_type=jobs.knowledge.TYPE,
                                                 input_payload=payload, status="running")
        # Exercise the real claim, publish, release and report paths on an in-memory database.
        def connect(*args, **kwargs):
            return sqlite3.connect("file:offline_rules?mode=memory&cache=shared", uri=True)

        self.addCleanup(connect().close)  # Hold the database across the worker's connections.
        jobs.knowledge.sqlite3 = Record(connect=connect, Error=sqlite3.Error)
        jobs.knowledge._path = Mock()
        jobs.knowledge._path.return_value.resolve.return_value.as_uri.return_value = "file:offline_rules"
        jobs.rule_analysis.specifications = lambda *_: {"r": dict(terms=["test"])}
        with jobs.knowledge.write() as db:
            db.execute("INSERT INTO settings VALUES (1,1,0)")
            for name in self.names:
                claim = jobs.knowledge.rule_claim("job", name)
                db.execute("INSERT INTO analysis_requests VALUES (?,?,?,?)", (claim, "job", "", '["r"]'))
                for key in (name, claim):
                    db.execute("INSERT INTO requests VALUES (?,?,?,?,?)", (key, "job", int(time.time()), "", 0))
        self.publish = worker._publish = Mock(wraps=worker._publish)
        self.release = jobs.release = Mock(wraps=jobs.release)
        self.jobs = jobs

    def coverage(self):
        data = self.jobs.knowledge.snapshot(refresh=True)
        return Counter(self.jobs.rule_analysis.pair_info(name, "", "r", data, True, allowed=True)["coverage"]
                       for name in self.names)

    def run_worker(self):
        self.jobs.run_assessment("job", {})

    def check_failure(self, expected, raw=None):
        self.choice.message.content = raw if raw is not None else json.dumps(
            dict(checks=self.checks, assessments=self.rows))
        self.run_worker()
        self.calls.assert_called_once()
        self.publish.assert_not_called()
        self.service.complete_job.assert_not_called()
        self.service.fail_job.assert_called_once()
        _, error, counts = self.service.fail_job.call_args.args
        self.release.assert_called_once_with("job", error)
        self.assertEqual(counts, dict(assessed=0, provider_requests=1))
        self.assertEqual(self.coverage(), {"failed": 12})
        self.assertNotIn("private-marker", error + str(self.logger.mock_calls))
        self.assertTrue(error.startswith("AI assessment incomplete."))
        self.assertIn(expected, error)

    def test_request_failure(self):
        self.calls.side_effect = RuntimeError("private-marker")
        self.check_failure("request")
        self.usage.assert_not_called()

    def test_recording_failure(self):
        self.usage.side_effect = RuntimeError("private-marker")
        self.check_failure("record")

    def test_invalid_json(self):
        self.check_failure("JSON", "private-marker")
        self.usage.assert_called_once()

    def test_rule_only_report_refresh_keeps_only_current_fixed_messages(self):
        analysis = self.jobs.rule_analysis
        analysis.key = lambda *_: "r"
        analysis.permitted = lambda _: True
        items = [dict(options=[dict(id="a", items=self.names)])]

        def refresh():
            self.jobs.knowledge.g.get.return_value = None
            return analysis.matrix(items, {"test": [dict(people=[], terms=["test"])]}, Record(names=lambda _: ""), {})

        with self.jobs.knowledge.write() as db:
            db.execute("DELETE FROM requests WHERE name NOT LIKE '@%'")
        self.check_failure("JSON", "{")
        expected = self.service.fail_job.call_args.args[1]
        self.assertEqual(refresh().get("failures"), [expected])
        with analysis.using("other"):
            self.assertFalse(refresh().get("failures"))
        with self.jobs.knowledge.write() as db:
            db.execute("UPDATE requests SET error=?", (expected + " private-marker",))
        self.assertNotIn("private-marker", json.dumps(refresh()))
        self.assertFalse(refresh().get("failures"))

    def test_actual_response_content_is_never_an_error_category(self):
        self.choice.finish_reason = "private-marker"
        self.check_failure("unreadable", '{"private-marker":true}')

    def test_missing_check(self):
        self.checks.pop()
        self.check_failure("coverage")

    def test_duplicate_check(self):
        self.checks[-1] = self.checks[0]
        self.check_failure("coverage")

    def test_one_contradictory_check(self):
        self.checks[-1]["reason"] = "private-marker"
        self.check_failure("rule check")

    def test_one_invalid_composition(self):
        self.rows[-1]["explanation"] = "private-marker guaranteed"
        self.check_failure("composition")

    def test_refusal(self):
        # Even parseable content is not usable alongside an explicit refusal.
        self.choice.message.refusal = "private-marker"
        self.check_failure("declined")

    def test_empty_choices(self):
        self.calls.return_value.choices = []
        self.check_failure("unreadable")

    def test_filtered_response(self):
        self.choice.finish_reason = "content_filter"
        self.check_failure("declined")

    def test_truncated_json(self):
        self.choice.finish_reason = "length"
        self.check_failure("output limit", "{")

    def test_output_limit_with_parseable_body(self):
        self.choice.finish_reason = "length"
        self.check_failure("output limit")

    def test_local_save_failure(self):
        self.publish.side_effect = RuntimeError("private-marker")
        self.choice.message.content = json.dumps(dict(checks=self.checks, assessments=self.rows))
        self.run_worker()
        self.publish.assert_called_once()
        self.service.fail_job.assert_called_once()
        message = self.service.fail_job.call_args.args[1]
        self.assertIn("validated results", message)
        self.assertNotIn("private-marker", message + str(self.logger.mock_calls))
        self.assertEqual(self.coverage(), {"failed": 12})

    def test_failure_preserves_previously_published_batch(self):
        self.jobs.knowledge.BATCH = 6
        first = json.dumps(dict(checks=self.checks[:6], assessments=self.rows[:6]))
        self.calls.side_effect = [Record(choices=[Record(message=Record(content=raw))]) for raw in (first, "{")]
        self.run_worker()
        self.assertEqual(self.calls.call_count, 2)
        self.publish.assert_called_once()
        _, error, counts = self.service.fail_job.call_args.args
        self.assertIn("JSON", error)
        self.assertEqual(counts, dict(assessed=6, provider_requests=2))
        self.assertEqual(self.coverage(), {"assessed": 6, "failed": 6})

    def test_cancelled_job_stays_cancelled(self):
        self.calls.side_effect = self.cancelled()
        with self.assertRaises(self.cancelled):
            self.run_worker()
        self.release.assert_called_once_with("job", "Assessment cancelled")
        self.service.fail_job.assert_not_called()
        self.publish.assert_not_called()

    def test_success(self):
        self.assertEqual(self.coverage(), {"pending": 12})
        self.choice.message.content = json.dumps(dict(checks=self.checks, assessments=self.rows))
        self.run_worker()
        self.calls.assert_called_once()
        self.usage.assert_called_once()
        self.publish.assert_called_once()
        self.release.assert_not_called()
        self.service.complete_job.assert_called_once_with("job", dict(assessed=12, provider_requests=1))
        self.assertEqual(self.coverage(), {"assessed": 12})


if __name__ == "__main__":
    unittest.main()
