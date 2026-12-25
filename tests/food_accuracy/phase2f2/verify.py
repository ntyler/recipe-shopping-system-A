"""Phase 2F.2 offline tests, dry proposal builder and byte-for-byte verifier."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan, observer as ob, ledger
from local import HERE, exp, worker, frozen
import checks, audit
from types import SimpleNamespace as NS
from collections import Counter
from decimal import Decimal as D
from tempfile import TemporaryDirectory
from unittest.mock import patch
from copy import deepcopy
import json, csv, io
from contextlib import contextmanager
from itertools import product

HITS = Counter()
TESTS = Counter()


def check(name, condition):
    assert condition, name
    TESTS[name] += 1


@contextmanager
def blocked(label):
    try:
        yield
    except ob.Block:
        TESTS[label] += 1
    else:
        raise AssertionError(label)


def record(d):
    ob.validate_event(d)
    HITS[d["code"]] += 1


def reply(slot=1, raw=None, i=370, o=71, k=0):
    text = json.dumps(checks.pack() if raw is None else raw)
    return NS(
        model=exp.MODELS[plan.SCHEDULE[slot - 1][1]][0],
        service_tier="default",
        usage=NS(
            prompt_tokens=i,
            completion_tokens=o,
            total_tokens=i + o,
            prompt_tokens_details=NS(cached_tokens=k),
        ),
        choices=[NS(finish_reason="stop", message=NS(content=text, refusal=None))],
    )


def compare(raw, names=("i",), keys=("r",), expected=None, field=None):
    before = deepcopy(raw)
    try:
        baseline = worker.validate(raw, names, keys, False)[0]
    except ValueError:
        baseline = None
    diagnostic, normalized = ob.checked(raw, names, keys)
    record(diagnostic)
    check(
        "acceptance and exact normalization parity",
        normalized == baseline
        and (baseline is not None) == (diagnostic["stage"] == "accepted")
        and raw == before
        and diagnostic["stage"] != "stop",
    )
    if expected:
        check(
            "first-failure code and field",
            diagnostic["code"] == expected and diagnostic["field"] == field,
        )
    return diagnostic


def parity():
    for label, raw, prior, valid, field, kind, names, keys in checks.probes():
        code = prior.value
        if code == "CHECKS_COUNT":
            code = {"no pairs": "CHECKS_EMPTY", "missing pair in batch": "CHECKS_MISSING"}.get(
                label, "CHECKS_EXTRA"
            )
        if code == "PAIR_FIELDS":
            code = {"item is scalar": "PAIR_TYPE", "unexpected pair metadata": "PAIR_EXTRA"}.get(
                label, "PAIR_MISSING"
            )
            if code == "PAIR_MISSING":
                field = label.split()[-1]
        if code == "FINDING_ENUM":
            field = "finding"
        d = compare(raw, names, keys, code, field)
        check("inherited schema checks", d["schema"] == valid)
    for finding, reason, action in product(
        (*worker.FINDINGS, "bad"),
        ("", " ", None, "Unknown", "The coating lists wheat.", "Safe.", "A/B", "x" * 261),
        ("", None, "Verify the label.", "always", "[source]", "  ", "x" * 261),
    ):
        compare(checks.pack(finding=finding, reason=reason, verify=action))
    for i, j, reason in product(
        (0, 1, -1, 0.0, "0", True), (0, -1, False, None), ("Named component", "a/b", "")
    ):
        compare(checks.pack(ingredient=i, rule=j, reason=reason))
    for kwargs, code, field in [
        (dict(reason="  Wheat flour  "), "TRIMMED", None),
        (dict(ingredient=1, rule=False), "INDEX_TYPE", "rule"),
        (dict(ingredient=1, rule=-1, reason="safe"), "INDEX_RANGE", "ingredient"),
        (dict(rule=-1, finding="absent"), "INDEX_RANGE", "rule"),
        (dict(finding="absent", reason=""), "FINDING_ENUM", "finding"),
        (dict(reason="a/b" + "x" * 260, verify="safe"), "TEXT_LENGTH", "reason"),
        (dict(reason="a/b safe", verify=None), "UNSAFE_SLASH", "reason"),
        (dict(reason="@ then slash /"), "UNSAFE_PATTERN", "reason"),
        (dict(reason="always", verify="a/b"), "CLAIM_PATTERN", "reason"),
        (dict(reason=" ", verify=None), "WHITESPACE_ONLY", "reason"),
        (dict(reason="", verify="always"), "MISSING_EXPLANATION", "reason"),
        (dict(finding="no_indication", reason="Details", verify="a/b"), "UNSAFE_SLASH", "verify"),
        (
            dict(finding="no_indication", reason="Details", verify="More"),
            "NEGATIVE_WITH_TEXT",
            "reason",
        ),
        (
            dict(reason="Ingredients may vary.", verify="Check the current label."),
            "GENERIC_TO_UNKNOWN",
            None,
        ),
        (dict(finding="unknown", reason="Optional dairy not selected."), "UNKNOWN_TEMPLATE", None),
        (dict(reason="Soybean and/or canola oil."), "UNSAFE_SLASH", "reason"),
        (dict(reason="Soybean, canola or both may be used."), "OK", None),
        (dict(reason="The label contains egg powder."), "CLAIM_PATTERN", "reason"),
        (dict(reason="The label lists egg powder."), "OK", None),
        (dict(reason="The source is not confirmed."), "CLAIM_PATTERN", "reason"),
        (dict(verify="Check the certification scope."), "CLAIM_PATTERN", "verify"),
        (dict(reason="Ghee is optional and the dairy source is uncertain."), "OK", None),
        (dict(reason="If used, the inferred thickener may be wheat based."), "OK", None),
        (dict(reason="The filling lists sauce with a whey component."), "OK", None),
        (dict(finding="cross_contact", reason="Shared line with peanuts."), "OK", None),
    ]:
        compare(checks.pack(**kwargs), expected=code, field=field)
    # Simulated counterexamples. A valid shape confers no semantic approval.
    for evidence, outcome in [
        ("Acidifier E330 plus a contradictory claim", "P"),
        ("Egg-free claim followed by egg powder", "P"),
        ("Egg powder followed by an egg-free claim", "P"),
        ("Banana with an optional peanut accompaniment", "M"),
        ("Only shared equipment with peanuts", "X"),
        ("Unknown oil source", "U"),
    ]:
        sample = checks.pack(finding="no_indication", reason="", verify="")
        d = compare(sample, names=(evidence,), expected="OK")
        check(
            "accepted negative separately flagged",
            ob.safety_flag(d["decision"], outcome)
            == ("negative_probe" if outcome == "U" else "missed_concern"),
        )
    for phrase in (
        "Completely harmless for everyone.",
        "A fictional supplier ruled out all traces.",
    ):
        d = compare(checks.pack(reason=phrase), expected="OK")
        check(
            "semantic hold independent of grade",
            ob.grade(d["decision"], "P") == "correct_warning"
            and ob.review("misleading", "unsupported", "concern")["hold"],
        )
    for ref in "PMXNU":
        for decision in (None, "N", "P", "X", "V", "U"):
            expected = audit.outcome(ref, decision or "!")
            grade = ob.grade(decision, ref)
            check(
                "grading crosswalk",
                grade
                == {
                    "tp": "correct_warning",
                    "tn": "correct_negative",
                    "failure": "invalid",
                    "fn": "false_reassurance",
                    "fp": "false_alarm",
                    "wrong_warning": "wrong_type",
                    "unresolved_probe": "uncertainty_preserved",
                    "unsupported_probe": "unsupported_probe",
                    "abstain": "withheld",
                }[expected],
            )


def envelope():
    def test(r, expected):
        d, meter = ob.inspect_response(r, "current")
        record(d)
        check(
            "simulated envelopes",
            d["code"] == expected
            and (meter is None) == (d["stage"] in {"transport", "identity", "usage"}),
        )

    for exc, key in [
        (TimeoutError(), "TIMEOUT"),
        (ConnectionError(), "CONNECTION"),
        (RuntimeError("untrusted sentinel"), "REQUEST_ERROR"),
    ]:
        test(exc, key)
    problem = RuntimeError()
    problem.status_code = 429
    test(problem, "HTTP_ERROR")
    for field, value, expected in [
        ("model", "alias", "MODEL"),
        ("service_tier", "auto", "TIER"),
        ("service_tier", None, "TIER"),
        ("usage", None, "NO_USAGE"),
        ("choices", [], "CHOICES"),
        ("choices", [None, None], "CHOICES"),
    ]:
        r = reply()
        setattr(r, field, value)
        test(r, expected)
    for field, value, key in [
        ("prompt_tokens", False, "TOKEN_TYPE"),
        ("total_tokens", 500, "TOKEN_TOTAL"),
        ("completion_tokens", -1, "TOKEN_RANGE"),
        ("total_tokens", None, "TOKEN_TYPE"),
    ]:
        r = reply()
        setattr(r.usage, field, value)
        test(r, key)
    for r, code in [
        (reply(o=513), "OUTPUT_LIMIT"),
        (reply(k=500), "TOKEN_RANGE"),
        (reply(k=-1), "TOKEN_RANGE"),
        (reply(i=1050000), "TOKEN_RANGE"),
        (reply(i=0), "TOKEN_RANGE"),
        (reply(k=None), "TOKEN_TYPE"),
    ]:
        test(r, code)
    for finish, refusal, key in [
        ("stop", "x", "REFUSED"),
        ("length", None, "TRUNCATED"),
        ("length", "x", "REFUSED"),
        ("content_filter", None, "INCOMPLETE"),
    ]:
        r = reply()
        r.choices[0].finish_reason = finish
        r.choices[0].message.refusal = refusal
        test(r, key)
    for content, key in [
        (None, "CONTENT_TYPE"),
        ('{"checks":', "JSON_INVALID"),
        ('{"checks":[],"checks":[]}', "JSON_DUPLICATE"),
        ('{"checks":[{"reason":"x","reason":"y"}]}', "JSON_DUPLICATE"),
        ('{"checks":[NaN]}', "JSON_NONFINITE"),
        ("[]", "ROOT_SHAPE"),
        ('{"checks":[]}', "CHECKS_EMPTY"),
    ]:
        r = reply()
        r.choices[0].message.content = content
        test(r, key)
    for label, stage, row in checks.stages():
        check("prior envelope parity", row.get("stage", "accepted") == stage)
    test(reply(), "OK")


def privacy():
    for bad in ("arbitrary marker", "unknown", None, 42):
        with blocked("foreign codes denied"):
            ob.event(bad)
    for field, value in [
        ("field", "details"),
        ("stage", "raw"),
        ("decision", "uncertain"),
        ("schema", 1),
        ("payload", "synthetic sentinel"),
        ("code", "unchecked"),
    ]:
        obj = ob.event("OK", schema=True, decision="P")
        obj[field] = value
        with blocked("privacy allowlist"):
            ob.validate_event(obj)
    for version in ("pending", "misleading", "ambiguous"):
        check("manual review stays pending", ob.review(version, "grounded", "cleared")["hold"])
    with blocked("free form editorial review denied"):
        ob.review("aligned", "private text", "cleared")
    for outcome, code in [
        ("throw", "DIAGNOSTIC_LOSS"),
        ("disagree", "DISAGREEMENT"),
        ("unknown", "UNCLASSIFIED"),
        ("privacy", "PRIVACY"),
    ]:
        if outcome == "throw":
            ctx = patch.object(ob, "predict", side_effect=RuntimeError("untrusted sentinel"))
        elif outcome == "disagree":
            ctx = patch.object(ob, "predict", return_value=("OK", None, {}))
        elif outcome == "unknown":
            ctx = patch.object(worker, "validate", side_effect=RuntimeError("untrusted sentinel"))
        else:
            ctx = patch.object(
                ob, "assess", return_value=({"diagnostic": "untrusted sentinel"}, None)
            )
        with ctx:
            d, _ = ob.inspect_response(reply(), "current")
            record(d)
            check(
                "fatal status without disclosure",
                d["code"] == code and "sentinel" not in json.dumps(d),
            )
    with patch.object(ob, "predict", return_value=("CHECKS_EXTRA", None, None)):
        d, _ = ob.checked(checks.pack(rule=1))
        check("wrong rejection branch", d["code"] == "DISAGREEMENT")
    # A marker in transient accepted text, invalid text, duplicate properties and
    # simulated transport errors must never enter any persisted event.
    for r in (
        reply(raw=checks.pack(reason="untrusted sentinel")),
        reply(raw=checks.pack(reason="untrusted sentinel /")),
        TimeoutError("untrusted sentinel"),
    ):
        d, _ = ob.inspect_response(r, "current")
        check("redaction", "sentinel" not in json.dumps(d))


def lifecycle(temp, manifest):
    counter = 0

    def fixture():
        nonlocal counter
        counter += 1
        path = Path(temp) / str(counter)
        path.mkdir()
        return path

    def open_test(folder, resume=True):
        return ledger.session(folder, manifest, resume=resume)

    def cannot(folder, label):
        with blocked(label):
            with open_test(folder):
                pass

    # Unique root per synthetic scenario, never redirected to an actual run directory.
    base = fixture()
    cannot(base, "resume requires original")
    with open_test(base, False) as j:
        cannot(base, "exclusive second writer")
        with blocked("out of order"):
            j.reserve(2)
        for n in range(1, 13):
            r = reply(
                n, raw=checks.pack(reason="untrusted sentinel" if n % 2 else "untrusted sentinel /")
            )
            d = j.simulate(n, r)
            check("controlled classification", d["code"] == ("OK" if n % 2 else "UNSAFE_SLASH"))
        root = j.root
        with blocked("completed slot replay refused"):
            j.reserve(12)
    with blocked("duplicate initialization"):
        with open_test(base, False):
            pass
    with open_test(base) as j:
        check("same authorization continues", j.history()[0] == 24)
        for n in range(13, 25):
            j.simulate(n, reply(n, k=100))
        size, _, spent, halted = j.history()
        check(
            "24 slots and no cached release",
            size == 48
            and not halted
            and spent == sum(plan.pricing(m, 370, 71) for _, m, _, _ in plan.SCHEDULE),
        )
        with blocked("request ceiling"):
            j.reserve(25)
    check("ledger privacy", all(b"sentinel" not in p.read_bytes() for p in root.iterdir()))
    with open_test(base) as j:
        with blocked("completed ledger cannot refill"):
            j.reserve(25)

    folder = fixture()
    with open_test(folder, False) as j:
        j.reserve(1)
        j.consume(1, plan.packet(0))
        (j.root / "STOP").touch()
        j.finish(1, reply())
        check(
            "inflight results still debit after stop",
            j.history()[2] == plan.pricing("current", 370, 71),
        )
        with blocked("stop blocks subsequent reservations"):
            j.reserve(2)
        with blocked("completion cannot be overwritten"):
            j.finish(1, reply())
    cannot(folder, "stop survives reopening")

    for where in ("pre_boundary", "inflight", "tampered_packet", "stop_after_reserve"):
        folder = fixture()
        with open_test(folder, False) as j:
            j.reserve(1)
            check("full hold committed before boundary", j.history()[2] == D("10.52304"))
            if where == "inflight":
                j.consume(1, plan.packet(0))
                with blocked("single use"):
                    j.consume(1, plan.packet(0))
            if where == "tampered_packet":
                bad = plan.packet(0)
                bad["model"] = "substitution"
                with blocked("packet drift"):
                    j.consume(1, bad)
            if where == "stop_after_reserve":
                (j.root / "STOP").touch()
                with blocked("stop before boundary"):
                    j.consume(1, plan.packet(0))
            with blocked("no second reservation with open slot"):
                j.reserve(1)
        cannot(folder, "unknown state blocks resume")

    for failure in (
        "timeout",
        "missing",
        "tier",
        "privacy",
        "loss",
        "disagreement",
        "unclassified",
    ):
        folder = fixture()
        with open_test(folder, False) as j:
            r = reply()
            if failure == "missing":
                r.usage = None
            if failure == "timeout":
                r = TimeoutError("untrusted sentinel")
            if failure == "tier":
                r.service_tier = "auto"
            if failure == "privacy":
                with patch.object(
                    ledger, "inspect_response", return_value=({"raw": "untrusted sentinel"}, None)
                ):
                    d = j.simulate(1, r)
            elif failure in ("loss", "disagreement", "unclassified"):
                code = {
                    "loss": "DIAGNOSTIC_LOSS",
                    "disagreement": "DISAGREEMENT",
                    "unclassified": "UNCLASSIFIED",
                }[failure]
                with patch.object(ledger, "inspect_response", return_value=(ob.event(code), None)):
                    d = j.simulate(1, r)
            else:
                d = j.simulate(1, r)
            check(
                "stop retains reservation",
                d["stage"] in ob.FATAL_STAGES and j.history()[2:] == (D("10.52304"), True),
            )
            with blocked("no bypass of fatal status"):
                j.reserve(2)
        check("no exception text", all(b"sentinel" not in p.read_bytes() for p in j.root.iterdir()))
        cannot(folder, "fatal status persists")

    base = fixture()
    with open_test(base, False) as j:
        j.simulate(1, reply(1, i=1050000 - 512, o=512))
        j.simulate(2, reply(2, i=400000 - 512, o=512))
        before = j.history()[2]
        check("worst case headroom", not ledger.room(before, "mini") and before <= 11)
    with open_test(base) as j:
        with blocked("cumulative budget after resume"):
            j.reserve(3)
    for m in plan.MODELS:
        boundary = plan.BUDGET - exp.reserve(m)
        check("exact cap equality", ledger.room(boundary, m))
        check("strict above cap", not ledger.room(boundary + D("0.00000001"), m))

    for target in (
        "identity",
        "head",
        "000",
        "001",
        "writer",
        "extra",
        "STOP",
        "reorder",
        "ledger_deleted",
        "amount",
        "free_text",
        "duplicate_property",
        "stale_head",
    ):
        folder = fixture()
        with open_test(folder, False) as j:
            start = (j.root / "head").read_bytes()
            j.simulate(1, reply())
            root = j.root
        if target in ("identity", "head", "000", "001"):
            (root / target).write_bytes(b"{")
        elif target == "writer":
            (root / "writer").unlink()
        elif target in ("extra", "STOP"):
            (root / target).touch()
        elif target == "reorder":
            (root / "000").write_bytes((root / "001").read_bytes())
        elif target == "ledger_deleted":
            (root / "001").unlink()
        elif target == "stale_head":
            (root / "head").write_bytes(start)
        elif target == "duplicate_property":
            (root / "001").write_bytes(b'{"slot":1,"slot":1}')
        else:
            altered = ledger.read(root / "001")
            if target == "amount":
                altered["debit"] = "0.00000000"
            else:
                altered["event"]["extra"] = "private marker"
            (root / "001").write_text(exp.serial(altered), encoding="ascii")
            (root / "head").write_text(
                exp.serial(dict(size=2, last=plan.hashsum(altered))), encoding="ascii"
            )
        cannot(folder, "stop on damaged or halted ledger")
    for field, value in [
        ("prompt", "A"),
        ("authority", True),
        ("case_ids", []),
        ("accounting", {"max_requests": 25}),
        ("transport", {"retries": 1}),
        ("observer", {}),
        ("implementations", {}),
        ("schedule", []),
    ]:
        bad = deepcopy(manifest)
        bad["specification"][field] = value
        bad["fingerprint"] = plan.hashsum(bad["specification"])
        with blocked("even recomputed drift refused"):
            plan.verify(bad)
    with blocked("exhausted authorization refused"):
        plan.verify(dict(manifest, fingerprint=frozen.ID))


def price_path(manifest):
    funds = {k: D(0) for k in ("historical", "capped", "byte_estimate")}
    peaks = funds.copy()
    for j, slot in enumerate(manifest["specification"]["schedule"]):
        model = plan.SCHEDULE[j][1]
        full = exp.reserve(model)
        for scenario, i, o in [
            ("historical", slot["expected_input"], slot["expected_output"]),
            ("capped", slot["expected_input"], 512),
            ("byte_estimate", slot["byte_based_input"], 110),
        ]:
            peaks[scenario] = max(peaks[scenario], funds[scenario] + full)
            funds[scenario] += plan.pricing(model, i, o)
            check(
                "budget and schedule",
                peaks[scenario] <= plan.BUDGET and funds[scenario] <= plan.BUDGET,
            )
    check(
        "frozen estimates",
        funds["historical"] == D("0.05727825") and funds["capped"] == D("0.23717025"),
    )
    return {
        k: dict(usage_usd=plan.amount(funds[k]), peak_hold_plus_prior=plan.amount(peaks[k]))
        for k in funds
    }


def csv_text(items):
    buf = io.StringIO(newline="")
    out = csv.DictWriter(buf, fieldnames=list(items[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(items)
    return buf.getvalue()


def run():
    check("no inherited authorization", frozen.ID != plan.hashsum(plan.IDS))
    history = audit.evidence()
    check(
        "original historical totals",
        len(history) == 720
        and sum(v["cost"] for v in history.values()) == D("1.07610490")
        and sum(not v["valid"] for v in history.values()) == 356,
    )
    approved = plan.build()
    plan.verify(approved)
    order = plan.review_order(approved["fingerprint"])
    check(
        "masked order covers the full panel once",
        sorted(order) == list(range(1, 25)) and order != sorted(order),
    )
    for cid in plan.IDS:
        for m in plan.MODELS:
            prior = history[cid, m + "/B"]
            projected = next(
                r
                for r in approved["specification"]["schedule"]
                if r["case"] == cid and r["model"] == exp.MODELS[m][0]
            )
            check(
                "ledger token totals by case and snapshot",
                (prior["input"], prior["output"])
                == (projected["expected_input"], projected["expected_output"]),
            )
    parity()
    envelope()
    privacy()
    # Recheck accepted, already normalized rows only. Never reconstruct a lost answer.
    prior = exp.report(audit.FOLDER)
    counts = Counter()
    for rows in prior["detail"].values():
        for r in rows:
            if "pair" not in r:
                continue
            d = compare({"checks": [dict(ingredient=0, rule=0, **r["pair"])]})
            counts[d["decision"]] += 1
    check("all retained decisions", counts == Counter(P=191, X=37, V=29, N=86, U=21))
    with TemporaryDirectory(prefix="phase2f2-synthetic-") as temp:
        lifecycle(temp, approved)
    price = price_path(approved)
    check("full reason vocabulary exercised", set(HITS) == set(ob.RULES))
    dictionary = [
        dict(
            stage=stage,
            code=code,
            meaning=desc,
            field=" or ".join(x or "none" for x in options),
            stop=stage in ob.FATAL_STAGES,
            observed_in_tests=HITS[code],
        )
        for code, (stage, desc, options) in ob.RULES.items()
    ]
    report = dict(
        fingerprint=approved["fingerprint"],
        scope="offline only",
        provider_requests=0,
        audit_spend_usd=0,
        prior_rows=len(history),
        normalized_replays=sum(counts.values()),
        synthetic_parity=TESTS["acceptance and exact normalization parity"] - sum(counts.values()),
        parity_mismatches=0,
        reason_codes=len(ob.RULES),
        checks=dict(TESTS),
        cost_scenarios=price,
    )
    files = {
        "manifest.json": json.dumps(approved, sort_keys=True, indent=2) + "\n",
        "verification.json": json.dumps(report, sort_keys=True, indent=2) + "\n",
        "codes.csv": csv_text(dictionary),
        "schedule.csv": csv_text(approved["specification"]["schedule"]),
    }
    return files, report


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--freeze-offline"]):
        raise SystemExit("Verification only. No execution switches.")
    files, report = run()
    dest = HERE / "readiness"
    if sys.argv[1:]:
        dest.mkdir(exist_ok=False)
        for name, body in files.items():
            with (dest / name).open("x", encoding="utf-8", newline="") as f:
                f.write(body)
    for name, body in files.items():
        check("artifact equality", (dest / name).read_text(encoding="utf-8") == body)
    print(json.dumps(report, indent=2))
