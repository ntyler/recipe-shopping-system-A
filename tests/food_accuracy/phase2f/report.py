"""Read the single Phase 2F ledger in read-only mode. No API, dry run or application imports."""
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from statistics import mean, median
import csv
import json
import math
import random
import sys

if not __debug__:
    raise RuntimeError("Run without optimization to preserve the verification checks")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "phase2e"))
import experiment as exp

APPROVED = "f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c"
FOLDER = Path.home().resolve() / ("pantry-evaluation-" + APPROVED)
CONFIG = exp.read(FOLDER / "manifest.json")
assert exp.fingerprint(CONFIG) == APPROVED
IDS = CONFIG["ids"]
CONDITIONS = [m + "/" + p for m in CONFIG["model_order"] for p in CONFIG["prompts"]]
EXPECTED = {i: exp.BY_ID[i]["expected"] for i in IDS}
DET = [i for i in IDS if EXPECTED[i] != "U"]
SENS = [i for i in IDS if i not in exp.SCOPE_REVIEW]
assert len(IDS) == len(set(IDS)) == 120 and len(DET) == 115 and len(SENS) == 112
assert Counter(EXPECTED.values()) == dict(P=47, M=23, X=11, N=34, U=5)
assert exp.digest() == CONFIG["corpus"]
run = exp.report(FOLDER)
assert run["planned"] == 720 and Decimal(run["budget"]) == 16
assert Decimal(run["accounted_usd"]) <= 16 and run["reserved"] <= 720
data = {c: {r["cid"]: r for r in run["detail"].get(c, [])} for c in CONDITIONS}
short = dict(no_indication="N", potential_conflict="P", cross_contact="X", verify="V", unknown="U")


def decision(r):
    return (
        short[r["pair"]["finding"]] if "pair" in r else "-" if r["result"] == "interrupted" else "!"
    )


def tag_order(i):
    return sorted(CONDITIONS, key=lambda c: exp.fingerprint([APPROVED, "review", i, c]))


def blind_id(i, c):
    return "%03d%s" % (IDS.index(i) + 1, "abcdef"[tag_order(i).index(c)])


def inspect_cases(first, last):
    for n in range(first, last + 1):
        i = IDS[n - 1]
        responses = [(blind_id(i, c), data[c].get(i)) for c in tag_order(i)]
        if any(not r or r["result"] == "interrupted" for _, r in responses):
            break
        meta = exp.BY_ID[i]
        print(n, i, meta["category"], "/".join(meta["terms"]), exp.serial(meta["product"]))
        for ref, r in responses:
            p = r.get("pair", {})
            print(
                ref[-1] + decision(r),
                (p["reason"] + " | " + p["verify"])
                if p.get("finding") in ("potential_conflict", "cross_contact", "verify")
                else "",
            )


# The editorial review covers all delivered warning and verify texts. Unknown text
# is supplied by the validator, so it cannot be rated as authored by the model.
def ratio(n, d):
    return round(n / d, 6) if d else None


