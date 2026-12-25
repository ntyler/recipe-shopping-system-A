"""Disposable offline rehearsal of first-send and resume rules. No network interface."""
from contextlib import contextmanager
from decimal import Decimal as D
from pathlib import Path
import os
import json
import plan
from local import exp
from observer import (
    Block,
    require,
    validate_event,
    event,
    inspect_response,
    FATAL_STAGES,
    unique,
    Duplicate,
)


def save(path, record, *, replace=False):
    target = path.with_suffix(".next") if replace else path
    wire = exp.serial(record).encode("ascii")
    with target.open("xb") as f:
        f.write(wire)
        f.flush()
        os.fsync(f.fileno())
    if replace:
        os.replace(target, path)


def read(path):
    require(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    raw = json.loads(data, object_pairs_hook=unique)
    require(data == exp.serial(raw).encode("ascii"))
    return raw


@contextmanager
def lock(path):
    # OS ownership is released on process exit. No stale-lock removal is needed.
    require(path.is_file() and not path.is_symlink())
    with path.open("r+b") as f:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def room(spent, model):
    return spent + exp.reserve(model) <= plan.BUDGET


def completion(model, d, meter):
    validate_event(d)
    uncertain = d["stage"] in ("transport", "identity", "usage")
    if meter is None:
        require(uncertain or d["stage"] == "stop")
        return exp.reserve(model)
    require(not uncertain and type(meter) is list and len(meter) == 3)
    i, o, k = meter
    require(all(type(n) is int for n in meter) and 0 <= k <= i)
    require(i + o <= exp.MODELS[model][-1])
    value = plan.pricing(model, i, o)
    require(value == D(exp.meter(model, i, o, k)["debit"]))
    return value


class Journal:
    def __init__(self, root, fingerprint):
        self.root = root
        self.key = fingerprint
        self.active = False
        self.ticket = None

    def history(self):
        require(self.active)
        require(read(self.root / "identity") == {"fingerprint": self.key, "simulation": True})
        head = read(self.root / "head")
        require(type(head) is dict and set(head) == {"size", "last"})
        size = head["size"]
        require(type(size) is int and 0 <= size <= 2 * plan.LIMIT)
        require(
            {p.name for p in self.root.iterdir()} - {"STOP"}
            == {"identity", "writer", "head"} | {f"{j:03d}" for j in range(size)}
        )
        spent = D(0)
        prior = self.key
        halted = False
        for j in range(size):
            require(not halted)
            slot = j // 2
            record = read(self.root / f"{j:03d}")
            model = plan.SCHEDULE[slot][1]
            before = {
                "slot": slot + 1,
                "previous": prior,
                "packet": plan.hashsum(plan.packet(slot)),
            }
            if j % 2 == 0:
                require(record == dict(before, hold=plan.amount(exp.reserve(model))))
                require(room(spent, model))
                spent += exp.reserve(model)
            else:
                require(set(record) == set(before) | {"event", "tokens", "debit"})
                require(all(record[k] == v for k, v in before.items()))
                d = record["event"]
                amount = completion(model, d, record["tokens"])
                require(record["debit"] == plan.amount(amount))
                spent += amount - exp.reserve(model)
                halted = d["stage"] in FATAL_STAGES
            require(type(record["slot"]) is int and D(0) <= spent <= plan.BUDGET)
            prior = plan.hashsum(record)
        require(head["last"] == prior)
        return size, prior, spent, halted

    def append(self, size, record):
        # A torn record, an orphan, or a stale head is a stop, never a refill.
        save(self.root / f"{size:03d}", record)
        save(self.root / "head", dict(size=size + 1, last=plan.hashsum(record)), replace=True)

    def reserve(self, slot):
        require(self.ticket is None)
        size, prior, spent, halted = self.history()
        require(not halted and size % 2 == 0 and not (self.root / "STOP").exists())
        require(type(slot) is int and slot == size // 2 + 1 and 1 <= slot <= plan.LIMIT)
        model = plan.SCHEDULE[slot - 1][1]
        require(room(spent, model))
        digest = plan.hashsum(plan.packet(slot - 1))
        record = dict(
            slot=slot, previous=prior, packet=digest, hold=plan.amount(exp.reserve(model))
        )
        self.append(size, record)
        self.ticket = (slot, plan.hashsum(record))

    def consume(self, slot, packet):
        # Single-use boundary. Reopening never restores an unspent ticket.
        ticket, self.ticket = self.ticket, None
        size, prior, _, halted = self.history()
        require(
            type(slot) is int
            and size % 2 == 1
            and slot == size // 2 + 1
            and ticket == (slot, prior)
        )
        require(not halted and not (self.root / "STOP").exists())
        require(plan.hashsum(packet) == plan.hashsum(plan.packet(slot - 1)))
        self.inflight = (slot, prior)

    def finish(self, slot, response):
        size, prior, _, _ = self.history()
        require(type(slot) is int and size % 2 == 1 and self.inflight == (slot, prior))
        self.inflight = None
        model = plan.SCHEDULE[slot - 1][1]
        try:
            d, tokens = inspect_response(response, model)
            tokens = None if tokens is None else list(tokens)
            debit = completion(model, d, tokens)
        except Exception:
            d, tokens, debit = event("PRIVACY"), None, exp.reserve(model)
        record = dict(
            slot=slot,
            previous=prior,
            packet=plan.hashsum(plan.packet(slot - 1)),
            event=d,
            tokens=tokens,
            debit=plan.amount(debit),
        )
        self.append(size, record)
        return d

    def simulate(self, slot, reply):
        self.reserve(slot)
        self.consume(slot, plan.packet(slot - 1))
        return self.finish(slot, reply)


@contextmanager
def session(base, proposal, *, resume=False):
    """One namespace per independent test fixture. No alternate ledger in that fixture."""
    fingerprint = plan.verify(proposal)
    root = Path(base) / ("simulation-" + fingerprint)
    try:
        require(type(resume) is bool and Path(base).is_dir() and not Path(base).is_symlink())
        if not resume:
            root.mkdir(mode=0o700, exist_ok=False)
            save(root / "writer", 0)
        require(root.is_dir() and not root.is_symlink())
        with lock(root / "writer"):
            if not resume:
                save(root / "identity", dict(fingerprint=fingerprint, simulation=True))
                save(root / "head", dict(size=0, last=fingerprint))
            journal = Journal(root, fingerprint)
            journal.inflight = None
            journal.active = True
            try:
                count, _, _, halted = journal.history()
                require(count % 2 == 0 and not halted and not (root / "STOP").exists())
                yield journal
            finally:
                journal.active = False
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        UnicodeError,
        OverflowError,
        RecursionError,
        Duplicate,
    ):
        raise Block("BLOCKED") from None
