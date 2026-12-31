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


def main():
    apply_openai_model_overrides()
    log_job_queue_startup_diagnostics(force=True)
    try:
        connection, Queue = redis_queue_connection()
        from rq import Worker
    except JobQueueUnavailable as exc:
        raise SystemExit(f"[worker] Redis/RQ unavailable reason={exc.reason} error={exc}") from exc
    except ImportError as exc:
        raise SystemExit(
            "[worker] RQ Python package is not installed. "
            f'Run: "{sys.executable}" -m pip install -r requirements.txt'
        ) from exc

    queue_names = worker_queue_names()
    print(f"[worker] Listening on queues: {', '.join(queue_names)}")
    worker = Worker([Queue(name, connection=connection) for name in queue_names], connection=connection)
    worker.work(with_scheduler=os.getenv("RQ_WITH_SCHEDULER", "0").strip() == "1")


if __name__ == "__main__":
    main()
