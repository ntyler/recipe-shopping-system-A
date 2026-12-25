"""Outer operator console. Only the explicit live path can read one dedicated credential."""
from pathlib import Path
import base64
from contextlib import closing
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as c


def child_args(script):
    # Limit the worker's environment to OS paths. Never forward the caller's credentials.
    env = {
        k: os.getenv(k)
        for k in ("SystemRoot", "USERPROFILE", "HOME", "TEMP", "TMP")
        if os.getenv(k)
    }
    return [sys.executable, *c.FLAGS, str(c.HERE / script)], dict(
        cwd=c.HERE, env=env, stderr=subprocess.DEVNULL, executable=sys.executable
    )


def authorization(fp, resume):
    action = "RESUME" if resume else "START"
    return f"{action} ONE {fp} 24 REQUESTS TOTAL USD 11 TOTAL"


def authorize(candidate, resume, answers):
    fp = candidate["fingerprint"]
    spec = c.authenticate(candidate, fp)
    c.insist(type(resume) is bool and answers["permission"] == authorization(fp, resume))
    c.insist(
        set(answers)
        == {"permission", "project", "name", "binding", "access", "rates", "custody", "controls"}
    )
    project = answers["project"]
    c.insist(type(project) is str and re.fullmatch(r"proj_[A-Za-z0-9_-]{6,128}", project))
    c.insist(
        answers["name"] == "Pantry Evaluation" and answers["binding"] == "DEDICATED KEY VERIFIED"
    )
    c.insist(answers["access"] == " ".join(c.PINNED))
    c.insist(
        answers["rates"]
        == "STANDARD 5 .50 30 1050000 LONG 272000 10 1 45 MINI .75 .075 4.50 400000 NO EXTRAS"
    )
    c.insist(answers["custody"] == ("SAME RUN CLEAN BOUNDARY" if resume else "NEVER STARTED"))
    c.insist(answers["controls"] == "ISOLATED EXCLUSIVE VERIFIED")
    c.insist(
        spec["accounting"]["max_requests"] == 24
        and spec["accounting"]["maximum_usd"] == "11.00000000"
    )
    return project


def operator(candidate, resume):
    c.insist(os.name == "nt" and sys.stdin.isatty() and sys.stdout.isatty())
    print("Live gate. Read the runbook first. Stop unless independently verified today.")
    print("Enter only public confirmations. Never type a key. Blank input cancels.")
    prompts = {
        "permission": "Exact authorization including fingerprint and both limits",
        "project": "Verified public project ID",
        "name": "Dedicated project name",
        "binding": "Windows user credential and dedicated project binding",
        "access": "Two available pinned snapshots in order",
        "rates": "Verified current Standard rates, contexts and charges",
        "custody": "Single-run custody status",
        "controls": "Isolation, exclusivity and transport controls",
    }
    answers = {}
    for field, prompt in prompts.items():
        answers[field] = input(prompt + " > ")
        c.insist(answers[field])
    return authorize(candidate, resume, answers)


