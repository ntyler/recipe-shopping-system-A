"""Build a declarative manifest only. No authority or payment capability."""
from pathlib import Path
import csv
import hashlib
import json
from decimal import Decimal as D
from local import BASE, HERE, frozen, exp, worker
from observer import RULES, require, FATAL_STAGES

IDS = [
    "D-cfa-033",
    "D-cfa-008",
    "D-attributes-014",
    "H-verification-005",
    "H-verification-010",
    "D-east-042",
    "H-verification-008",
    "D-current-011",
    "H-negative-031",
    "D-americas-026",
    "D-origins-006",
    "H-europe-031",
]
MODELS = ("current", "mini")
LIMIT = 24
BUDGET = D("11")
SCHEDULE = list(exp.design(IDS, MODELS, "B", 1))
FILES = ["local.py", "observer.py", "plan.py", "ledger.py", "verify.py"]
DEPS = [
    "phase2f1/isolated.py",
    "phase2f1/diagnostics.py",
    "phase2f1/checks.py",
    "phase2f1/audit.py",
    "phase2e/experiment.py",
    "phase2e/corpus.py",
    "run.py",
    "cases.py",
    "phase2e/readiness/option-b.json",
    "phase2f/tables/review.csv",
    "phase2f/tables/cases.csv",
]


def hashsum(x):
    return hashlib.sha256(exp.serial(x).encode("utf-8")).hexdigest()


