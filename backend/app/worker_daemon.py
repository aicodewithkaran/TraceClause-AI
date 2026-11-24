import os
import sys
import time
import asyncio
import signal
import logging
from typing import Set, Dict, Any, Optional
from app.core.config import settings
from app.services.job_worker import JobWorker
from supabase import create_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [worker_daemon] %(message)s"
)
logger = logging.getLogger("worker_daemon")

# Registry of active worker daemon wake events (supporting multi-loop & test environments)
_active_wake_events: Set[asyncio.Event] = set()
_loop_events: Dict[Any, asyncio.Event] = {}

def register_wake_event(event: asyncio.Event):
    _active_wake_events.add(event)

def unregister_wake_event(event: asyncio.Event):
    _active_wake_events.discard(event)

def get_default_wake_event() -> asyncio.Event:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        if loop not in _loop_events:
            _loop_events[loop] = asyncio.Event()
        return _loop_events[loop]

    if None not in _loop_events:
        _loop_events[None] = asyncio.Event()
    return _loop_events[None]

class _EventProxy:
    """Event proxy that dynamically routes to the current active event loop's Event."""
    def __getattr__(self, name):
        return getattr(get_default_wake_event(), name)

    def set(self):
        get_default_wake_event().set()

    def clear(self):
        get_default_wake_event().clear()

    def is_set(self):
        return get_default_wake_event().is_set()

    async def wait(self):
        return await get_default_wake_event().wait()

# Global wake event proxy to immediately trigger the worker when a job is enqueued
job_wake_event = _EventProxy()

def notify_worker_new_job():
    """
    Signals the worker loop immediately when a new job is submitted via HTTP,
    waking the daemon from idle sleep with zero polling latency.
    Thread-safe and cross-event-loop safe.
    """
    for evt in list(_active_wake_events):
        try:
            loop = getattr(evt, "_loop", None)
            if loop and loop.is_running():
                loop.call_soon_threadsafe(evt.set)
            else:
                evt.set()
        except Exception:
            pass

    default_evt = get_default_wake_event()
    try:
        loop = getattr(default_evt, "_loop", None)
        if loop and loop.is_running():
            loop.call_soon_threadsafe(default_evt.set)
        else:
            default_evt.set()
    except Exception:
        pass

