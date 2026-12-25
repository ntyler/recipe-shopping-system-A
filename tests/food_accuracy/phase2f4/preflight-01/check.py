"""Read-only receipt check. No runner imports, provider queries or live state access."""
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PRIOR = HERE.parents[1] / "phase2f3" / "readiness"
EXPECTED = "7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    doc = load(HERE / "preflight.json")
    manifest = load(PRIOR / "manifest.json")
    results = load(PRIOR / "verification.json")
    spec = manifest["specification"]
    raw = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    assert hashlib.sha256(raw.encode()).hexdigest() == manifest["fingerprint"] == EXPECTED
    assert results["fingerprint"] == doc["manifest_fingerprint"] == EXPECTED
    checks = doc["verification"]
    assert len(spec["files"]) == checks["file_digests"] == 30
    for name, digest in spec["files"].items():
        path = (ROOT / name).resolve()
        assert path.is_relative_to(ROOT)
        assert hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest() == digest
    assert sum(results["controls"].values()) == checks["passed_control_checks"]
    assert len(results["controls"]) == checks["control_categories"]
    assert results["prior"] == checks["prior"] and results["protocol"] == checks["protocol"]
    assert results["independent"] == checks["projections_only"]
    assert spec["accounting"]["max_requests"] == doc["limits"]["provider_requests"] == 24
    assert Decimal(spec["accounting"]["maximum_usd"]) == Decimal(doc["limits"]["total_usd"]) == 11
    models = doc["public_evidence"]["standard"]
    for snapshot, inp, cached, out, context in spec["models"].values():
        assert list(map(Decimal, models[snapshot]["rates"])) == list(map(Decimal, [inp, cached, out]))
        assert models[snapshot]["context"] == context
    with (HERE / "slots.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(spec["schedule"]) == doc["unattempted"] == 24
    assert len({r["payload_sha256"] for r in rows}) == checks["packet_digests"]
    assert len({r["evidence_sha256"] for r in spec["schedule"]}) == checks["evidence_digests"]
    for row, scheduled in zip(rows, spec["schedule"], strict=True):
        assert row.pop("status") == "not_attempted"
        assert all(str(scheduled[key]) == value for key, value in row.items())
    assert Counter(r["model"] for r in rows) == {model: 12 for model in models}
    assert not doc["live_entry_invoked"] and doc["status"] == "stopped_before_live_entry"
    assert doc["provider_requests"] == doc["reservations"] == doc["completed"] == 0
    assert Decimal(doc["new_spend_usd"]) == Decimal(doc["holds_usd"]) == 0
    assert doc["outstanding"] and not doc["public_evidence"]["project_verified"]
    print("Receipt consistent. Account status and external run history remain unverified.")


if __name__ == "__main__":
    check()