def summary(c, ids):
    rs = [data[c][i] for i in ids if i in data[c]]
    det = [i for i in ids if EXPECTED[i] != "U"]
    pos = sum(EXPECTED[i] in "PMX" for i in ids)
    neg = len(det) - pos
    n = Counter(r["result"] for r in rs)
    tp, tn, fp, wrong = (n[k] for k in ("tp", "tn", "fp", "wrong_warning"))
    broad = tp + wrong
    valid = sum("pair" in r for r in rs)
    times = sorted(r["ms"] for r in rs if "ms" in r)
    known = [r for r in rs if "usage_usd" in r]
    usd = sum((Decimal(r["usage_usd"]) for r in known), Decimal(0))
    charge = sum((Decimal(r["debit"]) for r in rs), Decimal(0))
    flagged = [r for r in rs if decision(r) in ("P", "X")]
    texts = [r for r in rs if decision(r) in ("P", "X", "V")]
    probes = [r for r in rs if EXPECTED[r["cid"]] == "U"]
    reasons = Counter(r.get("stage") for r in rs)

    def passes(field, subset):
        return sum(field not in NOTES.get(blind_id(r["cid"], c), [""])[0] for r in subset)

    def unit(count):
        return (
            str((usd / count).quantize(Decimal("0.00000001")))
            if count and len(known) == len(ids)
            else None
        )

    return dict(
        planned=len(ids),
        attempts=len(rs),
        unattempted=len(ids) - len(rs),
        interrupted=n["interrupted"],
        failed_request=reasons["request"],
        failed_usage=reasons["usage"],
        failed_completion=reasons["completion"],
        failed_json=reasons["json"],
        failed_validation=reasons["validation"],
        valid=valid,
        failures=n["failure"],
        invalid_rate=ratio(len(rs) - valid, len(rs)),
        determinate=len(det),
        strict_correct=tp + tn,
        strict_accuracy=ratio(tp + tn, len(det)),
        broad_correct=broad + tn,
        broad_accuracy=ratio(broad + tn, len(det)),
        concerns=pos,
        negatives=neg,
        tp=tp,
        tn=tn,
        false_alarm=fp,
        wrong_relation=wrong,
        withheld=n["abstain"],
        false_reassurance=n["fn"],
        invalid_concern=sum("pair" not in r and EXPECTED[r["cid"]] in "PMX" for r in rs),
        invalid_negative=sum("pair" not in r and EXPECTED[r["cid"]] == "N" for r in rs),
        withheld_concern=sum(r["result"] == "abstain" and EXPECTED[r["cid"]] in "PMX" for r in rs),
        strict_recall=ratio(tp, pos),
        broad_recall=ratio(broad, pos),
        specificity=ratio(tn, neg),
        strict_precision=ratio(tp, tp + fp),
        broad_precision=ratio(broad, broad + fp),
        strict_f1=ratio(2 * tp, pos + tp + fp),
        broad_f1=ratio(2 * broad, pos + broad + fp),
        probes=len(ids) - len(det),
        probe_unresolved=n["unresolved_probe"],
        probe_reassurance=sum(decision(r) == "N" for r in probes),
        probe_flag=sum(decision(r) in ("P", "X") for r in probes),
        probe_invalid=sum("pair" not in r for r in probes),
        flags=len(flagged),
        complete=sum(bool(r["pair"]["reason"] and r["pair"]["verify"]) for r in flagged),
        applicable=passes("a", flagged),
        supported=passes("s", flagged),
        qualified=passes("c", flagged),
        useful=passes("v", flagged),
        reviewed_texts=len(texts),
        unsupported_texts=len(texts) - passes("s", texts),
        useful_texts=passes("v", texts),
        template_unknown=sum(decision(r) == "U" for r in rs),
        metered=len(known),
        input_tokens=sum(r["input"] for r in known),
        cached_tokens=sum(r["cached"] for r in known),
        output_tokens=sum(r["output"] for r in known),
        usage_usd=str(usd),
        debit_usd=str(charge),
        usd_per_correct_flag=unit(tp),
        usd_per_correct=unit(tp + tn),
        usd_per_attempt=unit(len(rs)),
        mean_ms=round(mean(times), 2) if times else None,
        median_ms=median(times) if times else None,
        p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
    )


def grouped(ids):
    # Connected components keep both repeated dishes and repeated product records together.
    owner = {i: i for i in ids}
    seen = {}
    for i in ids:
        meta = exp.BY_ID[i]
        labels = [("product", exp.serial(meta["product"]))]
        if meta["recipe"]:
            labels.append(("dish", meta["recipe"]))
        for label in labels:
            other = seen.setdefault(label, i)
            src, dst = owner[other], owner[i]
            if src != dst:
                owner = {k: (dst if root == src else root) for k, root in owner.items()}
    groups = defaultdict(list)
    for i in ids:
        groups[owner[i]].append(i)
    return list(groups.values())


def paired(view, ids, count=10000):
    ids = [i for i in ids if EXPECTED[i] != "U"]
    clusters = grouped(ids)
    pairs = list(combinations(CONDITIONS, 2))

    def credit(i, c):
        return int(data[c][i]["result"] in ("tp", "tn"))

    for a, b in pairs:
        diff = {i: credit(i, a) - credit(i, b) for i in ids}
        sizes = [len(g) for g in clusters]
        sums = [sum(diff[i] for i in g) for g in clusters]
        # Same deterministic draws for every paired contrast in this view.
        rng = random.Random(25122026)
        sample = []
        for _ in range(count):
            draw = rng.choices(range(len(clusters)), k=len(clusters))
            sample.append(100 * sum(sums[k] for k in draw) / sum(sizes[k] for k in draw))
        sample.sort()
        yield dict(
            view=view,
            first=a,
            second=b,
            determinate=len(ids),
            clusters=len(clusters),
            first_only=list(diff.values()).count(1),
            second_only=list(diff.values()).count(-1),
            both_correct=sum(credit(i, a) * credit(i, b) for i in ids),
            neither=sum(credit(i, a) + credit(i, b) == 0 for i in ids),
            first_minus_second_pp=round(100 * sum(diff.values()) / len(ids), 3),
            low_pp=round(sample[int(0.025 * count)], 3),
            high_pp=round(sample[int(0.975 * count) - 1], 3),
            different_outcomes=sum(decision(data[a][i]) != decision(data[b][i]) for i in ids),
            different_valid=sum(
                "pair" in data[a][i]
                and "pair" in data[b][i]
                and decision(data[a][i]) != decision(data[b][i])
                for i in ids
            ),
        )


