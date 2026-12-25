"""Offline worker. The only transport boundary is an injected exchange function."""
from pathlib import Path
from types import SimpleNamespace as NS
import base64
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as c
from build import build, ob, plan, audit_parent
from book import session, halt


def decode(reply):
    """Decode a bounded response envelope in memory. No raw values reach the journal."""
    if set(reply) == {"error"}:
        code = reply["error"]
        c.insist(code in ("TIMEOUT", "CONNECTION", "HTTP_ERROR", "REQUEST_ERROR"))
        return ob.event(code), None
    c.insist(set(reply) == {"body"})
    raw = base64.b64decode(reply["body"], validate=True)
    c.insist(len(raw) <= c.BOUND)
    obj = c.parse(raw.decode("utf-8"))
    c.insist(type(obj) is dict)
    envelope = NS(model=obj.get("model"), service_tier=obj.get("service_tier"))
    u = obj.get("usage")
    if type(u) is dict:
        meter = NS(
            **{key: u.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
        )
        if "prompt_tokens_details" in u:
            detail = u["prompt_tokens_details"]
            c.insist(type(detail) is dict)
            if "cached_tokens" in detail:
                meter.prompt_tokens_details = NS(cached_tokens=detail["cached_tokens"])
        envelope.usage = meter
    choices = obj.get("choices")
    if type(choices) is list and len(choices) == 1:
        choice = choices[0]
        c.insist(type(choice) is dict)
        m = choice.get("message")
        message = (
            NS(content=m.get("content"), refusal=m.get("refusal")) if type(m) is dict else None
        )
        envelope.choices = [NS(message=message, finish_reason=choice.get("finish_reason"))]
    return envelope


def classify(reply, model):
    try:
        obj = decode(reply)
        if type(obj) is tuple:
            return obj
    except Exception:
        return ob.event("REQUEST_ERROR"), None
    try:
        event, tokens = ob.inspect_response(obj, model)
    except Exception:
        return ob.event("DIAGNOSTIC_LOSS"), None
    try:
        ob.validate_event(event)
        c.insist(event["code"] not in ("CHECKS_MISSING", "DUPLICATE_PAIR"))
    except Exception:
        return ob.event("PRIVACY"), None
    return event, tokens


def execute(home, manifest, scope, mock, resume, exchange, pause=lambda: False):
    """Caller supplies a verified manifest. No retries, even for a lost relay."""
    status = "complete"
    with session(home, manifest, scope, mock, resume) as book:
        start = book.audit()[0] // 2 + 1
        for n in range(start, c.LIMIT + 1):
            c.check_stop(book.root, book.custody)
            if pause():
                status = "paused"
                break
            packet = plan.packet(n - 1)
            row = book.rows[n - 1]
            c.insist(c.digest(packet) == row["payload_sha256"] and row["slot"] == n)
            ticket = book.reserve(n)
            # A failed exchange leaves a permanent unresolved reservation.
            reply = exchange(n, packet)
            event, meter = classify(reply, plan.SCHEDULE[n - 1][1])
            del reply
            if book.finish(n, ticket, event, meter):
                halt(book.root, book.custody)
                status = "halted"
                break
            if any(not c.absent(p / "STOP") for p in (book.root, book.custody)):
                halt(book.root, book.custody)
                status = "halted"
                break
        return dict(status=status, **book.report())


def worker():
    cfg = c.wire_read(sys.stdin.buffer)
    c.insist(set(cfg) == {"mock", "resume", "scope", "fp", "test_home"})
    manifest = build()
    fp = manifest["fingerprint"]
    c.insist(cfg["fp"] == fp)
    mock = cfg["mock"]
    c.insist(type(mock) is bool)
    if mock:
        home = Path(cfg["test_home"]).resolve(strict=True)
        c.insist(home.name.startswith("phase2f3-mock-"))
    else:
        c.insist(cfg["test_home"] is None and c.serial(c.frozen()) == c.serial(manifest))
        audit_parent()
        home = Path.home().resolve(strict=True)
    scope = cfg["scope"]
    c.insist(
        type(scope) is str and len(scope) == 64 and all(ch in "0123456789abcdef" for ch in scope)
    )

    def exchange(slot, packet):
        c.wire_write(sys.stdout.buffer, dict(slot=slot, packet=packet))
        return c.wire_read(sys.stdin.buffer)

    def pause():
        root, _ = c.roots(home, fp, mock)
        return not c.absent(root / "PAUSE")

    report = execute(home, manifest, scope, mock, cfg["resume"], exchange, pause)
    c.wire_write(sys.stdout.buffer, dict(report=report))


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--status"]:
            from book import read_status

            manifest = build()
            c.insist(c.serial(manifest) == c.serial(c.frozen()))
            print(c.serial(read_status(Path.home().resolve(strict=True), manifest, False)))
        else:
            c.insist(sys.argv[1:] == ["--pipe"])
            worker()
    except BaseException:
        # Suppress tracebacks, including exceptions with provider-controlled text.
        raise SystemExit(2) from None
