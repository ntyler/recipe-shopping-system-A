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


class OfflineRules(unittest.TestCase):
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
            "dietary_preferences": Record(HEALTH=(), classify=lambda _: None),
            "ingredient_relationships": Record(CHILD_FIELDS=(), DECLARATIONS=(), catalog=lambda: ({}, {}),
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

        self.jobs = jobs
        self.worker = worker
        self.names = [f"test {i}" for i in range(12)]
        self.checks = [dict(ingredient=i, rule=0, finding="no_indication", reason="", verify="") for i in range(12)]


class RuleValidation(OfflineRules):
    """Pure synthetic checks. No job, assessment, database, or client."""

    def test_retry_reduces_single_rule_batch(self):
        batches = list(self.worker.batches(self.names, ["r"], {"r": {"terms": ["sample"]}}, retry=True))
        self.assertEqual([len(names) for names, _ in batches], [6, 6])

    def validate_last(self, last):
        return self.worker.validate({"checks": self.checks[:-1] + [last]}, self.names, ["r"], False)

    def assert_rejected(self, last, category):
        with self.assertRaises(self.worker.InvalidResponse) as caught:
            self.validate_last(last)
        message = self.worker.failure_message(Record(analysis_stage="checks"), caught.exception)
        self.assertEqual(caught.exception.category, category)
        self.assertEqual(message, self.worker.FAILURE_MESSAGES[category])
        self.assertNotIn("private-marker", message)

    def test_first_rejection_is_specific_and_fixed(self):
        positive = dict(self.checks[-1], finding="verify", reason="The process may vary by site.",
                        verify="Ask the supplier about processing.")
        for change, category in [
            (dict(extra="private-marker"), "check_fields"),
            (dict(ingredient=True), "check_index"),
            (dict(rule=1), "check_index"),
            (dict(ingredient=12), "check_index"),
            (dict(finding="private-marker"), "check_finding"),
            (dict(reason=None), "check_type"),
            (dict(verify="x" * 261), "check_length"),
            (dict(reason=" \t "), "check_blank"),
            (dict(reason="Step A and/or step B may vary by site."), "check_slash"),
            (dict(verify="Check the certification scope."), "check_claim"),
            (dict(reason="private-marker@example.invalid"), "check_restricted"),
            (dict(reason=""), "check_required"),
            (dict(verify=""), "check_required"),
            (dict(finding="no_indication", reason="private-marker"), "check_negative"),
            (dict(ingredient=0), "coverage"),
        ]:
            with self.subTest(category=category):
                self.assert_rejected(dict(positive, **change), category)
        self.calls.assert_not_called()
        self.usage.assert_not_called()

    def test_spacing_cannot_hide_an_assurance(self):
        for field in ("reason", "verify"):
            for text in ("No risk.", "No   risk.", "No\trisk.", "No\nrisk.", "No\u00a0risk."):
                row = dict(self.checks[-1], finding="verify", reason="The process may vary by site.",
                           verify="Ask about processing.")
                row[field] = text
                self.assert_rejected(row, "check_claim")

    def test_inclusive_alternative_in_words_and_limits(self):
        last = dict(self.checks[-1], finding="verify", reason="Step A, step B, or both may vary by site.",
                    verify="x" * 260)
        pairs, _ = self.validate_last(last)
        self.assertEqual(len(pairs), 12)
        self.assertEqual(pairs[self.names[-1], "r"]["reason"], last["reason"])
        self.assertEqual(pairs[self.names[-1], "r"]["finding"], "verify")
        self.assertEqual(pairs[self.names[0], "r"]["finding"], "no_indication")

    def test_request_explains_local_constraints_in_both_modes(self):
        for combined in (False, True):
            fields = self.worker.request_fields(self.names, {"r": dict(terms=["private-marker"])}, "", combined)
            instructions = fields["messages"][0]["content"]
            self.assertNotIn("private-marker", instructions)
            for phrase in ("12 checks", "0 through 11", "rule index 0", "slashes", "or both", '""'):
                self.assertIn(phrase, instructions)

    def test_batch_instructions_use_local_indices(self):
        for items, rules, phrases in (
            (1, 1, ("exactly 1 check.", "ingredient index 0", "rule index 0")),
            (3, 2, ("exactly 6 checks.", "ingredient indices 0 through 2", "rule indices 0 through 1")),
            (2, 0, ("exactly 0 checks.",)),
        ):
            specs = {str(i): dict(terms=["test"]) for i in range(rules)}
            fields = self.worker.request_fields(self.names[:items], specs, "", True)
            instructions = fields["messages"][0]["content"]
            for phrase in phrases:
                self.assertIn(phrase, instructions)
            self.assertNotIn("through -1", instructions)

    def test_malformed_and_uncertain_checks_cannot_become_negative_findings(self):
        for finding in ("potential_conflict", "cross_contact", "verify"):
            self.assert_rejected(dict(self.checks[-1], finding=finding), "check_required")
        self.assert_rejected(dict(self.checks[-1], verify="Check the label."), "check_negative")
        for finding in ("unknown", "verify"):
            row = dict(self.checks[-1], finding=finding, reason="Unknown.", verify="Check the label.")
            pairs, _ = self.validate_last(row)
            self.assertEqual(pairs[self.names[-1], "r"]["finding"], "unknown")

    def test_eligible_rules_and_report_occurrences_are_different_counts(self):
        analysis = self.jobs.rule_analysis
        from offline_rules import product_food_checks as local
        rules = {"test": [dict(terms=["alpha"], people=[]), dict(terms=["alpha", "beta"], people=[])]}
        local.evaluate_product = lambda *_: dict(checks=[dict(outcome="unknown") for _ in rules["test"]])
        items = [dict(options=[dict(id="a", items=self.names)])]
        with patch.object(analysis.allergen_mapping, "topic", lambda t: t == "alpha"):
            self.assertEqual(len(analysis.specifications(rules, custom=False)), 1)
            self.assertEqual(len(analysis.specifications(rules, custom=True)), 2)
            self.jobs.knowledge.snapshot = lambda: dict(custom=False, enabled=True)
            report = analysis.matrix(items, rules, Record(names=lambda _: ""), {})
        self.assertEqual(report["total"], 24)
        self.assertEqual(report["eligible_pairs"], 12)
        self.assertEqual(report["counts"], {"missing": 12, "local_only": 12})

    def test_custom_permission_does_not_admit_a_restricted_alternative(self):
        analysis = self.jobs.rule_analysis
        rules = {"test": [dict(terms=["alpha", "private-marker@example.invalid"])]}
        with patch.object(analysis.allergen_mapping, "topic", lambda t: t == "alpha"):
            self.assertEqual(analysis.specifications(rules, custom=True), {})


class AnalysisFailures(OfflineRules):
    def setUp(self):
        super().setUp()
        jobs, worker = self.jobs, self.worker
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

    def check_partial(self, expected, valid, complete, composition=12):
        self.choice.message.content = json.dumps(dict(checks=self.checks, assessments=self.rows))
        self.run_worker()
        self.calls.assert_called_once()
        self.service.complete_job.assert_not_called()
        self.service.fail_job.assert_called_once()
        _, error, counts = self.service.fail_job.call_args.args
        self.assertIn(expected, error)
        self.assertNotIn("private-marker", error + str(self.logger.mock_calls))
        self.assertEqual(counts, dict(assessed=complete, provider_requests=1))
        self.assertEqual(self.coverage(), +Counter(assessed=valid, failed=12-valid))
        with self.jobs.knowledge.read() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM assessments").fetchone()[0], composition)
            self.assertEqual(db.execute("SELECT count(*) FROM analysis_requests").fetchone()[0], 12-valid)

    def test_missing_check(self):
        self.checks.pop()
        self.check_partial("coverage", 11, 11)

    def test_duplicate_check(self):
        self.checks[-1] = self.checks[0]
        self.check_partial("coverage", 10, 10)

    def test_one_contradictory_check(self):
        self.checks[-1]["reason"] = "private-marker"
        self.check_partial("rule check", 11, 11)

    def test_out_of_range_identifier_is_not_reassigned(self):
        self.checks[-1]["ingredient"] = 12
        self.check_partial("index", 11, 11)

    def test_invalid_sibling_in_same_row(self):
        more = [dict(c, rule=1) for c in self.checks]
        more[1]["finding"] = "unsafe"
        pairs, _ = self.worker._independent_results({"checks": self.checks + more}, self.names, ["a", "b"], False)
        self.assertEqual(len(pairs), 23)
        self.assertNotIn((self.names[1], "b"), pairs)
        self.assertIn((self.names[1], "a"), pairs)

    def test_one_invalid_composition(self):
        self.rows[-1]["explanation"] = "private-marker guaranteed"
        self.check_partial("composition", 12, 11, composition=11)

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
