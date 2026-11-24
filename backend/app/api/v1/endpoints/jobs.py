import uuid
import asyncio
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from app.schemas.job import (
    ContractJobCreateRequest, 
    ContractJobCreateResponse, 
    ContractJobStatusResponse
)
from app.core.security import get_current_user, AuthenticatedUser
from app.services.job_worker import JobWorker
from app.services.quota_service import QuotaService
from app.core.config import settings
from app.core.rate_limiter import audit_rate_limiter
from app import worker_daemon
from supabase import create_client

logger = logging.getLogger("jobs")
router = APIRouter()
worker = JobWorker()

def _get_supabase_admin():
    if settings.SUPABASE_URL and settings.supabase_admin_key:
        return create_client(settings.SUPABASE_URL, settings.supabase_admin_key)
    if settings.SUPABASE_URL and settings.supabase_anon_key:
        return create_client(settings.SUPABASE_URL, settings.supabase_anon_key)
    return None

@router.post("/submit", response_model=ContractJobCreateResponse)
async def submit_analysis_job(
    req: ContractJobCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: AuthenticatedUser = Depends(get_current_user)
):
    """
    Submits a contract analysis job to the durable PostgreSQL queue.
    Enforces maximum concurrent active jobs per user, reserves quota atomically
    via QuotaService (calling the authorized SECURITY DEFINER stored procedure),
    creates the analysis job and stages extracted text payload.
    Returns in < 200ms with a unique job ID.
    """
    # Circuit Breaker Kill Switch: Assert AI processing is operational
    if not settings.AI_PROCESSING_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI contract analysis processing is temporarily paused for scheduled maintenance. Please try again shortly."
        )

    # Per-user audit submission rate limiting (Redis-backed atomic sliding window; fail closed on outage)
    audit_rate_limiter.check_or_raise(current_user.id)

    if not req.extracted_text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Contract extracted text cannot be empty."
        )

    supabase = _get_supabase_admin()
    if not supabase:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service unavailable. Request failed closed."
        )

    user_id = current_user.id
    audit_reservation_id = str(uuid.uuid4())

    # 1. Enforce Concurrency Limit: Maximum concurrent active jobs per user
    try:
        active_jobs_res = supabase.table("contract_analysis_jobs") \
            .select("id") \
            .eq("user_id", user_id) \
            .in_("status", ["queued", "processing"]) \
            .execute()
        active_count = len(active_jobs_res.data) if active_jobs_res.data else 0
        if active_count >= settings.MAX_CONCURRENT_ACTIVE_JOBS_PER_USER:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Concurrency limit exceeded: maximum {settings.MAX_CONCURRENT_ACTIVE_JOBS_PER_USER} active analysis jobs permitted at a time. Please wait for previous jobs to complete."
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking active jobs concurrency for user {user_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service unavailable. Request failed closed."
        )

    # 2. Check workspace membership if workspace_id provided
    if req.workspace_id:
        try:
            member_res = supabase.table("workspace_members") \
                .select("workspace_id") \
                .eq("workspace_id", req.workspace_id) \
                .eq("user_id", user_id) \
                .execute()
            if not member_res.data or len(member_res.data) == 0:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access Denied: Not a member of the specified workspace."
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error verifying workspace membership: {e}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database service unavailable. Request failed closed."
            )

    # 3. Atomically Reserve Quota via QuotaService
    # Calls public.reserve_quota (authorized SECURITY DEFINER stored procedure)
    quota_info = QuotaService.reserve_quota(user_id, audit_reservation_id)
    tier = quota_info.get("tier", "free")
    quota_used = quota_info.get("quota_used", 1)
    tier_limit = quota_info.get("limit", 3)

    # 4. Insert analysis job and staged payload with compensating rollback on failure
    job_id = None
    try:
        job_insert = supabase.table("contract_analysis_jobs").insert({
            "user_id": user_id,
            "workspace_id": req.workspace_id,
            "audit_reservation_id": audit_reservation_id,
            "file_name": req.file_name,
            "retain_audit": req.retain_audit,
            "status": "queued",
            "fencing_token": 1
        }).execute()

        if not job_insert.data or len(job_insert.data) == 0:
            raise RuntimeError("Database did not return created job row.")

        job_id = str(job_insert.data[0]["id"])

        staged_insert = supabase.table("staged_job_payloads").insert({
            "job_id": job_id,
            "extracted_text": req.extracted_text
        }).execute()

        if not staged_insert.data or len(staged_insert.data) == 0:
            raise RuntimeError("Database did not return staged payload row.")

    except Exception as e:
        logger.error(f"Failed creating job record or staging payload: {e}")
        # Compensating rollback
        if job_id:
            try:
                supabase.table("contract_analysis_jobs").delete().eq("id", job_id).execute()
            except Exception as del_err:
                logger.error(f"Failed deleting orphaned job {job_id}: {del_err}")
        QuotaService.release_quota(user_id, audit_reservation_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Job creation failed: {e}"
        )

    # 5. Signal the worker immediately so new jobs start with zero polling delay
    worker_daemon.notify_worker_new_job()

    return ContractJobCreateResponse(
        job_id=job_id,
        audit_reservation_id=audit_reservation_id,
        tier=tier,
        status="queued",
        usage_after_reservation=quota_used,
        tier_limit=tier_limit
    )

@router.get("/{job_id}", response_model=ContractJobStatusResponse)
async def get_job_status(
    job_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves the real-time status and progress of a contract analysis job.
    Strict tenant isolation: non-owners cannot inspect other users' jobs.
    Runs database queries in worker threadpool to prevent event loop blocking.
    """
    supabase = _get_supabase_admin()
    if not supabase:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service unavailable."
        )

    res = await asyncio.to_thread(
        lambda: supabase.table("contract_analysis_jobs")
        .select("id, user_id, file_name, status, progress_percent, stage_message, report_id, error_message")
        .eq("id", job_id)
        .execute()
    )

    if not res.data or len(res.data) == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Analysis job not found."
        )

    job = res.data[0]
    # Enforce strict tenant isolation
    if job["user_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Analysis job not found."
        )

    result_data = None
    if job.get("status") == "completed" and job.get("report_id"):
        rep_res = await asyncio.to_thread(
            lambda: supabase.table("contract_reports")
            .select("id, overall_risk_score, summary_json, clauses_json")
            .eq("id", job["report_id"])
            .execute()
        )
        if rep_res.data and len(rep_res.data) > 0:
            result_data = rep_res.data[0]

    return ContractJobStatusResponse(
        id=job["id"],
        file_name=job["file_name"],
        status=job["status"],
        progress_percent=job.get("progress_percent", 0),
        stage_message=job.get("stage_message", "Processing..."),
        report_id=job.get("report_id"),
        error_message=job.get("error_message"),
        result=result_data
    )

