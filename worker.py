import os
import sys

from app_runtime import enforce_required_python_runtime

if __name__ == "__main__":
    enforce_required_python_runtime(__file__)

from PushShoppingList.services.job_queue_service import JobQueueUnavailable
from PushShoppingList.services.job_queue_service import log_job_queue_startup_diagnostics
from PushShoppingList.services.job_queue_service import redis_queue_connection
from PushShoppingList.services.job_queue_service import worker_queue_names
from PushShoppingList.services.openai_model_service import apply_openai_model_overrides


def worker_class():
    if sys.platform == "win32":
        # RQ's default worker forks for each job. Run jobs in this dedicated
        # worker process on Windows, including on RQ versions that assume SIGALRM.
        from rq import SimpleWorker
        from rq.timeouts import TimerDeathPenalty

        class WindowsWorker(SimpleWorker):
            death_penalty_class = TimerDeathPenalty

        return WindowsWorker

    from rq import Worker

    return Worker


def configure_worker_logging():
    """A redirected Windows console may use a legacy code page without emoji."""
    for stream in (sys.stdout, sys.stderr):
        # Python uses surrogateescape for stdout on Windows pipes. It still
        # raises for ordinary Unicode characters missing from the code page.
        if hasattr(stream, "reconfigure") and getattr(stream, "errors", None) in {"strict", "surrogateescape"}:
            stream.reconfigure(errors="backslashreplace")


def main():
    configure_worker_logging()
    apply_openai_model_overrides()
    log_job_queue_startup_diagnostics(force=True)
    try:
        connection, _ = redis_queue_connection()
        Worker = worker_class()
    except JobQueueUnavailable as exc:
        raise SystemExit(f"[worker] Redis/RQ unavailable reason={exc.reason} error={exc}") from exc
    except ImportError as exc:
        raise SystemExit(
            "[worker] RQ Python package is not installed. "
            f'Run: "{sys.executable}" -m pip install -r requirements.txt'
        ) from exc

    queue_names = worker_queue_names()
    print(f"[worker] Listening on queues: {', '.join(queue_names)}")
    # Discard the one-second readiness socket. RQ sets a longer timeout for
    # blocking dequeues on new connections.
    connection.connection_pool.disconnect()
    worker = Worker(queue_names, connection=connection)
    worker.work(with_scheduler=os.getenv("RQ_WITH_SCHEDULER", "0").strip() == "1")


def run_local_worker():
    """Avoid duplicate workers if the development launcher is opened twice."""
    from contextlib import ExitStack

    from PushShoppingList.services.file_lock_service import WorkspaceLockTimeout, process_lock
    from PushShoppingList.services.job_service import JOBS_DB_PATH

    with ExitStack() as stack:
        try:
            stack.enter_context(process_lock(JOBS_DB_PATH.with_suffix(".worker.lock"), timeout_seconds=0))
        except WorkspaceLockTimeout:
            print("[worker] Local worker already running for this jobs database.")
            return
        main()


if __name__ == "__main__":
    if "--local" in sys.argv[1:]:
        run_local_worker()
    else:
        main()
