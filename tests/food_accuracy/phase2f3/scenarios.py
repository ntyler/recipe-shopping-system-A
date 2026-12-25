"""Adversarial synthetic cases for the exact relay, protocol and accounting path."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from collections import Counter
import sys
import time
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as c
import runner

PROJECT = "proj_local_fixture"
MARK = "SYNTHETIC_NEVER_SERIALIZE"
FAKE = "fixture-only-no-authentication"
TALLY = Counter()


def check(name, ok):
    if not ok:
        raise AssertionError(name)
    TALLY[name] += 1


@contextmanager
def refused(label):
    from build import ob

    try:
        yield
    except (c.Halt, ob.Block, OSError, ValueError):
        TALLY[label] += 1
    else:
        raise AssertionError(label)


def pair(**kw):
    d = dict(
        ingredient=0,
        rule=0,
        finding="potential_conflict",
        reason="The coating lists wheat.",
        verify="Check the label.",
    )
    d.update(kw)
    return d


def pack(**kw):
    return {"checks": [pair(**kw)]}


def envelope(packet, content=None):
    return dict(
        model=packet["model"],
        service_tier="default",
        usage=dict(
            prompt_tokens=370,
            completion_tokens=71,
            total_tokens=441,
            prompt_tokens_details=dict(cached_tokens=100),
        ),
        choices=[
            dict(
                finish_reason="stop",
                message=dict(content=c.serial(pack()) if content is None else content),
            )
        ],
    )


class Fake:
    """Never construct a real HTTP connection. Store only counts and payload digests."""

    def __init__(self, make=None):
        self.make = make or (lambda p: (200, envelope(p)))
        self.calls = []
        self.opened = self.closed = self.reads = self.loads = 0
        self.headers_ok = True
        self.header_project = PROJECT

    def material(self):
        self.loads += 1
        return FAKE, self.factory

    def connect(self):
        self.handshakes = getattr(self, "handshakes", 0) + 1

    def factory(self, host, timeout):
        self.opened += 1
        self.headers_ok &= host == c.HOST and timeout == 45 and self.opened == self.closed + 1
        return self

    def request(self, method, path, body, headers):
        self.headers_ok &= (
            self.auto_open == 0
            and self.handshakes == len(self.calls) + 1
            and method == "POST"
            and path == c.ROUTE
            and headers
            == {
                "Authorization": "Bearer " + FAKE,
                "Content-Type": "application/json",
                "OpenAI-Project": PROJECT,
                "Connection": "close",
            }
        )
        self.calls.append(c.sha(body))
        self.status, self.response = self.make(c.parse(body))

    def getresponse(self):
        return self

    def getheader(self, name, default):
        return self.header_project if name == "openai-project" else "application/json"

    def read(self, n):
        self.reads += 1
        return (
            self.response if isinstance(self.response, bytes) else c.serial(self.response).encode()
        )[:n]

    def close(self):
        self.closed += 1
        self.response = None

    def clean(self, n):
        return (
            self.headers_ok
            and len(self.calls) == self.opened == self.closed == n
            and self.loads == int(n > 0)
        )


def exercise_codes():
    # The two batch-only cases are exercised by the original validator outside
    # the single-pair schedule. The runner must reject impersonated batch codes.
    for name, kw in [
        ("OK", dict(reason=MARK)),
        ("TRIMMED", dict(reason=" Wheat ")),
        ("UNKNOWN_TEMPLATE", dict(finding="unknown")),
        ("GENERIC_TO_UNKNOWN", dict(reason="Ingredients may vary.")),
        ("INDEX_TYPE", dict(rule=False)),
        ("INDEX_RANGE", dict(ingredient=1)),
        ("FINDING_ENUM", dict(finding="maybe")),
        ("TEXT_TYPE", dict(verify=0)),
        ("TEXT_LENGTH", dict(reason="X" * 261)),
        ("UNSAFE_SLASH", dict(reason=MARK + "/")),
        ("UNSAFE_PATTERN", dict(verify="@")),
        ("WHITESPACE_ONLY", dict(verify=" ")),
        ("CLAIM_PATTERN", dict(reason="The label contains wheat.")),
        ("MISSING_EXPLANATION", dict(reason="")),
        ("NEGATIVE_WITH_TEXT", dict(finding="no_indication")),
        ("PAIR_EXTRA", dict(extra=MARK)),
    ]:
        yield name, c.serial(pack(**kw))
    missing = pair()
    del missing["verify"]
    for name, raw in [
        ("ROOT_SHAPE", []),
        ("CHECKS_TYPE", dict(checks={})),
        ("CHECKS_EMPTY", dict(checks=[])),
        ("CHECKS_EXTRA", dict(checks=[pair(), pair()])),
        ("PAIR_TYPE", dict(checks=[0])),
        ("PAIR_MISSING", dict(checks=[missing])),
    ]:
        yield name, c.serial(raw)
    yield "JSON_INVALID", "{" + MARK
    yield "JSON_DUPLICATE", '{"checks":[],"checks":[]}'
    yield "JSON_NONFINITE", '{"checks":[NaN]}'
    for name in (
        "CHOICES",
        "REFUSED",
        "TRUNCATED",
        "INCOMPLETE",
        "CONTENT_TYPE",
        "MODEL",
        "TIER",
        "NO_USAGE",
        "TOKEN_RANGE",
        "TOKEN_TYPE",
        "TOKEN_TOTAL",
        "OUTPUT_LIMIT",
        "HTTP_ERROR",
        "TIMEOUT",
        "CONNECTION",
        "REQUEST_ERROR",
        "UNCLASSIFIED",
        "DISAGREEMENT",
        "PRIVACY",
        "DIAGNOSTIC_LOSS",
    ):
        yield name, None


def response(name, text, p):
    if name == "HTTP_ERROR":
        return 429, MARK
    if name in ("TIMEOUT", "CONNECTION", "REQUEST_ERROR"):
        raise {
            "TIMEOUT": TimeoutError,
            "CONNECTION": ConnectionError,
            "REQUEST_ERROR": RuntimeError,
        }[name](MARK)
    e = envelope(p, text)
    u = e["usage"]
    ch = e["choices"][0]
    if name == "MODEL":
        e["model"] = "other"
    if name == "TIER":
        del e["service_tier"]
    if name == "NO_USAGE":
        del e["usage"]
    if name == "CHOICES":
        e["choices"] = []
    if name == "TOKEN_TYPE":
        u["prompt_tokens"] = True
    if name == "TOKEN_RANGE":
        u["prompt_tokens_details"]["cached_tokens"] = 371
    if name == "TOKEN_TOTAL":
        u["total_tokens"] += 1
    if name == "OUTPUT_LIMIT":
        u.update(completion_tokens=513, total_tokens=883)
    if name == "REFUSED":
        ch["message"]["refusal"] = MARK
    if name == "TRUNCATED":
        ch["finish_reason"] = "length"
    if name == "INCOMPLETE":
        ch["finish_reason"] = "other"
    if name == "CONTENT_TYPE":
        ch["message"]["content"] = None
    return 200, e


def gates(manifest):
    answers = dict(
        permission=runner.authorization(manifest["fingerprint"], False),
        project=PROJECT,
        name="Pantry Evaluation",
        binding="DEDICATED KEY VERIFIED",
        access=" ".join(c.PINNED),
        custody="NEVER STARTED",
        controls="ISOLATED EXCLUSIVE VERIFIED",
        rates="STANDARD 5 .50 30 1050000 LONG 272000 10 1 45 MINI .75 .075 4.50 400000 NO EXTRAS",
    )
    check("synthetic operator agreement", runner.authorize(manifest, False, answers) == PROJECT)
    for key in answers:
        with refused("operator mismatch"):
            runner.authorize(manifest, False, dict(answers, **{key: ""}))
    with refused("start cannot resume"):
        runner.authorize(manifest, True, answers)
    for fp in (c.PRIOR, c.ANCESTOR, "0" * 64):
        with refused("foreign authorization"):
            runner.authorize(
                manifest, False, dict(answers, permission=runner.authorization(fp, False))
            )
    for key, value in [
        ("authority", True),
        ("files", {}),
        ("predecessor", c.ANCESTOR),
        ("schedule", []),
        ("models", {}),
        ("accounting", {}),
        ("transport", {}),
        ("observer", {}),
        ("testing", {}),
    ]:
        bad = deepcopy(manifest)
        bad["specification"][key] = value
        bad["fingerprint"] = c.digest(bad["specification"])
        with refused("recomputed manifest with original permission"):
            runner.authorize(bad, False, answers)
    with refused("cannot substitute preflight"):
        runner.supervise(manifest, PROJECT, False, time.monotonic() + c.AGE)
    with refused("extra options forbidden"):
        runner.main(["--live", "--budget", "12"])


def run():
    from build import build, ob, plan, audit_parent, old, exp
    from engine import execute
    from book import session, read_status

    prior = audit_parent()
    manifest = build()
    gates(manifest)
    fp = manifest["fingerprint"]
    with TemporaryDirectory(prefix="phase2f3-mock-") as tmp:
        base = Path(tmp)
        counter = 0

        def setup(make=None, home=None, resume=False, expired=False):
            nonlocal counter
            if home is None:
                counter += 1
                home = base / str(counter)
                home.mkdir()
            fake = Fake(make)
            relay = runner.Relay(
                home,
                manifest,
                True,
                PROJECT,
                resume,
                time.monotonic() + (-1 if expired else c.AGE),
                fake.material,
            )

            def perform(max_calls=1, exchange=None):
                return execute(
                    home,
                    manifest,
                    relay.scope,
                    True,
                    resume,
                    exchange or relay,
                    lambda: len(fake.calls) >= max_calls,
                )

            return home, relay, fake, perform

        def cannot(home, label="terminal state blocks resume"):
            with refused(label):
                setup(home=home, resume=True)[3]()

        hits = {}
        for code, content in exercise_codes():
            home, r, f, go = setup(lambda p: response(code, content, p))
            ctx = nullcontext()
            if code == "UNCLASSIFIED":
                ctx = patch.object(ob.worker, "validate", side_effect=RuntimeError(MARK))
            if code == "DISAGREEMENT":
                ctx = patch.object(ob, "predict", return_value=("OK", None, {}))
            if code == "PRIVACY":
                ctx = patch.object(ob, "inspect_response", return_value=({"raw": MARK}, None))
            if code == "DIAGNOSTIC_LOSS":
                ctx = patch.object(ob, "predict", side_effect=RuntimeError(MARK))
            with ctx:
                report = go()
            event = report["results"][0]["event"]
            fatal = ob.RULES[code][0] in ob.FATAL_STAGES
            check(
                "first failure and terminal policy",
                event["code"] == code
                and report["terminal"] == fatal
                and report["status"] == ("halted" if fatal else "paused"),
            )
            check("single dispatch and closed connection", f.clean(1))
            hits[code] = "runner"
            if fatal:
                cannot(home)
                if event["stage"] != "stop":
                    check(
                        "uncertain retains full charge",
                        report["guard_usd"] == "10.52304000" and report["unknown"] == 1,
                    )
            check("no marker in report", MARK not in c.serial(report))
        for names, keys, raw, expected in [
            (("i", "j"), ("r",), dict(checks=[pair(), pair()]), "DUPLICATE_PAIR"),
            (("i",), ("r", "s"), pack(), "CHECKS_MISSING"),
        ]:
            e, _ = ob.checked(raw, names, keys)
            check("batch diagnostic", e["code"] == expected)
            hits[expected] = "isolated batch"
            with patch.object(ob, "inspect_response", return_value=(e, None)):
                check(
                    "impossible single-pair event blocked",
                    setup()[3]()["results"][0]["event"]["code"] == "PRIVACY",
                )
        check("complete dictionary", hits.keys() == ob.RULES.keys())

        for status in (301, 307, 400, 401, 403, 408, 429, 500, 503):
            home, r, f, go = setup(lambda p: (status, MARK))
            rep = go(24)
            check(
                "no retry or redirect",
                rep["terminal"]
                and f.clean(1)
                and f.reads == 0
                and rep["results"][0]["event"]["code"] == "HTTP_ERROR",
            )
        for data in (b"", b"{", b'{"model":1,"model":2}', b"X" * (c.BOUND + 1), b"\xff"):
            home, r, f, go = setup(lambda p: (200, data))
            check("malformed envelope", go(24)["terminal"] and f.clean(1))
        home, r, f, go = setup()
        f.header_project = "proj_other"
        check("wrong project response", go(24)["terminal"] and f.clean(1))
        home, r, f, go = setup(expired=True)
        with refused("expired authorization"):
            go()
        check("expired before material", f.clean(0))
        cannot(home)

        # The same accepted negative must not clear a known concern or an unknown probe.
        home, r, f, go = setup(
            lambda p: (
                200,
                envelope(p, c.serial(pack(finding="no_indication", reason="", verify=""))),
            )
        )
        report = go(24)
        flags = Counter(x["safety_flag"] for x in report["results"])
        check(
            "full panel in order",
            report["completed"] == 24
            and report["status"] == "complete"
            and f.clean(24)
            and f.calls == [s["payload_sha256"] for s in manifest["specification"]["schedule"]],
        )
        check(
            "independent safety flags",
            flags == {"missed_concern": 20, "negative_probe": 2, "none": 2}
            and all(x["review"] == "pending" for x in report["results"]),
        )
        check(
            "no cache release",
            D(report["metered_usd"])
            < D(report["guard_usd"])
            == sum(plan.pricing(m, 370, 71) for _, m, _, _ in plan.SCHEDULE),
        )
        current = read_status(home, manifest, True)
        check("sealed status", not current["open_slot"] and current["results"] == report["results"])
        cannot(home, "slot 25 refused")
        with refused("duplicate start"):
            setup(home=home)

        from types import SimpleNamespace as NS
        import stat

        for links, attributes in [(2, 0), (1, stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
            st = NS(st_mode=stat.S_IFREG, st_nlink=links, st_file_attributes=attributes)
            with patch.object(Path, "lstat", return_value=st), refused(
                "linked file metadata denied"
            ):
                c.direct(base / "record")
        for target in (
            "amount",
            "truncated",
            "stale",
            "rewritten",
            "unknown",
            "extra",
            "identity",
            "writer",
            "dispatch",
            "drop_return",
            "drop_ledger",
            "drop_custody",
            "guard",
            "STOP",
        ):
            home, r, f, go = setup()
            go()
            root, guard = r.root, r.custody
            if target == "amount":
                data = c.get(root / "001")
                data["debit"] = "0.00000000"
                (root / "001").write_text(c.serial(data), encoding="ascii")
                (guard / "001").write_text(c.serial(c.digest(data)), encoding="ascii")
            elif target == "truncated":
                (root / "000").write_bytes(b"{")
            elif target == "stale":
                (guard / "000").write_bytes((guard / "001").read_bytes())
            elif target == "rewritten":
                (root / "001").write_bytes((root / "000").read_bytes())
            elif target == "unknown":
                d = c.get(root / "001")
                d["event"]["code"] = "BAD"
                (root / "001").write_bytes(c.serial(d).encode())
            elif target == "extra":
                (guard / "extra").touch()
            elif target == "identity":
                (root / "identity").unlink()
            elif target == "writer":
                (guard / "writer").unlink()
            elif target == "dispatch":
                (guard / "send-01").unlink()
            elif target == "drop_return":
                (root / "001").unlink()
            elif target == "drop_ledger":
                root.rename(home / "missing")
            elif target == "drop_custody":
                guard.rename(home / "missing")
            elif target == "guard":
                (guard / "001").unlink()
            elif target == "STOP":
                (root / "STOP").touch()
            with refused("cannot reset damaged state"):
                setup(home=home)
            cannot(home, "damaged or replaced state")

        home, r, f, go = setup()
        go()
        wrong = runner.Relay(
            home, manifest, True, "proj_unrelated", True, time.monotonic() + c.AGE, f.material
        )
        with refused("resume on other project"):
            execute(home, manifest, wrong.scope, True, True, wrong)
        check("no dispatch on project drift", f.clean(1))

        for scenario in (
            "before",
            "inflight",
            "packet",
            "replay",
            "stop_pre",
            "bad_slot",
            "after_receipt",
            "concurrent",
        ):
            home, r, f, go = setup()

            def interrupt(n, p):
                if scenario == "before":
                    raise c.Halt()
                if scenario == "packet":
                    p["store"] = True
                if scenario == "stop_pre":
                    (r.root / "STOP").touch()
                if scenario == "bad_slot":
                    n += 1
                if scenario == "after_receipt":
                    c.mark_dispatch(r.root, r.custody, n, p, fp)
                    raise c.Halt()
                if scenario == "concurrent":
                    with refused("exclusive writer"):
                        with session(home, manifest, r.scope, True, True):
                            pass
                result = r(n, p)
                if scenario == "inflight":
                    raise c.Halt()
                if scenario == "replay":
                    r(n, p)
                return result

            if scenario == "concurrent":
                check("first writer survives", go(exchange=interrupt)["completed"] == 1)
            else:
                with refused("dispatch interrupted"):
                    go(exchange=interrupt)
                cannot(home, "open hold never replayed")
                status = read_status(home, manifest, True)
                check(
                    "permanent reservation",
                    status["open_slot"]
                    and status["guard_usd"] == "10.52304000"
                    and status["unknown"] == 1
                    and status["stop_marker"],
                )
            check(
                "no duplicate sends", f.clean(int(scenario in ("inflight", "replay", "concurrent")))
            )

        home, r, f, go = setup()

        def stopping(p):
            (r.custody / "STOP").touch()
            return 200, envelope(p)

        f.make = stopping
        rep = go(24)
        check(
            "stop during dispatch",
            rep["status"] == "halted"
            and rep["completed"] == 1
            and rep["unknown"] == 0
            and f.clean(1),
        )
        (r.custody / "STOP").unlink()
        cannot(home, "stop latched")
        home, r, f, go = setup()

        def stop_before_request():
            (r.root / "STOP").touch()

        f.connect = stop_before_request
        check("stop after ticket", go(24)["terminal"] and not f.calls)
        cannot(home)
        home, r, f, go = setup()
        with patch.object(runner, "preflight", side_effect=AssertionError("unreachable")):

            def fail_material():
                raise RuntimeError(MARK)

            r.material = fail_material
            check("missing material never posts", go(24)["terminal"] and not f.calls)

        def high(p):
            x = envelope(p)
            limit = 1050000 if p["model"] == c.PINNED[0] else 400000
            x["usage"].update(prompt_tokens=limit - 512, completion_tokens=512, total_tokens=limit)
            return 200, x

        home, r, f, go = setup(high)
        go(2)
        _, r2, f2, go2 = setup(high, home, True)
        with refused("insufficient cumulative headroom"):
            go2()
        check("no call after budget stop", f.clean(2) and f2.clean(0))
        cannot(home)
        for m in plan.MODELS:
            prior_spend = c.CAP - exp.reserve(m)
            check("equality permitted", old.room(prior_spend, m))
            check("over by one unit denied", not old.room(prior_spend + D(".00000001"), m))

        for file in base.rglob("*"):
            if file.is_file():
                data = file.read_bytes()
                if any(
                    marker.encode() in data
                    for marker in (MARK, FAKE, PROJECT, "Authorization", "reason text")
                ):
                    raise AssertionError("redaction")
        check("journal and receipt redaction", True)
    return dict(manifest=manifest, prior=prior, codes=hits, controls=dict(TALLY))


if __name__ == "__main__":
    c.insist(sys.argv[1:] == ["--offline-suite"])
    print(c.serial(run()))
