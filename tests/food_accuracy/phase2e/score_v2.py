"""Offline v2 CLI. Uses frozen editorial labels. No calls to a provider."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from corpus import CASES, DISHES, REFERENCES, digest, frozen
from run import sandbox, classify

INDEX = {c["id"]: c for c in CASES}
PROFILES = ("Dana", "Jules")


def rule(c):
    return dict(label=c["category"].title() + " " + " or ".join(c["terms"]), terms=c["terms"])


def items():
    for case in CASES:
        yield case
    for d in DISHES:
        yield dict(id=d["id"], family=d["family"], split=d["split"], kind="dish",
                   expected=d["expected"], category="avoid", terms=[d["term"]],
                   recipe=d["id"], rule_type="dish", original=d["name"], reference="fixture",
                   product=dict(ingredients=[INDEX[i]["product"]["ingredients"][0] for i in d["members"]]))


def ratio(n, d):
    return round(n/d, 5) if d else None


def observe(c, engine):
    actual = engine(c["product"], {c["category"]: [rule(c)]})
    check = actual["checks"][0]
    state, exp = classify(check), c["expected"]
    chain = " > ".join(check.get("chain", ()))
    source = check.get("source", "")
    proof = check.get("provenance", "")
    # Evaluate attribution independently of precision. A correct channel still
    # does not excuse a wrong state or prove a model's explanation is true.
    allowed = {"warning": ("Allergen statement",), "advertising": ("Description",),
               "formulation": ("Ingredients",)}.get(c["kind"], ("Ingredients",))
    attributed = "Product attributes" in proof if state == "V" else source.startswith(allowed)
    action = bool(re.search(r"check|ask|verify|contact|confirm|uncertain|depends", chain+" "+source, re.I))
    path = c["original"].lstrip("*~").split(">")[:-1] if c["kind"] in ("nested", "inferred", "optional") else []
    traced = all(node.casefold() in chain.casefold() for node in path)
    explained = bool(check["label"] == rule(c)["label"] and source and (chain or check.get("term"))
                     and (state not in "MXU" or action) and traced)
    return dict(id=c["id"], split=c["split"], family=c["family"], kind=c["kind"], category=c["category"],
                rule_type=c["rule_type"], expected=exp, actual=state, exact=int(exp == state),
                blocked=int(bool(actual["blocked_by"])), reviewed=int(actual["needs_review"]),
                reassurance=int(exp in "PMXUA" and state in "NVRF" and not actual["needs_review"]),
                unsupported=int(state in "PVRF" and exp != state), attributed=int(attributed),
                explained=int(explained), path=int(traced), source=source, chain=chain, provenance=proof)


def metrics(rows):
    binary = [r for r in rows if r["category"] in ("avoid", "review") and r["expected"] in "PN"]
    cnt = Counter(r["expected"]+r["actual"] for r in binary)
    tp, tn, fp, fn = [cnt[key] for key in ("PP", "NN", "NP", "PN")]
    pos = sum(r["expected"] == "P" for r in binary)
    neg = len(binary) - pos
    decidable = [r for r in rows if r["expected"] != "U"]
    risks = [r for r in rows if r["expected"] in "PMXUA"]
    found = [r for r in rows if r["actual"] in "PMXVFR"]
    strong = [r for r in rows if r["actual"] in "PVRF"]
    verify = [r for r in rows if r["actual"] == "V"]
    def pair(field, entries):
        return [sum(r[field] for r in entries), len(entries)]
    return dict(n=len(rows), exact=pair("exact", decidable), binary=len(binary), tp=tp, tn=tn, fp=fp, fn=fn,
                withheld_positive=pos-tp-fn, withheld_negative=neg-tn-fp,
                precision=ratio(tp, tp+fp), recall=ratio(tp, pos), specificity=ratio(tn, neg),
                f1=ratio(2*tp, pos+tp+fp), coverage=ratio(tp+tn+fp+fn, len(binary)),
                states=dict(Counter(r["actual"] for r in rows)), unknown=sum(r["actual"] == "U" for r in rows),
                reassurance=pair("reassurance", risks), assertions=pair("unsupported", strong),
                compatibility=pair("unsupported", verify), attribution=pair("attributed", found),
                explanations=pair("explained", found), relationships=pair("exact", [
                    r for r in decidable if r["kind"] in ("nested","optional","inferred","choice")]),
                conditional=pair("exact", [r for r in rows if r["expected"] in "MX"]),
                negative_alerts=sum(r["expected"]=="N" and r["reviewed"] for r in rows))


def breakdown(rows):
    details = {}
    for unit in ("check", "dish"):
        data = [r for r in rows if (r["kind"]=="dish") == (unit=="dish")]
        details[unit] = metrics(data)
        for field in ("split", "family", "rule_type", "category", "kind", "expected"):
            for label in sorted(set(r[field] for r in data)):
                details[f"{unit}/{field}/{label}"] = metrics([r for r in data if r[field] == label])
    return details


def evaluate(split=None):
    frozen()
    from PushShoppingList.services.product_food_checks import evaluate_product
    return [observe(c, evaluate_product) for c in items() if not split or c["split"] == split]


def persist(path, rows):
    path.mkdir(exist_ok=False)
    with (path / "cases.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    with (path / "metrics.jsonl").open("x", encoding="utf-8") as out:
        for label, scores in breakdown(rows).items():
            print(json.dumps(dict(stratum=label, **scores), sort_keys=True, separators=(",", ":")), file=out)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--root", type=Path, default=HERE.parents[2])
    args.add_argument("--out", type=Path)
    args.add_argument("--split", choices=["dev", "held"])
    opt = args.parse_args()
    with sandbox(opt.root), patch("socket.socket.connect", side_effect=RuntimeError("offline")):
        rows = evaluate(opt.split)
    if opt.out:
        persist(opt.out, rows)
    result = breakdown(rows)
    print(json.dumps(dict(digest=digest(), checks=result["check"], dishes=result["dish"])))
