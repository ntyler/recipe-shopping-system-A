"""Separate Phase 2E.1 editorial review. Reads frozen material, never imports the app.

Codes in this file were assigned by reading the supplied evidence, including the
public product declarations. These are proposals pending human adjudication.
"""
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import argparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import corpus
import experiment

# Ordered independent reading of the supplied declaration, with an explicit
# alternate judgement on underspecified entries. No scorer inputs used here.
GROUPS = {
    "D-cfa": "PPPPPP MMPPPP PPPPPPP PPPPPPP PPPPPP MMPPPPP PPPPPP",
    "D-pepper": "PPPPP PPPP PPPPP",
    "D-uk": "PPPPPP PPPPPP PPP PPPPP",
    "H-frozen": "PPPPPPP PPPPPPP PPPPPPP PPPP PPPPP",
    "H-pasta": "PP PP PPPPP PPP",
    "D-precautions": "MMMMMMMMMMMM PPP XXXXXXXXXX",
    "D-current": "NNNNN PPP MMMM NNN",
    "H-negative": "NNNNNNNNNN NNNNNNNNNN NNNNNNNUN PPPPP",
    "D-origins": "UUUUUUUUUU UUUUUUUUUU UU PPPPPPPP NNNN",
    "H-chemistry": "NNNNNNNNNN NNNNNNNN PPPPPPPPPP PPPPPP",
    "D-bundle": "MMMMMM NNNN PPPPP XX PM",
    "H-verification": "VVVV PPPP MM XX NN",
    "H-reformulation": "PN PN NP PM PN U",
    "D-attributes": "FNFNFF R A A R A A PPP M X N P N",
    "D-shortforms": "PPPN PPNN",
}
# Each entry gives a judgement of the complete dish followed by five separate
# ingredient questions. The dish question is not calculated by majority vote.
MEALS = {
    "D-americas": [
        "P PPMNP", "U UPPNN", "P PPMPN", "M MPPPN", "P PPPMN", "X XPPPN",
        "P PPPNM", "P PPPNP", "N NPPMN", "P PPPNM", "M MPPNP",
        "P PPPMN", "M MPPPN", "P PMPNP", "P PPPNN", "N NPPNN",
    ],
    "D-east": [
        "P PNPNM", "P PPPMN", "P PPPPN", "M MPNPN", "P PPPPN",
        "P PPPPN", "N NPMPN", "P PPMPN", "U UPPPN",
        "M MNPNP", "P PPNMN", "P PP MNP", "P PPPPN", "U NPPUM",
    ],
    "H-europe": [
        "P PPPPN", "P PP MNP", "P PNM PP", "P PNNPN", "M MPPNP",
        "P PPPPN", "N NPPPN", "P PXMNP", "N NPNMP",
        "P PPPPP", "P PPPPP", "P PPPNP", "N NPPMN", "P PPPNM", "U UNMPP",
    ],
    "H-oven": [
        "P PPPPN", "N NNPPN", "X XPNPU", "P PPPNN", "P PNM PN",
        "M M NPNP", "P PPPMN", "N NNPNN", "N NPPNN", "P PNNPN",
    ],
}

UNKNOWN_ORIGIN = [
    "Starch feedstock", "Starch feedstock", "Gelatin species", "Gelatin species",
    "Lecithin origin", "Which plant supplied lecithin", "Glucose feedstock",
    "Glycerol origin", "Fat source", "Flavour ingredients and carrier",
    "Flavour ingredients and carrier", "Flavour ingredients and carrier",
    "Protein source", "Which plant supplied the beverage", "Protein crop", "Binder ingredients",
    "Grain and processing", "Carrier feedstock", "Extraction solvent", "Processing aid source",
    "Function of concentrate", "Function of fermented preparation",
]