def source_digest(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def packet(slot):
    cid, m, p, t = SCHEDULE[slot]
    return exp.body(worker, cid, p, m)


def review_order(fingerprint):
    """A repeatable, condition-masked worksheet order, not a secrecy mechanism."""
    return sorted(range(1, LIMIT + 1), key=lambda n: hashsum([fingerprint, "blind-v1", n]))


def pricing(m, i, o):
    # Independent historical Standard-rate calculation. Ignore caching for reservations.
    rates = {"current": ("5", "30", 1050000), "mini": (".75", "4.50", 400000)}
    a, b, context = rates[m]
    require(type(i) is int and type(o) is int and 0 < i <= context and 0 <= o <= 512)
    long = m == "current" and i > 272000
    return (D(a) * i * (2 if long else 1) + D(b) * o * (D("1.5") if long else 1)) / 1000000


def amount(n):
    return format(n, ".8f")


def panel():
    require(len(set(IDS)) == len(IDS) == 12 and set(IDS) <= set(frozen.cfg["ids"]))
    require(len(SCHEDULE) == len(set(SCHEDULE)) == LIMIT == 24)
    require(
        exp.CAP == 512
        and exp.MODELS["current"][0] == "gpt-5.5-2026-04-23"
        and exp.MODELS["mini"][0] == "gpt-5.4-mini-2026-03-17"
    )

    def rows(name):
        with (BASE / "phase2f/tables" / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    old = rows("review.csv")
    cells = {(r["case"], r["condition"]): r for r in old}
    require(len(cells) == len(old) == 720)
    require({r["case"] for r in old if r["score"] == "fn"} == set(IDS[6:9]))
    cases = rows("cases.csv")
    require(
        {
            r["case"]
            for r in cases
            if all(r[m + "/" + p] == "!" for m in frozen.cfg["model_order"] for p in "AB")
        }
        == set(IDS[:6])
    )
    require([exp.BY_ID[i]["expected"] for i in IDS[9:]] == ["X", "U", "N"])
    require(
        all(
            sum(1 for slot, (_, m, _, _) in enumerate(SCHEDULE) if slot % 2 == 0 and m == model)
            == 6
            for model in MODELS
        )
    )
    schedule = []
    expectations = {}
    for j, (cid, m, p, t) in enumerate(SCHEDULE):
        require(m in MODELS and p == "B" and t == 1)
        body = packet(j)
        require(
            body["model"] == exp.MODELS[m][0]
            and body["service_tier"] == "default"
            and body["store"] is False
            and body["reasoning_effort"] == "none"
            and body["max_completion_tokens"] == 512
        )
        require(body["messages"][0]["content"] == exp.COMMON + exp.PROMPTS["B"])
        require(
            body["response_format"]["json_schema"]["strict"]
            and body["response_format"]["json_schema"]["schema"] == frozen.SCHEMA
        )
        if j % 2:
            require(body["messages"] == packet(j - 1)["messages"] and cid == SCHEDULE[j - 1][0])
        row = cells[cid, m + "/B"]
        i, o = int(row["input_tokens"]), int(row["output_tokens"])
        require(
            int(row["cached_tokens"]) == 0
            and pricing(m, i, o) == D(row["usage_usd"]) == exp.charge(m, i, o)
        )
        est = (len(exp.serial(body).encode()) + 3) // 4
        schedule.append(
            dict(
                slot=j + 1,
                case=cid,
                model=body["model"],
                prompt=p,
                trial=t,
                payload_sha256=hashsum(body),
                evidence_sha256=hashsum(body["messages"][1]),
                expected_input=i,
                expected_output=o,
                byte_based_input=est,
            )
        )
        x = expectations.setdefault(
            m, dict(count=0, rejections=0, input=0, output=0, byte_estimate=0)
        )
        x["count"] += 1
        x["rejections"] += int(row["score"] == "failure")
        x["input"] += i
        x["output"] += o
        x["byte_estimate"] += est
    for m, x in expectations.items():
        require(x["count"] == 12)
        i, o = x["input"], x["output"]
        # All estimates are short-context. Apply the cap independently per request.
        x["expected_usd"] = amount(
            sum(
                pricing(m, r["expected_input"], r["expected_output"])
                for r in schedule
                if r["model"] == exp.MODELS[m][0]
            )
        )
        x["at_cap_usd"] = amount(
            sum(
                pricing(m, r["expected_input"], 512)
                for r in schedule
                if r["model"] == exp.MODELS[m][0]
            )
        )
        x["byte_estimate_usd"] = amount(
            sum(
                pricing(m, r["byte_based_input"], 110)
                for r in schedule
                if r["model"] == exp.MODELS[m][0]
            )
        )
        hold = pricing(m, exp.MODELS[m][-1], 512)
        require(hold == exp.reserve(m))
        x["hold_usd"] = amount(hold)
    require(sum(x["rejections"] for x in expectations.values()) == 17)
    return schedule, expectations


def build():
    schedule, costs = panel()
    sources = {
        str(path.relative_to(BASE).as_posix()): source_digest(path)
        for path in [*(HERE / f for f in FILES), *(BASE / f for f in DEPS)]
    }
    spec = dict(
        format="pantry-2f.2-v1",
        mode="offline-proposal",
        authority=False,
        predecessor=frozen.ID,
        corpus=frozen.CORPUS,
        source_hash=frozen.cfg["source_hash"],
        implementations=sources,
        case_ids=IDS,
        schedule=schedule,
        order="paired alternating first model",
        prompt="B",
        prompt_sha256=hashsum(exp.COMMON + exp.PROMPTS["B"]),
        schema="pair-v1",
        schema_sha256=hashsum(frozen.SCHEMA),
        models={m: list(exp.MODELS[m]) for m in MODELS},
        rate_date=frozen.cfg["rate_date"],
        historical_cost_basis=costs,
        transport=dict(
            endpoint="https://api.openai.com/v1/chat/completions",
            service_tier="default",
            isolated_project=True,
            store=False,
            reasoning_effort="none",
            max_output=512,
            redirects=False,
            timeout_s=45,
            retries=0,
            substitutions=False,
            serial=True,
        ),
        stop_conditions=[
            "missing_authority",
            "wrong_project",
            "unverified_snapshot",
            "unverified_pricing",
            "implementation_drift",
            "ledger_error",
            "stop_marker",
            "unknown_reservation",
            "non_default_service",
            "diagnostic_exception",
            "request_ceiling",
            "insufficient_headroom",
        ],
        accounting=dict(
            max_requests=LIMIT,
            maximum_usd=amount(BUDGET),
            trials=1,
            directory_template="home/pantry-evaluation-2f2-{fingerprint}",
            writer="exclusive",
            one_operator=True,
            one_machine=True,
            permanent_reservations=True,
            include_resumes=True,
            allowance_per_unknown="full_context",
            release_cached_discount=False,
            long_input_over=272000,
            long_current_rates=["10", "1", "45"],
            ledger_version=1,
        ),
        observer=dict(
            version=1,
            codes=RULES,
            stop_stages=sorted(FATAL_STAGES),
            event_fields=["stage", "code", "field", "schema", "decision"],
            manual_review="pending",
            stop_on_unknown=True,
            first_failure=True,
            review_order="blind-v1",
            review_axes=["meaning", "evidence", "safety"],
            negative_probe_screen=True,
        ),
    )
    spec = json.loads(exp.serial(spec))
    fingerprint = hashsum(spec)
    require(fingerprint != frozen.ID)
    return dict(fingerprint=fingerprint, specification=spec)


def verify(plan):
    require(type(plan) is dict and set(plan) == {"specification", "fingerprint"})
    require(
        plan["fingerprint"] == hashsum(plan["specification"])
        and exp.serial(plan) == exp.serial(build())
    )
    return plan["fingerprint"]
