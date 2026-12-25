"""Offline-only release checks. No client, application startup, or secrets."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as c
import runner
from scenarios import Fake, PROJECT, MARK, FAKE


def offline(event, args):
    if event.startswith(("socket.", "http.client.", "urllib.", "winreg.", "os.system")):
        raise c.Halt()
    if event == "subprocess.Popen":
        c.insist(args[0] == sys.executable)
        allowed = [
            [*runner.child_args(name)[0], arg]
            for name, arg in [("scenarios.py", "--offline-suite"), ("engine.py", "--pipe")]
        ]
        c.insist(any(args[1] == a or args[1] == subprocess.list2cmdline(a) for a in allowed))


sys.addaudithook(offline)


def verify():
    cmd, options = runner.child_args("scenarios.py")
    job = subprocess.run([*cmd, "--offline-suite"], stdout=subprocess.PIPE, timeout=480, **options)
    if job.returncode:
        raise c.Halt("Synthetic suite failed. Run scenarios.py --offline-suite locally.")
    result = c.parse(job.stdout)
    candidate = result.pop("manifest")
    fp = candidate["fingerprint"]
    spec = c.authenticate(candidate, fp)
    # A new process on resume must pick up the actual ledger and dispatch ticket chain.
    with TemporaryDirectory(prefix="phase2f3-mock-") as tmp:
        home = Path(tmp).resolve()
        root, custody = c.roots(home, fp, True)
        fake = Fake()

        def pause(packet):
            from scenarios import envelope

            if len(fake.calls) == 1:
                competing = Fake()
                try:
                    runner.supervise(
                        candidate,
                        PROJECT,
                        True,
                        time.monotonic() + c.AGE,
                        simulation=(home, competing.material),
                    )
                except c.Halt:
                    c.insist(competing.clean(0))
                else:
                    raise AssertionError("concurrent worker accepted")
            if len(fake.calls) == 12:
                (root / "PAUSE").touch()
            return 200, envelope(packet)

        fake.make = pause
        partial = runner.supervise(
            candidate, PROJECT, False, time.monotonic() + c.AGE, simulation=(home, fake.material)
        )
        c.insist(
            partial["status"] == "paused"
            and partial["reservations"] == partial["completed"] == 12
            and fake.clean(12)
        )
        (root / "PAUSE").unlink()
        more = Fake()
        complete = runner.supervise(
            candidate, PROJECT, True, time.monotonic() + c.AGE, simulation=(home, more.material)
        )
        c.insist(
            complete["status"] == "complete"
            and complete["completed"] == complete["reservations"] == 24
            and more.clean(12)
        )
        c.insist(complete["unknown"] == complete["untouched"] == 0)
        c.insist(fake.calls + more.calls == [r["payload_sha256"] for r in spec["schedule"]])
        c.insist(len(list(custody.glob("send-*"))) == 24)
        for path in home.rglob("*"):
            if path.is_file():
                raw = path.read_bytes()
                c.insist(
                    all(
                        x.encode() not in raw
                        for x in (MARK, FAKE, PROJECT, "Authorization", "The coating lists")
                    )
                )
    summary = dict(
        fingerprint=fp,
        scope="offline only",
        provider_requests=0,
        spending_usd="0.00",
        live_authority=False,
        provider_checks="pending",
        **result,
        protocol=dict(
            sequential_workers=2,
            competing_workers_blocked=1,
            clean_pause_after=12,
            unique_mock_dispatches=24,
            replayed=0,
            live_material_reads=0,
        ),
        independent=spec["independent"]
    )
    return {
        name: json.dumps(value, sort_keys=True, indent=2) + "\n"
        for name, value in (("manifest.json", candidate), ("verification.json", summary))
    }, summary


if __name__ == "__main__":
    c.insist(sys.argv[1:] in ([], ["--freeze-offline"]))
    files, report = verify()
    if sys.argv[1:]:
        c.OUT.mkdir(exist_ok=False)
        for name, body in files.items():
            with (c.OUT / name).open("x", encoding="utf-8", newline="") as stream:
                stream.write(body)
    for name, body in files.items():
        c.insist(c.direct(c.OUT / name).read_text(encoding="utf-8") == body)
    print(c.serial(report))
