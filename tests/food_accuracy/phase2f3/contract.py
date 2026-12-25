"""Shared, credential-free definitions. All wire objects use strict canonical JSON."""
from pathlib import Path
from decimal import Decimal
import hashlib
import json
import os
import stat
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
OUT = HERE / "readiness"
PRIOR = "0f489ef4c78928d83d23f53a4240a88fab1e405484154e7ac9575a0b5a5be4f7"
ANCESTOR = "f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c"
CAP = Decimal("11")
LIMIT = 24
BOUND = 262144
AGE = 900
PINNED = ("gpt-5.5-2026-04-23", "gpt-5.4-mini-2026-03-17")
HOST, ROUTE = "api.openai.com", "/v1/chat/completions"
FLAGS = ["-IB", "-X", "utf8"]
SOURCES = (
    "contract.py",
    "build.py",
    "book.py",
    "engine.py",
    "runner.py",
    "scenarios.py",
    "verify.py",
)
TERMINAL = ("transport", "identity", "usage", "stop")


class Halt(Exception):
    """No untrusted exception data in output."""


def insist(ok):
    if not ok:
        raise Halt()


def serial(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def unique(pairs):
    result = dict(pairs)
    insist(len(result) == len(pairs))
    return result


def invalid(_):
    raise Halt()


def parse(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(x):
    return sha(serial(x).encode("ascii"))


def direct(path, directory=False):
    st = path.lstat()
    insist((stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode))
    insist(not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    insist(directory or st.st_nlink == 1)
    return path


def absent(p):
    try:
        p.lstat()
    except FileNotFoundError:
        return True
    return False


def one_write(path, obj):
    with path.open("xb") as f:
        data = serial(obj).encode("ascii")
        insist(f.write(data) == len(data))
        f.flush()
        os.fsync(f.fileno())


def get(p):
    raw = direct(p).read_bytes()
    x = parse(raw)
    insist(raw == serial(x).encode("ascii"))
    return x


def roots(home, fp, mock):
    insist(type(mock) is bool and len(fp) == 64 and all(c in "0123456789abcdef" for c in fp))
    direct(home, True)
    prefix = "test-2f3-" if mock else "pantry-evaluation-2f3-"
    return home / (prefix + fp), home / (prefix + "custody-" + fp)


def check_stop(root, custody):
    for p in (root, custody):
        direct(p, True)
        insist(absent(p / "STOP") and absent(p / "HALTED"))


def bound_files(paths):
    result = {}
    for path in paths:
        direct(path)
        name = path.relative_to(BASE.parents[1]).as_posix()
        result[name] = sha(path.read_text(encoding="utf-8").encode())
    return result


def authenticate(candidate, expected):
    insist(type(candidate) is dict and set(candidate) == {"specification", "fingerprint"})
    spec = candidate["specification"]
    insist(
        expected == candidate["fingerprint"] == digest(spec) and expected not in (PRIOR, ANCESTOR)
    )
    insist(spec["authority"] is False and spec["predecessor"] == PRIOR)
    # Never interpret a candidate's file list as arbitrary read instructions.
    prior = parse(direct(BASE / "phase2f2/readiness/manifest.json").read_bytes())
    insist(digest(prior["specification"]) == PRIOR)
    paths = [HERE / x for x in SOURCES] + [
        BASE / x for x in prior["specification"]["implementations"]
    ]
    paths += [
        BASE / "phase2f2" / "readiness" / x
        for x in ("manifest.json", "verification.json", "codes.csv", "schedule.csv")
    ]
    paths += [
        BASE.parents[1] / "PushShoppingList" / "services" / x
        for x in (
            "ingredient_assessment_jobs.py",
            "ingredient_assessments.py",
            "rule_analysis_jobs.py",
        )
    ]
    insist(all(path.resolve().is_relative_to(BASE.parents[1]) for path in paths))
    insist(
        sys.flags.dont_write_bytecode
        and sys.flags.utf8_mode
        and sys.platform == spec["runtime"]["platform"]
    )
    insist(bound_files(paths) == spec["files"])
    insist(sys.version == spec["runtime"]["python"] and sys.flags.isolated and __debug__)
    return spec


def frozen():
    return parse(direct(OUT / "manifest.json").read_bytes())


def wire_read(stream):
    raw = stream.readline(2 * BOUND + 1)
    insist(len(raw) <= 2 * BOUND and raw.endswith(b"\n"))
    return parse(raw)


def wire_write(stream, x):
    line = serial(x).encode("ascii") + b"\n"
    insist(len(line) <= 2 * BOUND and stream.write(line) == len(line))
    stream.flush()


def mark_dispatch(root, custody, n, packet, fp):
    """A second process consumes this ticket exactly once, before a POST can start."""
    check_stop(root, custody)
    insist(type(n) is int and 1 <= n <= LIMIT)
    name = f"{2*n-2:03d}"
    hold = get(root / name)
    insist(hold["slot"] == n and hold["packet"] == digest(packet) and hold["manifest"] == fp)
    insist(get(custody / name) == digest(hold))
    insist(absent(root / f"{2*n-1:03d}"))
    one_write(custody / f"send-{n:02d}", digest(hold))
    check_stop(root, custody)
