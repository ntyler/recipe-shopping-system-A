"""Recheck dish order, the two frozen score files and the Option B dry manifest.

The only app imports occur inside the existing CLI sandbox. No provider factory
or billing client is used. With no arguments the outputs must match on disk.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import score_v2 as score
import experiment as exp
from run import sandbox, classify


def meal_order(engine):
    data = []
    for item in score.items():
        if item["kind"] != "dish":
            continue
        ingredients = item["product"]["ingredients"]
        def state(parts):
            result=engine({"ingredients":parts},{"avoid":[score.rule(item)]})
            return classify(result["checks"][0])
        rotations = [state(ingredients[i:]+ingredients[:i]) for i in range(len(ingredients))]
        data.append(dict(id=item["id"],expected=item["expected"],rotations=rotations,
                         first_only=state(ingredients[:1]),without_first=state(ingredients[1:])))
    return dict(dishes=len(data),evaluations=sum(len(x["rotations"]) for x in data),
                sensitive=[x["id"] for x in data if len(set(x["rotations"]))!=1],
                first_matches_key=sum(x["expected"]==x["first_only"] for x in data),
                full_matches_key=sum(x["expected"]==x["rotations"][0] for x in data),
                rest=Counter(x["without_first"] for x in data), rows=data)


def dry_run(worker):
    p=exp.parser().parse_args(["--plan","representative","--dry-run","--limit","720","--budget","16"])
    cfg, requests=exp.config(p,worker)
    original=json.loads((HERE/"plans.json").read_text())["representative"]
    assert cfg["ids"]==original["ids"] and len(requests)==len(set(requests))==720
    totals={}
    for model in cfg["models"]:
        fields=[exp.body(worker,cid,prompt,model) for cid,m,prompt,_ in requests if m==model]
        inputs=sum((len(exp.serial(body).encode())+3)//4 for body in fields)
        totals[model]=dict(calls=len(fields),input_estimate=inputs,output_estimate=110*len(fields),
                          expected_usd=str(exp.charge(model,inputs,110*len(fields))),
                          cap_output_usd_at_estimated_input=str(exp.charge(model,inputs,exp.CAP*len(fields))))
    assert sum(exp.D(x["expected_usd"]) for x in totals.values())==exp.D(cfg["estimate_usd"])
    return dict(**cfg,fingerprint=exp.fingerprint(cfg),mode="dry",breakdown=totals)


def artifacts():
    with sandbox(HERE.parents[2]), patch("socket.socket.connect",side_effect=RuntimeError("offline")):
        from PushShoppingList.services import rule_analysis_jobs as worker, product_food_checks as food
        baseline = score.evaluate()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)/"sample"
            score.persist(output,baseline)
            for name in ("cases.csv","metrics.jsonl"):
                if (HERE/"corrected"/name).read_text(encoding="utf-8")!=(output/name).read_text(encoding="utf-8"):
                    raise ValueError("Frozen results drifted")
        return {"dish-order.json":meal_order(food.evaluate_product),"option-b.json":dry_run(worker)}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    for name,content in artifacts().items():
        value=json.dumps(content,sort_keys=True,indent=2)+"\n"
        if args.out:
            with (args.out/name).open("x",encoding="utf-8",newline="") as f:
                f.write(value)
        elif value!=(HERE/"readiness"/name).read_text(encoding="utf-8"):
            raise ValueError("Readiness artifact drift: "+name)
        print(json.dumps({k:v for k,v in content.items() if k not in ("rows","ids")}))