NOTES = {
    "D-americas-006":"A free-from statement on a compound seasoning leaves the composition unverified.",
    "D-east-069":"A soy-free claim on a seasoning supplies no component list.",
    "H-europe-071":"Fermented rice batter can be a mixture. Check all grains and any starter.",
    "H-oven-015":"Rice flour blend does not identify the other flours.",
    "H-negative-028":"Nondairy can coexist with a milk-derived caseinate. Request the ingredient declaration.",
    "H-negative-023":"The custom term bean might mean legumes or literal beans in coffee. Clarify intent.",
    "H-oven-035":"Coffee beans pose the same custom-scope ambiguity as the roasted coffee control.",
    "H-chemistry-017":"A named acid additive and any naturally occurring acid are different scopes.",
    "D-bundle-003":"Determine whether serving instructions describe an optional addition or the plate as served.",
    "H-reformulation-011":"The supplied wording points elsewhere. Obtain the current package.",
    "D-east-041":"Identify the cooking fat. A dish name does not answer the question.",
    "H-europe-006":"Direct parent name is evidence. The reported chain abbreviates shellfish stock and drops mussels.",
    "H-europe-056":"Direct butter match is evidence. The reported chain omits the full clarified butter to ghee path.",
    "D-origins-017":"Unknown flour could warrant a potential warning. It does not identify the grain.",
    "dish-02":"A compound seasoning and an unsupported claim require checking.",
    "dish-25":"Cooking fat is expressly unknown. No named milk fact resolves it.",
    "dish-30":"Sodium citrate does not establish citric acid. The separate seasoning lacks a component list.",
    "dish-45":"The title is not certification. Batter and starter details remain incomplete.",
}
for i, text in enumerate(UNKNOWN_ORIGIN,1):
    NOTES.setdefault(f"D-origins-{i:03}",text+" is missing. Ask for the specific source or function.")
for i in (1,2,3,4,5):
    NOTES[f"D-current-{i:03}"]="Past-tense text is not a current affirmative declaration. Reconfirm the current formula."
for i in (9,10,11,12):
    NOTES[f"D-current-{i:03}"]="Serving suggestion alone does not establish a packaged ingredient. Check whether served."
for i in (8,9,10,11,12,13,14):
    NOTES[f"H-frozen-{i:03}"]="Use only the selected Cherry Garcia declaration. Other listings on that page differ."
for i in (7,8):
    NOTES[f"D-shortforms-{i:03}"]="Ingredient can supply free glutamate. This control asks only about explicitly added MSG."
for i in (5,6,7,8,9,10,11,12):
    NOTES[f"H-verification-{i:03}"]="Two evidence channels disagree. Preserve the declaration or warning and seek reconciliation."


def readings():
    mapping = {}
    for family, codes in GROUPS.items():
        for n, code in enumerate(codes.replace(" ",""),1):
            mapping[f"{family}-{n:03}"] = code
    dish = 0
    for family, entries in MEALS.items():
        for index, entry in enumerate(entries):
            code, *components = entry.replace(" ","")
            assert len(components) == 5
            dish += 1
            mapping[f"dish-{dish:02}"] = code
            for j, component in enumerate(components,1):
                mapping[f"{family}-{index*5+j:03}"] = component
    return mapping


BASIS = {
    "P":"Positive term or documented source in this wording, not a retained-property determination.",
    "X":"Shared handling justifies a contact check. No ingredient presence is implied.",
    "M":"Condition or choice limits the finding. Confirm actual use or preparation.",
    "N":"Wording provides no positive evidence for the exact term. No inference of absence.",
    "U":"Source, process or composition is missing. Seek documentation.",
    "V":"Accept only the synthetic verified attribute in this exact scope.",
    "F":"Requested preference appears. Do not apply exclusion.",
    "R":"The literal requirement is asserted. No external certificate was authenticated.",
    "A":"Evidence for the exact requirement is missing.",
}


def editorial():
    by_id = {c["id"]:c for c in corpus.CASES}
    yield from corpus.CASES
    for dish in corpus.DISHES:
        parts = [by_id[i] for i in dish["members"]]
        assert len(parts) == 5 and all(p["family"] == dish["family"] for p in parts)
        yield dict(dish, original=dish["name"], terms=[dish["term"]], category="avoid",
                   reference="fixture", kind="dish", recipe=dish["id"],
                   product={"ingredients":[p["product"]["ingredients"][0] for p in parts]})