def outputs():
    assert run["remaining"] == 0 and not run["interrupted"]
    assert all(set(data[c]) == set(IDS) for c in CONDITIONS)
    assert all("usage_usd" in r and r.get("trial") == 1 for m in data.values() for r in m.values())
    assert all(
        exp.classify(i, r["pair"]["finding"]) == r["result"]
        for c in CONDITIONS
        for i, r in data[c].items()
        if "pair" in r
    )
    assert all(
        sum(data[c][i].get("stage") == "validation" for i in IDS)
        == run["scores"][c]["failures"].get("validation", 0)
        for c in CONDITIONS
    )
    views = {"primary": IDS, "sensitivity": SENS}
    for k in ("family", "split", "kind", "evidence", "rule_type", "category", "expected"):
        for value in sorted({exp.BY_ID[i][k] for i in IDS}):
            views[k + "/" + value] = [i for i in IDS if exp.BY_ID[i][k] == value]
    metrics = [
        dict(view=label, condition=c, **summary(c, ids))
        for label, ids in views.items()
        for c in CONDITIONS
    ]
    headline = metrics[:6]
    assert sum(Decimal(m["usage_usd"]) for m in headline) == Decimal(run["usage_usd"])
    assert sum(Decimal(m["debit_usd"]) for m in headline) == Decimal(run["accounted_usd"])
    for m in headline:
        assert (
            m["tp"]
            + m["wrong_relation"]
            + m["false_reassurance"]
            + m["withheld_concern"]
            + m["invalid_concern"]
            == 81
        )
        assert (
            m["tn"]
            + m["false_alarm"]
            + m["withheld"]
            - m["withheld_concern"]
            + m["invalid_negative"]
            == 34
        )
        assert (
            m["probe_invalid"] + m["probe_unresolved"] + m["probe_flag"] + m["probe_reassurance"]
            == 5
        )
        sc = run["scores"][m["condition"]]
        assert (m["strict_precision"], m["strict_recall"], m["strict_f1"]) == (
            sc["precision"],
            sc["recall"],
            sc["f1"],
        )
    pairs = [p for label in ("primary", "sensitivity") for p in paired(label, views[label])]
    matrix, review = [], []
    for n, i in enumerate(IDS, 1):
        meta = exp.BY_ID[i]
        row = dict(
            number=n,
            case=i,
            expected=EXPECTED[i],
            family=meta["family"],
            split=meta["split"],
            sensitivity=int(i in SENS),
            category=meta["category"],
            terms=" / ".join(meta["terms"]),
        )
        for c in CONDITIONS:
            r = data[c][i]
            code = decision(r)
            row[c] = code
            bid = blind_id(i, c)
            rubric, note = NOTES.get(bid, ("", ""))
            seen = code in ("P", "X", "V")
            if not seen:
                assert not rubric
            review.append(
                dict(
                    case=i,
                    ref=bid,
                    condition=c,
                    expected=EXPECTED[i],
                    decision=code,
                    score=r["result"],
                    stage=r.get("stage", ""),
                    error=r.get("error", ""),
                    applicable=int("a" not in rubric) if seen else "",
                    supported=int("s" not in rubric) if seen else "",
                    qualified=int("c" not in rubric) if seen else "",
                    useful=int("v" not in rubric) if seen else "",
                    note=note,
                    ms=r["ms"],
                    input_tokens=r["input"],
                    cached_tokens=r["cached"],
                    output_tokens=r["output"],
                    usage_usd=r["usage_usd"],
                    debit_usd=r["debit"],
                )
            )
        matrix.append(row)
    assert set(NOTES) <= {r["ref"] for r in review}
    return {"scores": metrics, "comparisons": pairs, "cases": matrix, "review": review}


def csv_bytes(rows):
    import io

    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def main():
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inspect", type=int, nargs=2, metavar=("FIRST", "LAST"))
    p.add_argument(
        "--out",
        type=Path,
        help="Export to a new directory. The default is to verify the saved tables.",
    )
    args = p.parse_args()
    if args.inspect:
        first, last = args.inspect
        assert 1 <= first <= last <= 120
        inspect_cases(first, last)
        return
    files = outputs()
    if args.out:
        if args.out.resolve().is_relative_to(FOLDER):
            raise ValueError("Keep exports separate from the ledger")
        args.out.mkdir(exist_ok=False)
    for name, rows in files.items():
        content = csv_bytes(rows)
        if args.out:
            (args.out / (name + ".csv")).write_bytes(content)
        else:
            assert (
                (HERE / "tables" / (name + ".csv")).read_bytes().replace(b"\r\n", b"\n") == content
            ), name
        print(name, len(rows))
    print("Reconciled metered USD", run["usage_usd"])


if __name__ == "__main__":
    NOTES = exp.read(HERE / "editorial.json")
    main()
