"""Rebuild Phase 2F.1 evidence from the original read-only ledger. No live mode."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from itertools import combinations
from pathlib import Path
from statistics import median
import csv
import hashlib
import io
import json
import random
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolated import ID, HERE, exp, cfg, worker, knowledge
from checks import suite

FOLDER = Path.home().resolve() / ("pantry-evaluation-" + ID)
TABLES = HERE.parent / "phase2f" / "tables"
CONDITIONS = ["current/A", "current/B", "mini/A", "mini/B", "nano/A", "nano/B"]
IDS = cfg["ids"]
META = exp.BY_ID
DECISION = {
    "potential_conflict": "P",
    "cross_contact": "X",
    "unknown": "U",
    "verify": "V",
    "no_indication": "N",
}
VIEWS = {"primary": IDS, "sensitivity": [i for i in IDS if i not in exp.SCOPE_REVIEW]}


def load_csv(name):
    with (TABLES / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def outcome(ref, d):
    if d == "!":
        return "failure"
    if ref == "U":
        return "unresolved_probe" if d in ("V", "U") else "unsupported_probe"
    if d in ("U", "V"):
        return "abstain"
    if ref == "N":
        return "tn" if d == "N" else "fp"
    if d == "N":
        return "fn"
    return "tp" if (ref == "X") == (d == "X") else "wrong_warning"


def evidence():
    manifest = json.loads((FOLDER / "manifest.json").read_text(encoding="utf-8"))
    assert digest(manifest) == ID and manifest == json.loads(json.dumps(cfg))
    conn = sqlite3.connect((FOLDER / "ledger.db").as_uri() + "?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT identity,slots FROM run").fetchall() == [(ID, 720)]
        records = conn.execute(
            "SELECT slot,token,data,checksum FROM calls ORDER BY slot"
        ).fetchall()
    finally:
        conn.close()
    assert len(records) == 720 and len({x[1] for x in records}) == 720
    rates = {
        "current": ("5", ".5", "30"),
        "mini": (".75", ".075", "4.5"),
        "nano": (".2", ".02", "1.25"),
    }
    order = [(m, p) for p in "AB" for m in ["current", "mini", "nano"]]
    cases = {r["case"]: r for r in load_csv("cases")}
    review = {(r["case"], r["condition"]): r for r in load_csv("review")}
    assert len(cases) == 120 and len(review) == 720
    data = {}
    for i, (slot, token, encoded, checksum) in enumerate(records):
        r = json.loads(encoded)
        cid = IDS[i // 6]
        model, prompt = order[(i // 6 + i % 6) % 6]
        c = model + "/" + prompt
        assert (
            i == slot
            and token == digest([ID, [cid, model, prompt, 1]])
            and checksum == digest([token, r])
        )
        assert [r[k] for k in ("cid", "model", "prompt", "trial")] == [cid, model, prompt, 1]
        a, b, z = map(D, rates[model])
        assert 0 <= r["cached"] <= r["input"] <= 272000 and 0 <= r["output"] <= 512
        gross = (a * r["input"] + z * r["output"]) / 1000000
        cost = gross - (a - b) * r["cached"] / 1000000
        assert gross == D(r["debit"]) and cost == D(r["usage_usd"])
        if "pair" in r:
            assert "stage" not in r
            pair = r["pair"]
            # Idempotence only. The original pre-normalization messages do not exist here.
            saved = {"checks": [dict(ingredient=0, rule=0, **pair)]}
            assert worker.validate(saved, ["i"], ["r"], False)[0]["i", "r"] == pair
            code = DECISION[pair["finding"]]
        else:
            assert (r["stage"], r["error"], r["status"]) == ("validation", "ValueError", None)
            assert set(r) == set(
                "cached cid debit error input model ms output prompt result stage status trial usage_usd".split()
            )
            code = "!"
        ref = META[cid]["expected"]
        old = review[cid, c]
        assert ref == cases[cid]["expected"] == old["expected"]
        assert outcome(ref, code) == r["result"] == old["score"]
        assert cases[cid][c] == code == old["decision"] and cost == D(old["usage_usd"])
        assert int(old["ms"]) == r["ms"] and old["stage"] == r.get("stage", "")
        assert (cid, c) not in data
        data[cid, c] = dict(
            i=cid,
            c=c,
            ref=ref,
            decision=code,
            valid=code != "!",
            correct=r["result"] in ("tp", "tn"),
            result=r["result"],
            cost=cost,
            ms=r["ms"],
            output=r["output"],
            input=r["input"],
        )
    assert len(data) == 720
    return data


def div(n, d):
    return round(float(n / d), 8) if d else None


def usd(n, d=1):
    return format(n / D(d), ".8f") if d else None


def summarize(rows):
    valid = [r for r in rows if r["valid"]]
    det = [r for r in rows if r["ref"] != "U"]
    passed = [r for r in det if r["valid"]]
    concerns = [r for r in det if r["ref"] != "N"]
    negatives = [r for r in det if r["ref"] == "N"]
    u = [r for r in rows if r["ref"] == "U"]
    n = Counter(r["result"] for r in rows)
    hit = n["tn"] + n["tp"]
    missing = len(det) - len(passed)
    spent = sum(r["cost"] for r in rows)
    failed = [r for r in rows if not r["valid"]]
    return dict(
        n=len(rows),
        valid=len(valid),
        rejected=len(failed),
        valid_rate=div(len(valid), len(rows)),
        determinate=len(det),
        valid_det=len(passed),
        missing_det=missing,
        correct=hit,
        strict=div(hit, len(det)),
        accepted_strict=div(hit, len(passed)),
        upper_if_all_missing_correct=div(hit + missing, len(det)),
        broad=div(hit + n["wrong_warning"], len(det)),
        concerns=len(concerns),
        valid_concerns=sum(r["valid"] for r in concerns),
        tp=n["tp"],
        wrong_type=n["wrong_warning"],
        miss=n["fn"],
        false_alarm=n["fp"],
        tn=n["tn"],
        negatives=len(negatives),
        valid_negatives=sum(r["valid"] for r in negatives),
        withheld=n["abstain"],
        probes=len(u),
        probe_negative=sum(r["decision"] == "N" for r in u),
        probe_valid=sum(r["valid"] for r in u),
        probe_preserved=n["unresolved_probe"],
        usd=usd(spent),
        rejected_usd=usd(sum(r["cost"] for r in failed)),
        usd_per_valid=usd(spent, len(valid)),
        usd_per_correct=usd(spent, hit),
        usd_per_correct_warning=usd(spent, n["tp"]),
        median_ms=median(r["ms"] for r in rows),
        input_tokens=sum(r["input"] for r in rows),
        output_tokens=sum(r["output"] for r in rows),
        accepted_median_output=median(r["output"] for r in valid) if valid else None,
        rejected_median_output=median(r["output"] for r in failed) if failed else None,
    )


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from strings(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from strings(value)


def strata(data):
    groups = defaultdict(list)
    for r in data.values():
        m = META[r["i"]]
        fields = {
            k: m[k]
            for k in ("expected", "kind", "evidence", "family", "split", "rule_type", "category")
        }
        words = list(strings(m["product"]))
        fields["literal_pattern"] = str(
            any(knowledge.UNSAFE.search(s) or worker.CLAIM.search(s) for s in words)
        )
        fields["and_or"] = str(any("and/or" in s.lower() for s in words))
        for field, value in fields.items():
            for c in ("all", r["c"]):
                groups[field, value, c].append(r)
    for (field, value, c), rows in sorted(groups.items()):
        yield dict(field=field, value=value, condition=c, **summarize(rows))


def clusters(ids):
    # Graph components are shared recipes or identical product records, with transitive merges.
    neighbors = {i: {i} for i in ids}
    for i, j in combinations(ids, 2):
        a, b = META[i], META[j]
        if a["product"] == b["product"] or (a["recipe"] and a["recipe"] == b["recipe"]):
            neighbors[i].add(j)
            neighbors[j].add(i)
    taken = set()
    for i in ids:
        if i in taken:
            continue
        pending = [i]
        cluster = []
        while pending:
            j = pending.pop()
            if j in taken:
                continue
            taken.add(j)
            cluster.append(j)
            pending.extend(neighbors[j] - taken)
        yield cluster


def resample(ids, vectors):
    groups = list(clusters(ids))
    rng = random.Random(25122026)
    sizes = list(map(len, groups))
    columns = [[sum(v[i] for i in g) for g in groups] for v in vectors]
    draws = [[] for _ in columns]
    for _ in range(10000):
        sample = rng.choices(range(len(groups)), k=len(groups))
        n = sum(map(sizes.__getitem__, sample))
        for total, col in zip(draws, columns):
            total.append(100 * sum(map(col.__getitem__, sample)) / n)
    for col in draws:
        col.sort()
        yield len(groups), round(col[250], 3), round(col[9749], 3)


def paired(data):
    contrasts = list(combinations(CONDITIONS, 2))
    historic = {(r["view"], r["first"], r["second"]): r for r in load_csv("comparisons")}
    assert len(historic) == 30
    for view, ids in VIEWS.items():
        det = [i for i in ids if META[i]["expected"] != "U"]

        def bands(items, metric):
            return list(
                resample(
                    items,
                    [
                        {i: int(data[i, a][metric]) - int(data[i, b][metric]) for i in items}
                        for a, b in contrasts
                    ],
                )
            )

        for (a, b), accuracy, validity in zip(
            contrasts, bands(det, "correct"), bands(ids, "valid")
        ):
            group = [(data[i, a], data[i, b]) for i in det]
            valid = [(x, y) for x, y in group if x["valid"] and y["valid"]]

            def wins(arr):
                return sum(x["correct"] and not y["correct"] for x, y in arr), sum(
                    y["correct"] and not x["correct"] for x, y in arr
                )

            left, right = wins(group)
            lpass, rpass = wins(valid)
            old = historic[view, a, b]
            delta = round(100 * (left - right) / len(det), 3)
            assert (left, right, delta, *accuracy) == tuple(
                float(old[k])
                for k in (
                    "first_only",
                    "second_only",
                    "first_minus_second_pp",
                    "clusters",
                    "low_pp",
                    "high_pp",
                )
            )
            first_valid = sum(data[i, a]["valid"] and not data[i, b]["valid"] for i in ids)
            second_valid = sum(data[i, b]["valid"] and not data[i, a]["valid"] for i in ids)
            yield dict(
                view=view,
                a=a,
                b=b,
                n=len(ids),
                a_valid_only=first_valid,
                b_valid_only=second_valid,
                valid_delta_pp=round(100 * (first_valid - second_valid) / len(ids), 3),
                valid_clusters=validity[0],
                valid_low_pp=validity[1],
                valid_high_pp=validity[2],
                determinate=len(det),
                a_only_correct=left,
                b_only_correct=right,
                strict_delta_pp=delta,
                clusters=accuracy[0],
                low_pp=accuracy[1],
                high_pp=accuracy[2],
                both_valid_det=len(valid),
                a_correct_matched=sum(x["correct"] for x, y in valid),
                b_correct_matched=sum(y["correct"] for x, y in valid),
                a_only_matched=lpass,
                b_only_matched=rpass,
                a_win_on_b_rejection=left - lpass,
                b_win_on_a_rejection=right - rpass,
                both_invalid_det=sum(not x["valid"] and not y["valid"] for x, y in group),
                best_a_minus_worst_b_pp=round(
                    100 * (left - right + sum(not x["valid"] for x, y in group)) / len(det), 3
                ),
                worst_a_minus_best_b_pp=round(
                    100 * (left - right - sum(not y["valid"] for x, y in group)) / len(det), 3
                ),
            )


def build():
    data = evidence()
    tests, compound, replayed = suite()
    rows = list(data.values())
    metrics = []
    original = {(r["view"], r["condition"]): r for r in load_csv("scores")}
    dist = list(strata(data))
    for view, ids in VIEWS.items():
        for c in CONDITIONS + ["all"]:
            rr = [r for r in rows if r["i"] in ids and c in ("all", r["c"])]
            metrics.append(dict(view=view, condition=c, **summarize(rr)))
    for rec in metrics + dist:
        if rec["condition"] == "all" or rec.get("field") in ("literal_pattern", "and_or"):
            continue
        name = rec["view"] if "view" in rec else rec["field"] + "/" + rec["value"]
        old = original[name, rec["condition"]]
        for k, v in dict(
            n="planned",
            valid="valid",
            rejected="failed_validation",
            correct="strict_correct",
            determinate="determinate",
            tp="tp",
            tn="tn",
            false_alarm="false_alarm",
            miss="false_reassurance",
            withheld="withheld",
            wrong_type="wrong_relation",
            usd="usage_usd",
            input_tokens="input_tokens",
            output_tokens="output_tokens",
            probe_negative="probe_reassurance",
        ).items():
            assert D(str(rec[k])) == D(old[v]), (name, k)
    assert len(original) == 282
    assert (
        sum(
            1
            for r in metrics + dist
            if r["condition"] != "all" and r.get("field") not in ("literal_pattern", "and_or")
        )
        == 282
    )
    packet = exp.body(worker, IDS[0], "A", "current")
    for i in IDS:
        for c in CONDITIONS:
            m, p = c.split("/")
            body = exp.body(worker, i, p, m)
            assert body["response_format"] == packet["response_format"]
            assert body["messages"][1] == exp.body(worker, i, "A", "current")["messages"][1]
    comparisons = list(paired(data))
    for code in ("fn", "fp", "wrong_warning", "unsupported_probe"):
        assert (
            sum(r["result"] == code for r in rows)
            == dict(fn=3, fp=16, wrong_warning=10, unsupported_probe=1)[code]
        )
    issues = [
        dict(
            case=r["i"],
            condition=r["c"],
            expected=r["ref"],
            returned=r["decision"],
            issue=r["result"],
            in_sensitivity=r["i"] in VIEWS["sensitivity"],
        )
        for r in rows
        if r["result"] in ("fn", "fp", "wrong_warning", "unsupported_probe")
    ]
    bad = [r for r in rows if not r["valid"]]
    summary = dict(
        manifest=ID,
        source_hash=cfg["source_hash"],
        packets=cfg["packets"],
        validated_attempts=len(rows),
        total_usd=usd(sum(r["cost"] for r in rows)),
        checks=len(tests),
        combinations=compound,
        privacy_sentinels=3,
        synthetic_attempt_checks=replayed,
        schema_shaped_rejections=sum(t["schema"] is True and not t["accepted"] for t in tests),
        rejected=len(bad),
        rejected_output_range=[min(r["output"] for r in bad), max(r["output"] for r in bad)],
        normalized_pairs_checked=len(rows) - len(bad),
        six_valid=[i for i in IDS if all(data[i, c]["valid"] for c in CONDITIONS)],
        zero_valid=[i for i in IDS if not any(data[i, c]["valid"] for c in CONDITIONS)],
    )
    return summary, dict(
        metrics=metrics, strata=dist, paired=comparisons, tests=tests, issues=issues
    )


def render(rows):
    buff = io.StringIO(newline="")
    out = csv.DictWriter(buff, fieldnames=rows[0].keys(), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return buff.getvalue()


def main():
    if sys.argv[1:] not in ([], ["--write"]):
        raise SystemExit(
            "No arguments for verification. --write creates a new results directory only."
        )
    summary, tables = build()
    files = {k + ".csv": render(v) for k, v in tables.items()}
    files["summary.json"] = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    dest = HERE / "results"
    if sys.argv[1:]:
        dest.mkdir(exist_ok=False)
    for filename, body in files.items():
        target = dest / filename
        if sys.argv[1:]:
            with target.open("x", encoding="utf-8", newline="") as f:
                f.write(body)
        assert target.read_text(encoding="utf-8") == body, filename
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
