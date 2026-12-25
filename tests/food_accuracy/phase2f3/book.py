"""Single-writer permanent receipts. No mutable head or truncation recovery."""
from contextlib import contextmanager
from decimal import Decimal as D
import contract as c
from build import old, ob, plan, exp


def halt(root, custody):
    # Leave independent stop evidence even if one directory becomes unavailable.
    for side in (custody, root):
        try:
            c.direct(side, True)
            c.one_write(side / "HALTED", True)
        except OSError:
            pass


class Book:
    def __init__(self, paths, manifest, identity):
        self.root, self.custody = paths
        self.identity = identity
        self.fp = manifest["fingerprint"]
        self.rows = manifest["specification"]["schedule"]
        self.active = False

    def append(self, index, record):
        c.insist(self.active)
        name = f"{index:03d}"
        c.one_write(self.root / name, record)
        c.one_write(self.custody / name, c.digest(record))

    def prefix(self, slot, previous):
        return dict(
            slot=slot,
            previous=previous,
            manifest=self.fp,
            packet=self.rows[slot - 1]["payload_sha256"],
        )

    def audit(self):
        """Validate both append-only logs in full. A partial write cannot refill the ledger."""
        c.insist(self.active)
        for side in (self.root, self.custody):
            c.direct(side, True)
            c.insist(c.serial(c.get(side / "identity")) == c.serial(self.identity))
        names = {p.name for p in self.root.iterdir()} - {"STOP", "HALTED", "identity", "PAUSE"}
        count = len(names)
        c.insist(0 <= count <= 2 * c.LIMIT and names == {f"{i:03d}" for i in range(count)})
        required = (
            names | {"identity", "writer"} | {f"send-{i:02d}" for i in range(1, count // 2 + 1)}
        )
        other = {p.name for p in self.custody.iterdir()} - {"STOP", "HALTED"}
        c.insist(
            other == required or (count % 2 == 1 and other == required | {f"send-{count//2+1:02d}"})
        )
        last = c.digest(self.identity)
        spent = peak = D(0)
        stopped = False
        results = []
        for idx in range(count):
            c.insist(not stopped)
            slot = idx // 2 + 1
            model = plan.SCHEDULE[slot - 1][1]
            name = f"{idx:03d}"
            item = c.get(self.root / name)
            expected = self.prefix(slot, last)
            hold = exp.reserve(model)
            if idx % 2 == 0:
                c.insist(old.room(spent, model))
                spent += hold
                peak = max(spent, peak)
                expected["hold"] = plan.amount(hold)
            else:
                c.insist(c.get(self.custody / f"send-{slot:02d}") == last)
                c.insist(
                    type(item) is dict and set(item) == set(expected) | {"event", "tokens", "debit"}
                )
                diagnostic, meter = item["event"], item["tokens"]
                debit = old.completion(model, diagnostic, meter)
                c.insist(0 <= debit <= hold)
                expected.update(event=diagnostic, tokens=meter, debit=plan.amount(debit))
                spent += debit - hold
                stopped = diagnostic["stage"] in ob.FATAL_STAGES
                results.append(item)
            c.insist(c.serial(expected) == c.serial(item) and D(0) <= spent <= c.CAP)
            last = c.digest(item)
            c.insist(c.get(self.custody / name) == last)
        return count, last, spent, peak, stopped, results

    def reserve(self, n):
        c.check_stop(self.root, self.custody)
        count, last, spent, _, fatal, _ = self.audit()
        c.insist(type(n) is int and 1 <= n <= c.LIMIT and count == 2 * n - 2 and not fatal)
        model = plan.SCHEDULE[n - 1][1]
        c.insist(old.room(spent, model))
        record = dict(self.prefix(n, last), hold=plan.amount(exp.reserve(model)))
        self.append(count, record)
        c.insist(self.audit()[:2] == (count + 1, c.digest(record)))
        c.check_stop(self.root, self.custody)
        return c.digest(record)

    def finish(self, n, ticket, diagnostic, meter):
        # Allow final accounting even when STOP arrives after dispatch.
        count, last, _, _, fatal, _ = self.audit()
        c.insist(
            not fatal
            and count == 2 * n - 1
            and last == ticket == c.get(self.custody / f"send-{n:02d}")
        )
        model = plan.SCHEDULE[n - 1][1]
        try:
            meter = None if meter is None else list(meter)
            debit = old.completion(model, diagnostic, meter)
        except Exception:
            diagnostic, meter, debit = ob.event("PRIVACY"), None, exp.reserve(model)
        self.append(
            count,
            dict(self.prefix(n, last), event=diagnostic, tokens=meter, debit=plan.amount(debit)),
        )
        return self.audit()[4]

    def report(self):
        count, _, spent, peak, fatal, results = self.audit()
        marks = []
        usage = D(0)
        unknown = count % 2
        token_sum = [0, 0, 0]
        for r in results:
            cid, model, _, _ = plan.SCHEDULE[r["slot"] - 1]
            ref = exp.BY_ID[cid]["expected"]
            event = r["event"]
            decision = event["decision"]
            tokens = r["tokens"]
            if tokens is None:
                unknown += 1
            else:
                usage += exp.charge(model, *tokens)
                token_sum = [a + b for a, b in zip(token_sum, tokens)]
            marks.append(
                dict(
                    slot=r["slot"],
                    event=event,
                    grade=ob.grade(decision, ref),
                    safety_flag=ob.safety_flag(decision, ref),
                    review="pending",
                )
            )
        return dict(
            reservations=(count + 1) // 2,
            completed=len(results),
            unknown=unknown,
            untouched=c.LIMIT - (count + 1) // 2,
            guard_usd=plan.amount(spent),
            peak_usd=plan.amount(peak),
            metered_usd=plan.amount(usage),
            tokens=token_sum,
            terminal=fatal,
            results=marks,
        )


@contextmanager
def session(home, manifest, scope, mock, resume):
    fp = manifest["fingerprint"]
    root, custody = c.roots(home, fp, mock)
    ident = dict(version=2, fingerprint=fp, mock=mock, scope=scope)
    c.insist(type(resume) is bool and type(scope) is str and len(scope) == 64)
    if not resume:
        c.insist(c.absent(root) and c.absent(custody))
        custody.mkdir(mode=0o700, exist_ok=False)
        c.one_write(custody / "writer", 0)
    c.direct(custody, True)
    writer = c.direct(custody / "writer")
    c.insist(c.get(writer) == 0)
    with old.lock(writer):
        if not resume:
            root.mkdir(mode=0o700, exist_ok=False)
            c.one_write(custody / "identity", ident)
            c.one_write(root / "identity", ident)
        book = Book((root, custody), manifest, ident)
        book.active = True
        try:
            count, _, _, _, fatal, _ = book.audit()
            c.insist(count % 2 == 0 and not fatal and count < 2 * c.LIMIT)
            c.check_stop(root, custody)
            yield book
        except BaseException:
            halt(root, custody)
            raise
        finally:
            book.active = False


def read_status(home, manifest, mock):
    """Read-only reconciliation under the same lock, including open and terminal slots."""
    fp = manifest["fingerprint"]
    root, custody = c.roots(home, fp, mock)
    c.direct(root, True)
    c.direct(custody, True)
    with old.lock(c.direct(custody / "writer")):
        scope = c.get(custody / "identity")["scope"]
        c.insist(
            type(scope) is str and len(scope) == 64 and all(x in "0123456789abcdef" for x in scope)
        )
        book = Book(
            (root, custody), manifest, dict(version=2, fingerprint=fp, mock=mock, scope=scope)
        )
        book.active = True
        try:
            report = book.report()
            stopped = any(
                not c.absent(directory / name)
                for directory in (root, custody)
                for name in ("HALTED", "STOP")
            )
            return dict(
                report,
                fingerprint=fp,
                stop_marker=stopped,
                open_slot=report["completed"] != report["reservations"],
            )
        finally:
            book.active = False
