import threading
from django.conf import settings
from django.db import close_old_connections, connection

from .models import BackgroundJob


def enqueue_background_job(job_type: str, target_id, fn, *args, **kwargs) -> BackgroundJob:
    """
    Create a BackgroundJob and execute `fn(*args, **kwargs)` asynchronously in a daemon thread.
    Runs inline when inside an uncommitted test transaction or when MASHROOI_AI_ASYNC=False.
    """
    job = BackgroundJob.objects.create(
        job_type=job_type,
        target_id=target_id,
        status=BackgroundJob.Status.PENDING,
    )

    def _runner(manage_connections: bool):
        if manage_connections:
            close_old_connections()
        try:
            BackgroundJob.objects.filter(pk=job.pk).update(
                status=BackgroundJob.Status.RUNNING
            )
            fn(*args, **kwargs)
            BackgroundJob.objects.filter(pk=job.pk).update(
                status=BackgroundJob.Status.COMPLETED
            )
        except Exception as exc:
            BackgroundJob.objects.filter(pk=job.pk).update(
                status=BackgroundJob.Status.FAILED,
                error_message=str(exc),
            )
        finally:
            if manage_connections:
                close_old_connections()

    run_async = getattr(settings, "MASHROOI_AI_ASYNC", True) and not connection.in_atomic_block
    if run_async:
        threading.Thread(target=_runner, args=(True,), daemon=True).start()
    else:
        _runner(False)

    job.refresh_from_db()
    return job
