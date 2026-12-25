"""Rebuild the proposal under the unmodified Phase 2F.1 offline audit hook."""
import sys
import csv
from decimal import Decimal as D
import contract as c

sys.path.insert(0, str(c.BASE / "phase2f2"))
import plan
import observer as ob
import ledger as old
from local import exp, frozen
import verify as prior_tests


def proposal():
    parent = c.BASE / "phase2f2" / "readiness"
    prior = c.parse((parent / "manifest.json").read_bytes())
    c.insist(plan.verify(prior) == c.PRIOR and frozen.ID == c.ANCESTOR)
    return prior["specification"]


def audit_parent():
    generated, summary = prior_tests.run()
    for name, body in generated.items():
        c.insist((c.BASE / "phase2f2" / "readiness" / name).read_text(encoding="utf-8") == body)
    c.insist(summary["fingerprint"] == c.PRIOR and summary["parity_mismatches"] == 0)
    return {
        k: summary[k]
        for k in (
            "prior_rows",
            "normalized_replays",
            "synthetic_parity",
            "parity_mismatches",
            "reason_codes",
        )
    }


def independent(p):
    # Reconcile the CSV using the two-snapshot alternating pattern, without
    # design(), charge(), pricing(), reserve() or the prior scenario functions.
    rates = ((D("5"), D("30"), 1050000), (D(".75"), D("4.50"), 400000))
    holds = [
        (a * n * (2 if not i else 1) + b * 512 * (D("1.5") if not i else 1)) / 1000000
        for i, (a, b, n) in enumerate(rates)
    ]
    c.insist(holds == [D("10.52304"), D(".302304")])
    with (c.BASE / "phase2f/tables/review.csv").open(encoding="utf-8", newline="") as file:
        observed = {(r["case"], r["condition"]): r for r in csv.DictReader(file)}
    c.insist(len(observed) == 720)
    rows = p["schedule"]
    c.insist(len(rows) == len({r["payload_sha256"] for r in rows}) == 24)
    c.insist(len(set(p["case_ids"])) == len(p["case_ids"]) == 12)
    totals = {name: D(0) for name in ("historical", "max_output", "byte_estimate")}
    peaks = totals.copy()
    tokens = [0, 0]
    for j, row in enumerate(rows):
        ix = (j // 2 + j % 2) % 2
        model = ("current", "mini")[ix]
        name = p["case_ids"][j // 2]
        a, b, _ = rates[ix]
        c.insist(
            (row["slot"], row["case"], row["model"], row["prompt"], row["trial"])
            == (j + 1, name, c.PINNED[ix], "B", 1)
        )
        packet = exp.body(frozen.worker, name, "B", model)
        c.insist(
            c.digest(packet) == row["payload_sha256"]
            and c.digest(packet["messages"][1]) == row["evidence_sha256"]
        )
        c.insist(
            packet["store"] is False
            and packet["model"] == c.PINNED[ix]
            and packet["max_completion_tokens"] == 512
        )
        o = observed[name, model + "/B"]
        i, t = int(o["input_tokens"]), int(o["output_tokens"])
        tokens[0] += i
        tokens[1] += t
        c.insist(int(o["cached_tokens"]) == 0 and D(o["usage_usd"]) == (i * a + t * b) / 1000000)
        byte_est = (len(c.serial(packet).encode("ascii")) + 3) // 4
        c.insist(
            [i, t, byte_est]
            == [row[k] for k in ("expected_input", "expected_output", "byte_based_input")]
        )
        for name, x, y in (
            ("historical", i, t),
            ("max_output", i, 512),
            ("byte_estimate", byte_est, 110),
        ):
            peaks[name] = max(peaks[name], totals[name] + holds[ix])
            totals[name] += (x * a + y * b) / 1000000
            c.insist(totals[name] <= c.CAP and peaks[name] <= c.CAP)
    c.insist(
        tokens == [8766, 1756]
        and list(totals.values()) == list(map(D, (".05727825", ".23717025", ".08268325")))
    )
    c.insist(list(peaks.values()) == list(map(D, ("10.57580325", "10.74303525", "10.59975325"))))
    return dict(
        historical_tokens=tokens,
        holds=list(map(plan.amount, holds)),
        scenarios={
            k: dict(usage_usd=plan.amount(v), peak_usd=plan.amount(peaks[k]))
            for k, v in totals.items()
        },
    )


def build():
    p = proposal()
    c.insist(
        p["transport"]["endpoint"] == "https://" + c.HOST + c.ROUTE
        and p["accounting"]["max_requests"] == c.LIMIT
        and D(p["accounting"]["maximum_usd"]) == c.CAP
        and set(p["observer"]["stop_stages"]) == set(c.TERMINAL)
    )
    files = (
        [c.HERE / x for x in c.SOURCES]
        + [c.BASE / n for n in p["implementations"]]
        + frozen.frozen_files
    )
    files += [
        c.BASE / "phase2f2" / "readiness" / name
        for name in ("manifest.json", "codes.csv", "schedule.csv", "verification.json")
    ]
    # Forward predecessor fields by value. Preserve all treatment and pricing fields.
    spec = dict(
        p,
        format="pantry-2f.3-v1",
        mode="offline-default",
        predecessor=c.PRIOR,
        ancestry=[c.ANCESTOR, c.PRIOR],
        files=c.bound_files(files),
        independent=independent(p),
        runtime=dict(
            python=sys.version,
            platform=sys.platform,
            flags=c.FLAGS,
            dependencies="stdlib and bound local files",
        ),
        testing=dict(
            transport="synthetic HTTPS substitute",
            suite="verify.py",
            fees="0",
            network=False,
            cases=12,
            slots=24,
            first_failure_codes=47,
            parity=906,
        ),
        controls=dict(
            consent="interactive per start and resume",
            project="Pantry Evaluation",
            credential="PANTRY_EVALUATION_KEY",
            scope="Windows current user",
            preflight_seconds=c.AGE,
            response_bytes=c.BOUND,
            relay="stdlib HTTPSConnection single POST, private pipes",
            durable_dispatch=True,
            links=False,
            unverified_provider_state="block",
        ),
        accounting=dict(
            p["accounting"],
            ledger_version=2,
            directory_template="home/pantry-evaluation-2f3-{fingerprint}",
            custody_template="home/pantry-evaluation-2f3-custody-{fingerprint}",
        ),
        stop_conditions=p["stop_conditions"]
        + [
            "stale_evidence",
            "custody_error",
            "dispatch_conflict",
            "invalid_envelope",
            "approval_mismatch",
        ],
    )
    fp = c.digest(spec)
    candidate = dict(fingerprint=fp, specification=spec)
    c.authenticate(candidate, fp)
    return candidate
