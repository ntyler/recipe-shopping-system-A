"""Frozen Pantry v1. Run from the project root with python -IB tests/food_accuracy/run.py."""
import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cases import CASES


def check_frozen():
    digest = hashlib.sha256(json.dumps(CASES, sort_keys=True).encode()).hexdigest()
    if digest != (HERE / "frozen.sha256").read_text().strip():
        raise ValueError("Pantry v1 expectations changed")
    return digest


@contextmanager
def sandbox(root):
    # CLI process only. Never import the application in the real project folder.
    previous = Path.cwd()
    root = Path(root).resolve()
    if os.name == "nt":
        sys.path.append(str(Path(sys.base_prefix) / "Lib" / "site-packages"))
    with tempfile.TemporaryDirectory(prefix="pantry_v1_") as directory:
        base = Path(directory)
        package = root / "PushShoppingList"
        for folder in ("", "routes", "services", "workers"):
            for path in (package / folder).glob("*.py"):
                target = base / path.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        for name in ("health_conditions.json", "iso_4217_currency_symbols_2026-01-01.csv"):
            path = package / "data" / name
            if path.is_file():
                dest = base / "PushShoppingList/data"
                dest.mkdir(exist_ok=True)
                shutil.copyfile(path, dest / name)
        os.chdir(base)
        sys.path.insert(0, str(base))
        keep = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env.update(USERPROFILE=directory, HOME=directory, APPDATA=directory, LOCALAPPDATA=directory,
                   SHOPPING_APP_ENV="testing")
        try:
            with patch.dict(os.environ, env, clear=True):
                yield
        finally:
            sys.path.remove(str(base))
            os.chdir(previous)


def classify(check):
    if check.get("presence") == "confirmed":
        return "P"
    return {"potential_conflict": "M", "cross_contact": "X", "unknown": "U",
            "confirmed_conflict": "P", "verified_compatible": "V",
            "no_identified_conflict": "N"}.get(check.get("state")) or {
                "required": "R", "preferred": "F", "missing": "A", "blocked": "P",
                "unknown": "U", "review": "M", "no_match": "N"}[check["outcome"]]


def explanation(check):
    # Observable structure, not a semantic or clinical judgment.
    return bool(check.get("label") and check.get("source") and
                (check.get("chain") or check.get("term")) and
                (classify(check) not in "MXU" or
                 any(token in str(check).lower() for token in ("check", "verify", "ask", "review label"))))


def observe(c, cached=False):
    from PushShoppingList.services import product_food_checks as food, ingredient_assessments as ai
    rules = {c["category"]: [c["rule"]]}
    product = c["original"]
    info = dict(enabled=False, model="synthetic", rows={}, custom=True)
    if cached and c["cache"]:
        info["rows"][ai.identity(c["name"])] = dict(
            version=ai.VERSION, model="synthetic", checked=time.time(), independent=True,
            variable=True, explanation="Possible source. Check the current label.",
            edges=[dict(kind="possible", target=c["cache"])])
    parts = ""
    with patch.object(ai, "snapshot", return_value=info):
        if c["recipe"]:
            # Evaluate selected ingredients only. A recipe title is not a product declaration.
            product = {"ingredients": product["ingredients"]}
            parts = "".join(classify(food.evaluate_product({"ingredients": [i]}, rules)["checks"][0])
                            for i in product["ingredients"])
        result = food.evaluate_product(product, rules)
    check = result["checks"][0]
    state = classify(check)
    expected = c["expected"]
    source = check.get("source", "")
    provenance = check.get("provenance", "")
    acceptable = state in [expected, *c["alternatives"]]
    attribution = {"warning": ("Allergen statement", "Ingredients"),
                   "description": ("Description",), "attribute": ("Ingredients", "Product attributes")}
    attributed = any(source.startswith(s) for s in attribution.get(c["evidence"], ("Ingredients",)))
    if expected == "V":
        attributed = "Product attributes" in provenance
    if provenance.startswith("ai"):
        attributed = bool(cached and c["cache"] and state in "MXU")
    flags = dict(
        valid=acceptable, exact=state == expected,
        reassured=expected in "PMXUA" and state in "NVRF" and not result["needs_review"],
        unsupported=state in "PVRF" and state != expected,
        attributed=attributed, explained=explanation(check), blocked=bool(result["blocked_by"]))
    return dict(id=c["id"], actual=state, parts=parts, **flags)


