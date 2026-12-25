"""Phase 2E.1 regression checks. Uses fake transport and synthetic inputs only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from test_food_validation import trial


def test_secondary_runner_cannot_send_while_owner_is_active(trial):
    t = trial
    t.enable()
    entered, release = threading.Event(), threading.Event()
    def first(**packet):
        entered.set()
        assert release.wait(10)
        return t.reply(**packet)
    t.api.create = first
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(t.invoke)
        try:
            assert entered.wait(5)
            other = SimpleNamespace(**vars(t.args))
            other.resume = True
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=t.reply)))
            with pytest.raises((ValueError, sqlite3.OperationalError)):
                t.exp.run(other, t.worker, lambda: client)
            assert not t.log
        finally:
            release.set()
        assert task.result()["reserved"] == 3
    assert len(t.log) == 3


def test_stop_while_constructing_client(trial):
    t = trial
    t.enable()
    def construct():
        (t.args.out/"STOP").touch()
        return SimpleNamespace(chat=SimpleNamespace(completions=t.api))
    result = t.exp.run(t.args,t.worker,construct)
    assert not t.log and result["reserved"] == 0


def test_interrupted_counts_against_coverage_and_cost(trial):
    t = trial
    t.enable()
    def interrupt(**packet):
        raise KeyboardInterrupt()
    t.api.create = interrupt
    with pytest.raises(KeyboardInterrupt):
        t.invoke()
    first = t.exp.report(t.args.out)
    assert first["scores"]["mini/A"]["counts"] == {"interrupted":1}
    assert first["scores"]["mini/A"]["unknown_cost"] == 1
    t.args.resume = True
    t.api.create = t.reply
    result = t.invoke()
    assert result["interrupted"] == [0] and len(t.log) == 2
    assert result["scores"]["mini/A"]["n"] == 3
    assert result["scores"]["mini/A"]["cost_per_correct_flag"] is None


@pytest.mark.parametrize("change",["debit","identity","tokens","tail"])
def test_ledger_inconsistency_stops_resume(trial,change):
    t = trial
    t.enable()
    def stop(**packet):
        (t.args.out/"STOP").touch()
        return t.reply(**packet)
    t.api.create = stop
    t.invoke()
    db = sqlite3.connect(t.args.out/"ledger.db")
    with db:
        row = json.loads(db.execute("SELECT data FROM calls").fetchone()[0])
        if change == "tail":
            db.execute("DELETE FROM calls WHERE slot=0")
        else:
            if change == "debit":
                row["debit"] = "0.000001"
            elif change == "identity":
                row["cid"] = "different"
            else:
                row["input"] = 1
            db.execute("UPDATE calls SET data=? WHERE slot=0",(json.dumps(row),))
    db.close()
    (t.args.out/"STOP").unlink()
    t.args.resume = True
    with pytest.raises(ValueError):
        t.invoke()
    assert len(t.log) == 1


@pytest.mark.parametrize("change",["total","model","tier","cap","cached","window"])
def test_untrusted_meter_preserves_entire_reservation(trial,change):
    t = trial
    t.enable()
    def broken(**packet):
        reply = t.reply(**packet)
        u = reply.usage
        if change == "total":
            u.total_tokens = 240.0
        elif change == "model":
            reply.model = "different"
        elif change == "tier":
            reply.service_tier = "priority"
        elif change == "cap":
            u.completion_tokens, u.total_tokens = 513, 713
        elif change == "window":
            u.prompt_tokens, u.total_tokens = 400000,400040
        else:
            u.prompt_tokens_details = SimpleNamespace(cached_tokens=False)
        return reply
    t.api.create = broken
    result = t.invoke()
    assert result["reserved"] == 1 and result["remaining"] == 2
    assert t.exp.D(result["accounted_usd"]) == t.exp.reserve("mini")
    assert result["scores"]["mini/A"]["failures"] == {"usage":1}


def test_valid_cache_report_never_releases_discount(trial):
    t = trial
    t.enable()
    def cached(**packet):
        reply = t.reply(**packet)
        reply.usage.prompt_tokens_details = SimpleNamespace(cached_tokens=100)
        return reply
    t.api.create = cached
    result=t.invoke()
    assert t.exp.D(result["accounted_usd"]) == 3*t.exp.charge("mini",200,40)
    assert t.exp.D(result["usage_usd"]) == 3*t.exp.charge("mini",200,40,100)


def test_uncertain_probe_reassurance(trial):
    t = trial
    cid = next(k for k,c in t.exp.BY_ID.items() if c["expected"]=="U")
    score=t.exp.summarize([dict(cid=cid, pair=dict(finding="no_indication"),
                                result="unsupported_probe",ms=5)])
    assert score["probe_reassurance"] == [1,1]
    assert score["specificity"] is None


def test_order_is_counterbalanced(trial):
    t = trial
    args = t.exp.parser().parse_args(["--plan","representative","--limit","720","--budget","16"])
    cfg, orders = t.exp.config(args,t.worker)
    assert len(set(orders)) == len(orders) == 720
    for index in range(6):
        from collections import Counter
        assert set(Counter((m,p) for _,m,p,_ in orders[index::6]).values()) == {20}
    assert len(cfg["ids"]) == 120


def test_blind_study_packet(trial):
    t = trial
    for cid in t.exp.select(120):
        a,b = [t.exp.body(t.worker,cid,p,"mini") for p in "AB"]
        assert a["messages"][1] == b["messages"][1]
        assert a["response_format"] == b["response_format"]
        data = json.loads(a["messages"][1]["content"])
        assert set(data) == {"ingredients","rules","culinary_context","composition"}
        for label in ("expected","adjudication","rationale","reference","split","family","recipe"):
            assert f'"{label}":' not in a["messages"][1]["content"]
        raw=t.exp.BY_ID[cid]
        assert data["ingredients"][0]["evidence"] == raw["product"]
        assert data["rules"][0]["terms"] == raw["terms"]
        assert cid not in str(a)


def test_equal_budget_and_no_second_reservation(trial):
    t = trial
    t.args.budget=t.exp.reserve("mini")
    t.enable()
    result=t.invoke()
    assert result["reserved"] == 1 and result["remaining"] == 2
    t.args.resume=True
    assert t.invoke()==result and len(t.log)==1


@pytest.mark.parametrize("code", [307, 429, 503, 200])
def test_sdk_with_local_mock_only(trial,monkeypatch,code):
    """Exercise the installed SDK with a local mock transport. No network or real keys."""
    import httpx
    import openai  # Load SDK types before substituting the transport factory.
    from unittest.mock import patch
    t=trial
    real_client = httpx.Client
    seen=[]
    def handle(request):
        seen.append(request)
        if code != 200:
            return httpx.Response(code,json={"error":{"message":"simulated"}},
                                  headers={"location":"https://invalid.example","retry-after":"0"})
        model = json.loads(request.content)["model"]
        content = '{"checks":[{"ingredient":0,"rule":0,"finding":"no_indication","reason":"","verify":""}]}'
        return httpx.Response(200,json=dict(id="local",created=1,model=model,object="chat.completion",
            service_tier="default",usage=dict(prompt_tokens=240,completion_tokens=45,total_tokens=285),
            choices=[dict(index=0,finish_reason="stop",message=dict(role="assistant",content=content))]))
    monkeypatch.setenv("PANTRY_EVALUATION_KEY","dummy-eval")
    monkeypatch.setenv("OPENAI_API_KEY","dummy-app")
    monkeypatch.setenv("OPENAI_PROJECT_ID","dummy-project")
    monkeypatch.setenv("OPENAI_ORG_ID","dummy-org")
    monkeypatch.setenv("OPENAI_BASE_URL","https://invalid.example")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS","X-Production: prohibited")
    class FakeHTTPClient(real_client):
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
            super().__init__(**kwargs,transport=httpx.MockTransport(handle))
    with patch.object(httpx,"Client",FakeHTTPClient):
        client=t.exp.provider()
    try:
        assert client.max_retries==0
        request = t.exp.config(t.args,t.worker)[1][0]
        packet = t.exp.body(t.worker,request[0],request[2],request[1])
        result=t.exp.attempt(t.worker,client,request,packet)
    finally:
        client.close()
    assert len(seen)==1
    wire=seen[0]
    assert str(wire.url)=="https://api.openai.com/v1/chat/completions"
    assert wire.headers["authorization"]=="Bearer dummy-eval"
    assert not any(h in wire.headers for h in ("openai-organization","openai-project","x-production"))
    assert json.loads(wire.content)==packet
    if code==200:
        assert "pair" in result and result["input"]==240
    else:
        assert result["stage"]=="request" and result["status"]==code


def test_complete_representative_rehearsal(trial):
    t=trial
    real=t.exp.PLANS["representative"]
    t.args.plan="representative"
    t.args.count,t.args.models,t.args.limit,t.args.budget=None,None,real[4],t.exp.D(real[5])
    t.enable()
    result=t.invoke()
    assert result["remaining"]==0 and result["reserved"]==len(t.log)==720
    assert len(result["scores"])==6 and len(result["strata"])>100
    assert t.exp.D(result["accounted_usd"])<16
    for label,scores in result["scores"].items():
        assert scores["n"]==120 and scores["probe_reassurance"] == [5,5]
        assert result["strata"][label+"/sensitivity/remove_scope_disputes"]["n"] == 112
    t.args.resume=True
    assert t.invoke()==result and len(t.log)==720


def test_real_transport_gate_cannot_be_relocated(trial,tmp_path,monkeypatch):
    t=trial
    monkeypatch.setattr(t.exp,"read",lambda p: {"fingerprint":"test"})
    monkeypatch.setattr(Path,"home",lambda:tmp_path)
    with pytest.raises(ValueError,match="matching"):
        t.exp.enforce_release(tmp_path,"other")
    with pytest.raises(ValueError,match="directory"):
        t.exp.enforce_release(tmp_path/"alternate","test")
    monkeypatch.setattr(t.exp.time,"strftime",lambda *args:"2027-04-01")
    with pytest.raises(ValueError,match="retirement"):
        t.exp.enforce_release(tmp_path/"pantry-evaluation-test","test")
