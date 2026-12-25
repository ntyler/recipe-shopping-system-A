"""Supplementary dish questions. Keep the original inputs and answers intact."""
from collections import Counter
import argparse
import json
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import score_v2 as score
from run import classify,sandbox

# One different whole-dish question per dish in frozen order. Each key specifies
# a later witness position (one-based), the expected state and the target.
# These editorial challenges are unrelated to the Option B sample or scoring.
QUESTIONS = """
5 P canola oil
3 P molasses
4 P milk
4 P vinegar
4 M gluten
4 P soy
5 M soy
5 P gluten
3 P soy
5 M sesame
5 P cilantro
4 M egg
4 P garlic
2 M shellfish
2 P soy
3 P garlic
5 M gluten
4 M soy
4 P soy
2 P soy
4 P soy
3 P shellfish
4 P gluten
3 M gluten
3 P soy
3 P fish
4 M sesame
3 M shellfish
4 P sesame
5 M sesame
4 P pork
5 P wine
5 P tree nuts
4 P garlic
5 P tree nuts
3 P gluten
4 P gluten
2 X shellfish
4 M sesame
4 P soy
5 P mustard
3 P mustard
4 M peanut
5 M tree nuts
5 P peanut
4 P tree nuts
4 P gluten
4 P egg
2 P egg
3 M egg
3 P soy
4 M rum
3 P sesame
3 P gluten
4 P sesame
""".strip().splitlines()


def evaluate():
    from PushShoppingList.services.product_food_checks import evaluate_product
    rows=[]
    for dish, question in zip(score.DISHES,QUESTIONS,strict=True):
        index, expected, term = question.split(" ",2)
        pos = int(index)-1
        assert pos>0 and term!=dish["term"]
        parts=[score.INDEX[i]["product"]["ingredients"][0] for i in dish["members"]]
        rules={"avoid":[dict(label=term,terms=[term])]}
        def check(items):
            return classify(evaluate_product({"ingredients":items},rules)["checks"][0])
        rows.append(dict(id=dish["id"],title=dish["name"],target=term,expected=expected,
                         support=dish["members"][pos],position=pos+1,
                         first=check(parts[:1]),whole=check(parts),alone=check(parts[pos:pos+1]),
                         omitted=check(parts[:pos]+parts[pos+1:]),reversed=check(parts[::-1])))
    return dict(count=len(rows),expected=Counter(r["expected"] for r in rows),
        matches={k:sum(r[k]==r["expected"] for r in rows)
                 for k in ("whole","first","alone","omitted","reversed")},rows=rows)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path)
    args=p.parse_args()
    with sandbox(HERE.parents[2]),patch("socket.socket.connect",side_effect=RuntimeError("offline")):
        score.frozen()
        result=evaluate()
    raw=json.dumps(result,indent=2,ensure_ascii=False)+"\n"
    if args.out:
        with args.out.open("x",encoding="utf-8",newline="") as f:
            f.write(raw)
    elif raw!=(HERE/"readiness"/"later-components.json").read_text(encoding="utf-8"):
        raise ValueError("Supplement changed")
    print(result["matches"],result["expected"])
    for r in result["rows"]:
        if not r["whole"]==r["expected"]==r["reversed"] or r["omitted"]==r["expected"]:
            print(r)
