"""Job execution.

Normal mode: one daemon thread per job, at most two heavy jobs at once, so the page can
poll live progress. Sync mode (serverless hosts): run inside the request, because
background threads are not guaranteed to run after the response is sent.
"""
import logging
import threading
import traceback

from django.conf import settings
from django.db import close_old_connections, connection
from django.utils import timezone

from .models import EnhancementJob

log = logging.getLogger("pixelforge")
_slots = threading.BoundedSemaphore(2)
_running = set()
_lock = threading.Lock()


def is_running(job_id):
    with _lock:
        return str(job_id) in _running


def _run(job_id):
    Job = EnhancementJob
    job = Job.objects.get(pk=job_id)
    job.status = Job.PROCESSING
    job.save(update_fields=["status"])
    try:
        from .engine.pipeline import execute
        execute(job)
    except Exception as exc:  # report to the UI instead of dying silently
        log.error("job %s failed\n%s", job_id, traceback.format_exc())
        job.refresh_from_db()
        job.status = Job.FAILED
        job.error = f"{type(exc).__name__}: {exc}"[:500]
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error", "finished_at"])


def _work(job_id):
    try:
        with _slots:
            close_old_connections()
            _run(job_id)
    finally:
        with _lock:
            _running.discard(job_id)
        connection.close()


def start(job_id):
    job_id = str(job_id)
    if getattr(settings, "PIXELFORGE_SYNC", False):
        _run(job_id)
        return
    with _lock:
        _running.add(job_id)
    threading.Thread(target=_work, args=(job_id,), daemon=True, name=f"pf-{job_id[:8]}").start()
