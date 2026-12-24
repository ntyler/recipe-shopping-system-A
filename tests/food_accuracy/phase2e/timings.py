"""Local time per probe and complete run. Supply an optional source root."""
from pathlib import Path
import json
import statistics
import sys
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import score_v2 as scorer


def measure():
    scorer.frozen()
    from PushShoppingList.services.product_food_checks import evaluate_product as engine
    def pulse():
        return [scorer.observe(c,engine) for c in scorer.items()]
    pulse()
    totals=[]
    for j in range(5):
        start=time.perf_counter()
        rs=pulse()
        totals.append(round((time.perf_counter()-start)*1000,2))
    groups={
        'E01':[('Vegetable oil (soybean and/or canola)','soy')],
        'E02':[('May also contain roasted peanuts','peanut'),('Made on the same equipment as soybeans','soy')],
        'E03':[('Added HFCS','corn'),('Flavouring with monosodium glutamate','msg')],
        'E04':[('Cacao butter','milk')],
        'E05':[('Gelatin powder','fish'),('Vegetable lecithin','soy')],
        'E06':[('Vegetable oil (soybean, canola and/or sunflower), whey','soy'),('No soy and/or wheat','wheat')],
    }
    timing={}
    for key,pairs in groups.items():
        sample=[]
        for i in range(3):
            start=time.perf_counter()
            for _ in range(50):
                for statement,term in pairs:
                    engine({'ingredients':statement},{'avoid':[{'terms':[term],'label':term}]})
            sample.append(round((time.perf_counter()-start)*1000000/(50*len(pairs)),1))
        timing[key]=statistics.median(sample)
    print(json.dumps(dict(median_us=timing,full_ms=totals,mid=statistics.median(totals),correct=scorer.breakdown(rs)['check']['exact'])))


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv)>1 else HERE.parents[2]
    with scorer.sandbox(root), patch("socket.socket.connect", side_effect=RuntimeError("offline")):
        measure()