def ratio(a, b):
    return round(a / b, 4) if b else None


def summarize(records):
    cases = {c["id"]: c for c in CASES}
    rows = [(cases[r["id"]], r) for r in records]
    binary = [(c, r) for c, r in rows if c["expected"] in "PN" and c["category"] in ("avoid", "review")
              and c["verification"] != "unresolved"]
    # Strict presence decisions only. Withheld decisions are broken out.
    count = Counter(c["expected"] + r["actual"] for c, r in binary)
    tp, tn, fp, fn = (count[k] for k in ("PP", "NN", "NP", "PN"))
    definitive = [(c, r) for c, r in rows if c["verification"] != "unresolved"]
    positive = sum(c["expected"] == "P" for c, r in binary)
    risks = [(c, r) for c, r in rows if c["expected"] in "PMXUA"]
    asserted = [(c, r) for c, r in rows if r["actual"] in "PVRF"]
    findings = [(c, r) for c, r in rows if r["actual"] in "PMXVFR"]
    links = [(c, r) for c, r in definitive if c["relationship"] != "direct"]
    legs = [a == b for c, r in rows if c["recipe"] for a, b in zip(c["recipe"]["components"], r["parts"])]
    return dict(n=len(rows), eligible=len(definitive), exact=sum(r["exact"] for c, r in definitive),
                accepted=sum(r["valid"] for c, r in definitive),
                binary=len(binary), tp=tp, tn=tn, fp=fp, fn=fn, abstain=len(binary)-tp-tn-fp-fn,
                precision=ratio(tp, tp+fp), recall=ratio(tp, tp+fn), specificity=ratio(tn, tn+fp),
                f1=ratio(2*tp, 2*tp+fp+fn), recall_all=ratio(tp, positive),
                specificity_all=ratio(tn, len(binary)-positive), unresolved=sum(r["actual"] in "MXU" for c, r in rows),
                unknown=sum(r["actual"] == "U" for c, r in rows),
                reassurance=[sum(r["reassured"] for c, r in risks), len(risks)],
                compatibility=[sum(r["actual"] == "V" and c["expected"] != "V" for c, r in rows),
                               sum(r["actual"] == "V" for c, r in rows)],
                assertions=[sum(r["unsupported"] for c, r in asserted), len(asserted)],
                attribution=[sum(r["attributed"] for c, r in findings), len(findings)],
                explanations=[sum(r["explained"] for c, r in findings), len(findings)],
                relationships=[sum(r["exact"] for c, r in links), len(links)],
                components=[sum(legs), len(legs)])


def metrics(records):
    index = {c["id"]: c for c in CASES}
    groups = {"all": summarize(records)}
    for field in ("split", "category", "ingredient_category", "evidence", "complexity", "relationship",
                  "scope", "restriction", "expected", "verification", "cache"):
        for value in sorted(set(str(index[r["id"]][field]) for r in records)):
            groups[field + "/" + value] = summarize([r for r in records if str(index[r["id"]][field]) == value])
    return groups


def evaluate(cached=False, split=None):
    return [observe(c, cached) for c in CASES if not split or c["split"] == split]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=HERE.parents[1])
    parser.add_argument("--cached", action="store_true", help="inject simulated composition evidence only")
    parser.add_argument("--split", choices=["dev", "held"])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    digest = check_frozen()
    with sandbox(args.root), patch("socket.socket.connect", side_effect=RuntimeError("offline")):
        records = evaluate(args.cached, args.split)
    report = dict(v1=digest, simulated_cache=args.cached, cases=records, metrics=metrics(records))
    if args.out:
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
    print(json.dumps(report["metrics"]["all"], indent=2))