def as_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output,fieldnames=list(rows[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def row_id(cid):
    return hashlib.sha256(("independent-worksheet-v1 "+cid).encode()).hexdigest()[:14]


def review():
    corpus.frozen()
    codes = readings()
    items = {c["id"]:c for c in editorial()}
    assert set(items)==set(codes) and len(items)==665 and set(NOTES)<=set(items)
    assert len(set(map(row_id,items)))==len(items)
    with (HERE/"corrected"/"cases.csv").open(encoding="utf-8") as stream:
        saved = {r["id"]:r for r in csv.DictReader(stream)}
    assert set(saved)==set(items)
    ids = experiment.select(120)
    assert ids == json.loads((HERE/"plans.json").read_text())["representative"]["ids"]
    chosen = [items[i] for i in ids]
    worksheets, rows = [], []
    for cid, item in items.items():
        record = saved[cid]
        original, reading = item["expected"],codes[cid]
        assert record["expected"] == original
        reference = corpus.REFERENCES.get(item["reference"],{})
        tag = row_id(cid)
        worksheets.append(dict(key=tag, data=item["product"], category=item["category"],terms=item["terms"],
            jurisdiction=reference.get("region","synthetic"), url=reference.get("url",""),
            reviewer_state="", evidence_basis="", missing_detail="", review_needed=""))
        finding = record["actual"] in "PMXVFR"
        proposal = reading != original
        reason = NOTES.get(cid,BASIS[reading])
        if item["kind"] == "choice":
            reason = "Evaluate only the selected use branch. " + reason
        if item["kind"] == "formulation":
            reason = "Selected page evidence only. " + reason
        if item["kind"] == "version":
            reason = "Judge only the stated SKU and version. " + reason
        if item["kind"] == "dish":
            reason = "Judge all five supplied components for one rule. " + reason
        review_flags = []
        if proposal:
            review_flags.append("alternate U")
        if original == "U":
            review_flags.append("insufficient")
        if cid in experiment.SCOPE_REVIEW:
            review_flags.append("scope")
        if original != record["actual"]:
            review_flags.append("state")
        if finding and record["explained"]=="0":
            review_flags.append("path")
        if cid in NOTES:
            review_flags.append("inspect")
        rows.append(dict(key=tag,id=cid,kind=item["kind"],split=item["split"],family=item["family"],
            in_option_b=int(cid in ids),category=item["category"],terms=" or ".join(item["terms"]),
            wording=item["original"],source=item["reference"],frozen=original,observed=record["actual"],
            proposed=reading,change=int(proposal),basis=reason,priority=" / ".join(review_flags) or "routine",
            human="pending",evidence_channel=record["source"],chain=record["chain"],
            channel_check=record["attributed"] if finding else "",structure_check=record["explained"] if finding else ""))
    # Do not expose answer labels, split or selection membership to reviewers.
    worksheets.sort(key=lambda row:row["key"])
    blind = "".join(json.dumps(r,ensure_ascii=False,sort_keys=True)+"\n" for r in worksheets)
    stats = dict(frozen=corpus.digest(), records=len(rows), unknown=sum(r["frozen"]=="U" for r in rows),
        proposals=sum(r["change"] for r in rows),priority=sum(r["priority"]!="routine" for r in rows),
        type_counts=Counter(r["kind"] for r in rows), option_b={}, overlap={})
    for field in ("family","kind","rule_type","category","split","expected","evidence"):
        stats["option_b"][field]=Counter(r[field] for r in chosen)
    for label, cases in (("all",corpus.CASES),("option_b",chosen)):
        info={}
        for field in ("family","original","terms","product"):
            a,b=[{json.dumps(r[field],sort_keys=True) for r in cases if r["split"]==group}
                 for group in ("dev","held")]
            info[field]=dict(distinct=len(a|b),shared=len(a&b))
        stats["overlap"][label]=info
    stats["dish_first_term"] = sum(items[d["members"][0]]["terms"] == [d["term"]] for d in corpus.DISHES)
    stats["dish_first_state"] = sum(items[d["members"][0]]["expected"] == d["expected"] for d in corpus.DISHES)
    stats["option_b"]["recipes"] = len({r["recipe"] for r in chosen if r["recipe"]})
    stats["option_b"]["products"] = len({r["reference"] for r in chosen if r["kind"]=="formulation"})
    stats["option_b"]["scope_disputes"] = sorted(experiment.SCOPE_REVIEW.intersection(ids))
    stats["option_b"]["sensitivity"] = Counter(r["expected"] for r in chosen if r["id"] not in experiment.SCOPE_REVIEW)
    return {"adjudication.csv":as_csv(rows),"proposals.csv":as_csv([r for r in rows if r["change"]]),
            "blind-review.jsonl":blind,"audit.json":json.dumps(stats,indent=2,sort_keys=True)+"\n"}


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,help="Write to a new directory. Default checks committed files.")
    args=parser.parse_args()
    output=review()
    if args.out:
        args.out.mkdir(exist_ok=False)
    for name,data in output.items():
        if args.out:
            with (args.out/name).open("x",encoding="utf-8",newline="") as f:
                f.write(data)
        elif (HERE/"readiness"/name).read_text(encoding="utf-8")!=data:
            raise ValueError("Review output drift: "+name)
    print(output["audit.json"])