def post(connection, credential, project, packet, boundary):
    """One direct HTTPS request. HTTP error bodies and redirect targets are ignored."""
    try:
        with closing(connection(c.HOST, timeout=45)) as conn:
            c.insist(getattr(conn, "debuglevel", 0) == 0)
            data = c.serial(packet).encode("ascii")
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + credential,
                "OpenAI-Project": project,
                "Connection": "close",
            }
            boundary()
            conn.connect()
            conn.auto_open = 0
            # Recheck STOP and the approval deadline after DNS and TLS negotiation.
            boundary()
            conn.request("POST", c.ROUTE, body=data, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                return {"error": "HTTP_ERROR"}
            # A conflicting project header or a non-JSON reply is unusable.
            c.insist(response.getheader("openai-project", project) == project)
            c.insist(
                response.getheader("content-type", "").split(";")[0].strip().lower()
                == "application/json"
            )
            data = response.read(c.BOUND + 1)
            c.insist(0 < len(data) <= c.BOUND)
            return {"body": base64.b64encode(data).decode("ascii")}
    except TimeoutError:
        return {"error": "TIMEOUT"}
    except ConnectionError:
        return {"error": "CONNECTION"}
    except Exception:
        return {"error": "REQUEST_ERROR"}


class Relay:
    """Independent delivery tickets, one consumer, immutable model and order."""

    def __init__(self, home, candidate, mock, project, resume, deadline, material):
        self.fp = candidate["fingerprint"]
        self.spec = c.authenticate(candidate, self.fp)
        self.root, self.custody = c.roots(home, self.fp, mock)
        self.deadline = deadline
        self.project = project
        self.material = material
        self.pair = None
        machine = "synthetic" if mock else os.getenv("COMPUTERNAME")
        c.insist(machine)
        self.scope = c.digest([self.fp, project, mock, str(home), machine])
        self.next = 1
        if resume:
            c.check_stop(self.root, self.custody)
            prior = {p.name for p in self.custody.glob("send-*")}
            self.next = len(prior) + 1
            c.insist(
                self.next <= c.LIMIT and prior == {f"send-{k:02d}" for k in range(1, self.next)}
            )
        else:
            c.insist(c.absent(self.root) and c.absent(self.custody))
        self.mock = mock
        self.stopped = False

    def boundary(self):
        c.insist(time.monotonic() < self.deadline)
        c.check_stop(self.root, self.custody)

    def __call__(self, n, packet):
        c.insist(not self.stopped and type(n) is int and n == self.next and 1 <= n <= c.LIMIT)
        self.stopped = True
        row = self.spec["schedule"][n - 1]
        c.insist(row["slot"] == n and row["payload_sha256"] == c.digest(packet))
        c.insist(packet["model"] == row["model"] and packet["store"] is False)
        self.boundary()
        identity = {"version": 2, "mock": self.mock, "scope": self.scope, "fingerprint": self.fp}
        c.insist(all(c.get(p / "identity") == identity for p in (self.root, self.custody)))
        c.mark_dispatch(self.root, self.custody, n, packet, self.fp)
        self.next += 1
        try:
            if self.pair is None:
                self.pair = self.material()
            key, connect = self.pair
            reply = post(connect, key, self.project, packet, self.boundary)
        except Exception:
            reply = {"error": "REQUEST_ERROR"}
        self.stopped = "error" in reply
        return reply


def supervise(candidate, project, resume, deadline, *, simulation=None):
    mock = simulation is not None
    if mock:
        home, material = simulation
    else:
        c.insist(project is None and deadline is None)
        project, deadline = preflight(candidate, resume)
        home = Path.home().resolve(strict=True)
        c.insist(c.serial(c.frozen()) == c.serial(candidate))

        def material():
            # This closure exists only after console consent. The relay calls it
            # once, after the worker and the independent dispatch receipt agree.
            import winreg
            import http.client
            import ssl

            c.insist(time.monotonic() < deadline)
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ
            ) as store:
                key, kind = winreg.QueryValueEx(store, "PANTRY_EVALUATION_KEY")
            c.insist(kind == winreg.REG_SZ and re.fullmatch(r"sk-proj-[A-Za-z0-9_-]+", key))
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_default_certs()
            c.insist(ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED)
            return key, lambda host, timeout: http.client.HTTPSConnection(
                host, timeout=timeout, context=ctx
            )

    relay = Relay(home, candidate, mock, project, resume, deadline, material)
    args, opts = child_args("engine.py")
    with subprocess.Popen(
        [*args, "--pipe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, **opts
    ) as child:
        try:
            c.wire_write(
                child.stdin,
                dict(
                    mock=mock,
                    scope=relay.scope,
                    resume=resume,
                    fp=relay.fp,
                    test_home=str(home) if mock else None,
                ),
            )
            while True:
                msg = c.wire_read(child.stdout)
                if set(msg) == {"report"}:
                    c.insist(
                        child.wait(timeout=10) == 0
                        and msg["report"]["reservations"] == relay.next - 1
                    )
                    return msg["report"]
                c.insist(set(msg) == {"slot", "packet"})
                c.wire_write(child.stdin, relay(msg["slot"], msg["packet"]))
        finally:
            relay.pair = None
            child.stdin.close()


def preflight(candidate, resume):
    # No console confirmation, test results, or disk file alone is spending authority.
    c.insist(os.name == "nt" and sys.stdin.isatty() and sys.stdout.isatty())
    c.authenticate(candidate, candidate["fingerprint"])
    args, opts = child_args("verify.py")
    ready = subprocess.run(args, stdout=subprocess.PIPE, timeout=600, **opts)
    c.insist(
        ready.returncode == 0 and c.parse(ready.stdout)["fingerprint"] == candidate["fingerprint"]
    )
    start = time.monotonic()
    project = operator(candidate, resume)
    c.insist(time.monotonic() - start < c.AGE)
    return project, start + c.AGE


def live(candidate, resume):
    result = supervise(candidate, None, resume, None)
    # Only bounded numerical and categorical summary data reach the console.
    c.insist(result["status"] in ("complete", "paused", "halted"))
    counts = {k: result[k] for k in ("reservations", "completed", "unknown", "untouched")}
    c.insist(all(type(v) is int and 0 <= v <= c.LIMIT for v in counts.values()))
    amounts = {k: result[k] for k in ("guard_usd", "peak_usd", "metered_usd")}
    c.insist(all(re.fullmatch(r"\d{1,2}\.\d{8}", v) for v in amounts.values()))
    print(c.serial(dict(status=result["status"], **counts, **amounts)))
    return 0 if result["status"] == "complete" else 2


def main(args):
    if not args:
        print("Offline. No execution. Use verify.py for the synthetic suite.")
        return 0
    c.insist(args in (["--live-start"], ["--live-resume"]))
    return live(c.frozen(), args == ["--live-resume"])


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except BaseException:
        print("BLOCKED. Preserve both records. Do not replay or reinitialize.")
        code = 2
    raise SystemExit(code)
