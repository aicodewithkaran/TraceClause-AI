import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.rate_limiter import IPRateLimitMiddleware
from app.api.v1.api import api_router

logger = logging.getLogger("main")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: strictly validate production security configuration
    settings.validate_security_configuration()

    worker_task = None
    worker_daemon = None

    if settings.RUN_WORKER_IN_PROCESS:
        try:
            from app.worker_daemon import SupervisedWorkerDaemon
            worker_daemon = SupervisedWorkerDaemon(
                concurrency_limit=settings.WORKER_CONCURRENCY,
                idle_sleep_minutes=settings.WORKER_IDLE_SLEEP_MINUTES,
                idle_poll_seconds=settings.WORKER_IDLE_POLL_SECONDS,
                handle_signals=False
            )
            worker_task = asyncio.create_task(worker_daemon.run(), name="lifespan_worker_daemon")
            app.state.worker_daemon = worker_daemon
            app.state.worker_task = worker_task
            logger.info("Started in-process worker daemon in FastAPI lifespan.")
        except Exception as e:
            logger.error(f"Failed to start in-process background worker daemon: {e}")

    yield

    # Graceful shutdown logic: drain in-flight jobs
    if worker_daemon and worker_task:
        logger.info("Initiating graceful shutdown for in-process worker daemon...")
        worker_daemon.initiate_shutdown()
        try:
            await asyncio.wait_for(asyncio.shield(worker_task), timeout=30.0)
            logger.info("In-process worker daemon drained and finished cleanly.")
        except asyncio.TimeoutError:
            logger.warning("Worker daemon did not complete active jobs within 30s grace period. Cancelling task.")
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass
        except Exception as e:
            logger.error(f"Error during worker daemon shutdown: {e}")

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan
)

# Abuse protection: In-memory sliding-window IP rate limiting
app.add_middleware(
    IPRateLimitMiddleware, 
    max_requests_per_minute=settings.MAX_REQUESTS_PER_MINUTE_PER_IP
)

# CORS setup for decoupled Next.js frontend (Supports production domain and any localhost/127.0.0.1 port)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)

@app.get("/")
def root():
    return {
        "app": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "status": "online",
        "docs": "/docs"
    }
