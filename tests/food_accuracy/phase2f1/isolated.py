"""Offline Phase 2F.1 only. No application initialization or provider construction."""
import ast
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FROZEN = HERE.parent / "phase2e"
ID = "f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c"
CORPUS = "87bc88c1e8ac0b3ece9b7794223faf07a8c91686d008120a662fab7be28918f2"
APP = ROOT / "PushShoppingList" / "services"

if not __debug__:
    raise RuntimeError("Verification requires assertions")


def offline(event, args):
    if event.startswith(
        ("socket.", "urllib.", "http.client.", "subprocess.", "os.system", "winreg.")
    ):
        raise RuntimeError("No network, registry or subprocess access in this audit")
    if event == "sqlite3.connect" and not str(args[0]).endswith("?mode=ro"):
        raise RuntimeError("Ledger is read-only")
    if event == "open" and isinstance(args[0], str):
        if Path(args[0]).name.startswith(".env"):
            raise RuntimeError("Environment files out of scope")


sys.addaudithook(offline)
sys.path.insert(0, str(FROZEN))
import experiment as exp


def load_parts(filename, symbols, **dependencies):
    """Compile just the listed top-level declarations from the frozen source."""
    path = APP / filename
    module = ast.parse(path.read_text(encoding="utf-8"))
    keep = []
    found = []
    for node in module.body:
        if isinstance(node, ast.FunctionDef):
            key = node.name
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            key = node.targets[0].id
        else:
            continue
        if key in symbols:
            keep.append(node)
            found.append(key)
    assert sorted(found) == sorted(symbols)
    scope = dict(re=re, json=json, **dependencies)
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(path), "exec"), scope)
    return SimpleNamespace(**{name: scope[name] for name in symbols})


# Check the source bytes before running the allowlisted declarations.
plan = exp.read(FROZEN / "readiness/option-b.json")
assert plan["fingerprint"] == ID and plan["corpus"] == CORPUS
frozen_files = [
    FROZEN / "experiment.py",
    FROZEN / "corpus.py",
    APP / "rule_analysis_jobs.py",
    APP / "ingredient_assessments.py",
    APP / "ingredient_assessment_jobs.py",
]


def extract_assignment(name):
    nodes = ast.parse(frozen_files[2].read_text(encoding="utf-8")).body
    return next(
        n.value
        for n in nodes
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == name
    )


# Only a literal prompt and the five fixed schema fields are needed for this hash.
original_prompt = ast.literal_eval(extract_assignment("PROMPT"))
props = {
    "ingredient": {"type": "integer"},
    "rule": {"type": "integer"},
    "finding": {
        "type": "string",
        "enum": ["no_indication", "potential_conflict", "cross_contact", "verify", "unknown"],
    },
    "reason": {"type": "string"},
    "verify": {"type": "string"},
}
pair = dict(type="object", properties=props, additionalProperties=False, required=list(props))
assert (
    exp.fingerprint([*(p.read_text(encoding="utf-8") for p in frozen_files), original_prompt, pair])
    == plan["source_hash"]
)
knowledge = load_parts("ingredient_assessments.py", ("UNSAFE", "UNSUPPORTED", "clean"))
jobs = load_parts("ingredient_assessment_jobs.py", ("_object",))
worker = load_parts(
    "rule_analysis_jobs.py",
    ("FINDINGS", "PAIR", "PROMPT", "CLAIM", "GENERIC", "validate", "request_fields"),
    knowledge=knowledge,
    jobs=jobs,
)
assert worker.PAIR == pair and worker.PROMPT == exp.PROMPTS["A"]
args = exp.parser().parse_args(
    ["--dry-run", "--plan", "representative", "--limit", "720", "--budget", "16"]
)
cfg, schedule = exp.config(args, worker)
assert exp.fingerprint(cfg) == ID
assert json.loads(exp.serial(cfg)) == {k: plan[k] for k in cfg}
assert len(schedule) == len(set(schedule)) == 720
assert cfg["calls"] == cfg["limit"] == 720 and cfg["ceiling"] == "16"
assert exp.digest() == CORPUS and cfg["prompts"] == "AB" and cfg["trials"] == 1
assert len(cfg["ids"]) == len(set(cfg["ids"])) == 120
SCHEMA = exp.body(worker, cfg["ids"][0], "A", "current")["response_format"]["json_schema"]["schema"]
assert SCHEMA == jobs._object({"checks": {"type": "array", "items": pair}})

if __name__ == "__main__":
    print("Matched registered manifest, implementation, corpus and 720 ordered packets.")