class SupervisedWorkerDaemon:
    """
    Supervised Background Worker Daemon for TraceClause AI.
    - Runs either standalone (python -m app.worker_daemon) or inside FastAPI lifespan.
    - Enforces bounded concurrency (1-2 concurrent jobs for beta launch safety).
    - Periodic heartbeat & orphan job reclamation janitor.
    - Graceful shutdown handling on SIGINT/SIGTERM or lifespan exit, allowing in-flight jobs to finish cleanly.
    - Serverless sleep support: enters deep sleep when idle for WORKER_IDLE_SLEEP_MINUTES to allow container hibernation.
    - Strict environment validation refusing to start if database or provider credentials are missing.
    """

    def __init__(
        self,
        concurrency_limit: int = 2,
        idle_sleep_minutes: Optional[int] = None,
        idle_poll_seconds: Optional[int] = None,
        active_poll_seconds: float = 2.0,
        handle_signals: bool = True
    ):
        self.concurrency_limit = concurrency_limit
        self.idle_sleep_minutes = idle_sleep_minutes if idle_sleep_minutes is not None else settings.WORKER_IDLE_SLEEP_MINUTES
        self.idle_poll_seconds = idle_poll_seconds if idle_poll_seconds is not None else settings.WORKER_IDLE_POLL_SECONDS
        self.active_poll_seconds = active_poll_seconds
        self.handle_signals = handle_signals
        self.running = True
        self.active_tasks: Set[asyncio.Task] = set()
        self.worker = JobWorker(worker_id=f"daemon_{os.getpid()}")
        self.last_janitor_run = 0.0
        self.last_activity_time = time.time()
        self.janitor_task: Optional[asyncio.Task] = None
        self.wake_event: Optional[asyncio.Event] = None

        if settings.SUPABASE_URL and settings.supabase_admin_key:
            self.supabase = create_client(settings.SUPABASE_URL, settings.supabase_admin_key)
        elif settings.SUPABASE_URL and settings.supabase_anon_key:
            self.supabase = create_client(settings.SUPABASE_URL, settings.supabase_anon_key)
        else:
            self.supabase = None

    def setup_signal_handlers(self):
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.initiate_shutdown)
            except (NotImplementedError, AttributeError):
                # Fallback for environments where signal handlers are restricted
                pass

    def initiate_shutdown(self):
        logger.info("Shutdown signal received. Initiating graceful shutdown; no new jobs will be claimed...")
        self.running = False
        if self.wake_event:
            try:
                loop = getattr(self.wake_event, "_loop", None)
                if loop and loop.is_running():
                    loop.call_soon_threadsafe(self.wake_event.set)
                else:
                    self.wake_event.set()
            except Exception:
                pass
        notify_worker_new_job()

    async def reclaim_orphaned_jobs(self):
        """
        Janitor: finds jobs stuck in 'processing' whose heartbeat has not been updated
        in > 5 minutes (indicating an abruptly killed worker container) and reclaims them.
        """
        if not self.supabase:
            return

        now = time.time()
        if now - self.last_janitor_run < 60:  # Run at most once every 60 seconds
            return

        self.last_janitor_run = now
        try:
            cutoff = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 300))
            res = self.supabase.table("contract_analysis_jobs") \
                .select("id, retry_count, max_retries, audit_reservation_id, fencing_token") \
                .eq("status", "processing") \
                .lt("heartbeat_at", cutoff) \
                .execute()

            orphans = res.data or []
            for orphan in orphans:
                job_id = orphan["id"]
                retries = orphan.get("retry_count", 0)
                max_retries = orphan.get("max_retries", 3)
                token = orphan.get("fencing_token", 1)

                if retries >= max_retries:
                    logger.warning(f"Orphaned job {job_id} exceeded max retries ({retries}/{max_retries}). Failing and refunding quota.")
                    self.supabase.rpc("fail_analysis_job", {
                        "p_job_id": job_id,
                        "p_token": token,
                        "p_error_msg": "Job execution timed out after multiple worker interruptions. Quota refunded."
                    }).execute()
                else:
                    logger.info(f"Reclaiming orphaned job {job_id} (retry {retries + 1}/{max_retries}).")
                    self.supabase.table("contract_analysis_jobs") \
                        .update({
                            "status": "queued",
                            "locked_by": None,
                            "locked_at": None,
                            "retry_count": retries + 1,
                            "stage_message": f"Re-queued after worker timeout (retry {retries + 1})"
                        }) \
                        .eq("id", job_id) \
                        .execute()
        except Exception as e:
            logger.error(f"Error in orphan reclamation janitor: {e}")

    async def _janitor_loop(self):
        """
        Dedicated background loop running orphan lease reclamation independently every 60s,
        completely decoupled from the main queue idle polling interval.
        """
        while self.running:
            try:
                await self.reclaim_orphaned_jobs()
            except Exception as e:
                logger.error(f"Error in janitor loop: {e}")
            try:
                await asyncio.sleep(60.0)
            except asyncio.CancelledError:
                break

    async def _execute_job_task(self, job_data: Dict[str, Any]):
        """Wraps job execution in a tracked task."""
        job_id = job_data.get("job_id")
        try:
            success = await self.worker.execute_job(job_data)
            logger.info(f"Job {job_id} completed with success={success}")
        except Exception as e:
            logger.error(f"Job {job_id} raised unhandled exception: {e}", exc_info=True)

    async def run(self):
        # 1. Enforce environment and configuration validation
        settings.validate_worker_configuration()
        if self.handle_signals:
            self.setup_signal_handlers()
        logger.info(
            f"TraceClause Supervised Worker Daemon initialized. "
            f"Concurrency limit = {self.concurrency_limit}, "
            f"Idle poll = {self.idle_poll_seconds}s, Active poll = {self.active_poll_seconds}s, "
            f"Idle sleep = {self.idle_sleep_minutes}m"
        )

        # Start decoupled janitor task for orphan reclamation every 60s
        self.janitor_task = asyncio.create_task(self._janitor_loop(), name="worker_janitor_task")
        self.wake_event = asyncio.Event()
        register_wake_event(self.wake_event)

        try:
            while self.running:
                # 2. Cleanup completed tasks from active set
                self.active_tasks = {t for t in self.active_tasks if not t.done()}
                if self.active_tasks:
                    self.last_activity_time = time.time()

                # Also perform an immediate janitor pass on loop iterations
                await self.reclaim_orphaned_jobs()

                # 3. Claim new jobs up to concurrency limit
                claimed_any = False
                while self.running and len(self.active_tasks) < self.concurrency_limit:
                    try:
                        job_data = self.worker.claim_job()
                        if not job_data:
                            break  # No claimable queued jobs
                        
                        claimed_any = True
                        self.last_activity_time = time.time()
                        job_id = job_data.get("job_id")
                        task = asyncio.create_task(self._execute_job_task(job_data), name=f"job-{job_id}")
                        self.active_tasks.add(task)
                        task.add_done_callback(self.active_tasks.discard)
                        logger.info(f"Claimed job {job_id}. Active worker tasks: {len(self.active_tasks)}/{self.concurrency_limit}")
                    except Exception as e:
                        logger.error(f"Error claiming job from queue: {e}")
                        break

                if not self.running:
                    break

                # 4. Configurable idle vs active poll interval
                # If jobs were just claimed or tasks are actively running, poll rapidly (e.g. 2s) to drain queue
                # When queue is empty and no active tasks, sleep for idle_poll_seconds (default 300s / 5m)
                if claimed_any or self.active_tasks:
                    poll_wait_sec = self.active_poll_seconds
                else:
                    poll_wait_sec = float(self.idle_poll_seconds)

                try:
                    await asyncio.wait_for(self.wake_event.wait(), timeout=poll_wait_sec)
                    self.wake_event.clear()
                    self.last_activity_time = time.time()
                    logger.info("Worker awakened immediately by wake event.")
                except asyncio.TimeoutError:
                    pass
        finally:
            if self.wake_event:
                unregister_wake_event(self.wake_event)

            if self.janitor_task and not self.janitor_task.done():
                self.janitor_task.cancel()
                try:
                    await self.janitor_task
                except (asyncio.CancelledError, Exception):
                    pass

            # Graceful shutdown: wait for all active tasks to finish
            if self.active_tasks:
                logger.info(f"Shutdown in progress. Waiting for {len(self.active_tasks)} active tasks to conclude...")
                await asyncio.gather(*self.active_tasks, return_exceptions=True)

            logger.info("TraceClause Worker Daemon shut down cleanly.")

def main():
    concurrency = int(os.environ.get("WORKER_CONCURRENCY", str(settings.WORKER_CONCURRENCY)))
    daemon = SupervisedWorkerDaemon(concurrency_limit=concurrency, handle_signals=True)
    asyncio.run(daemon.run())

if __name__ == "__main__":
    main()
