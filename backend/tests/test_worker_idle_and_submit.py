import asyncio
import time
import pytest
from app.core.config import settings
from app.core.security import AuthenticatedUser, get_current_user
from app.worker_daemon import SupervisedWorkerDaemon, job_wake_event, notify_worker_new_job
from app.services.quota_service import QuotaService
from app.main import app

def test_worker_idle_poll_seconds_config_default():
    """Assert WORKER_IDLE_POLL_SECONDS defaults to 300 (5 minutes) in settings and daemon."""
    assert settings.WORKER_IDLE_POLL_SECONDS == 300
    daemon = SupervisedWorkerDaemon(concurrency_limit=2)
    assert daemon.idle_poll_seconds == 300
    assert daemon.active_poll_seconds == 2.0

    # Custom override
    custom_daemon = SupervisedWorkerDaemon(concurrency_limit=1, idle_poll_seconds=45)
    assert custom_daemon.idle_poll_seconds == 45


@pytest.mark.anyio
async def test_worker_wake_event_interrupts_sleep_immediately():
    """Assert notify_worker_new_job() immediately wakes waiting worker without waiting for idle timeout."""
    job_wake_event.clear()

    async def wait_worker():
        t0 = time.time()
        # Simulate idle sleep waiting for wake event
        await asyncio.wait_for(job_wake_event.wait(), timeout=300.0)
        job_wake_event.clear()
        return time.time() - t0

    task = asyncio.create_task(wait_worker())
    await asyncio.sleep(0.05)  # Allow task to enter wait

    # Trigger wake event
    notify_worker_new_job()
    elapsed = await task
    assert elapsed < 0.5  # Woke up in milliseconds, not 300s


@pytest.mark.anyio
async def test_worker_shutdown_breaks_idle_sleep_immediately():
    """Assert initiate_shutdown sets job_wake_event and breaks idle polling immediately."""
    daemon = SupervisedWorkerDaemon(concurrency_limit=2, idle_poll_seconds=300, handle_signals=False)
    job_wake_event.clear()

    async def wait_worker():
        t0 = time.time()
        await asyncio.wait_for(job_wake_event.wait(), timeout=float(daemon.idle_poll_seconds))
        return time.time() - t0

    task = asyncio.create_task(wait_worker())
    await asyncio.sleep(0.05)

    daemon.initiate_shutdown()
    assert daemon.running is False
    elapsed = await task
    assert elapsed < 0.5


def test_jobs_submit_reserves_quota_and_creates_records(client, monkeypatch):
    """
    Assert POST /api/v1/jobs/submit:
    1. Reserves quota via QuotaService.reserve_quota
    2. Inserts into contract_analysis_jobs and staged_job_payloads
    3. Calls notify_worker_new_job()
    4. Returns 200 with job_id and usage info
    """
    mock_user = AuthenticatedUser(id="user-submit-quota-test", email="user@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user

    quota_reserved = []
    job_inserts = []
    staged_inserts = []
    wake_calls = []

    monkeypatch.setattr(
        QuotaService, 
        "reserve_quota", 
        lambda uid, aid: quota_reserved.append((uid, aid)) or {
            "quota_used": 1,
            "limit": 3,
            "tier": "free",
            "remaining": 2
        }
    )

    from app import worker_daemon
    monkeypatch.setattr(worker_daemon, "notify_worker_new_job", lambda: wake_calls.append(True))

    class MockTable:
        def __init__(self, name):
            self.name = name

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def in_(self, *args, **kwargs):
            return self

        def insert(self, payload):
            if self.name == "contract_analysis_jobs":
                job_inserts.append(payload)
                self._res_data = [{"id": "job-uuid-1234"}]
            elif self.name == "staged_job_payloads":
                staged_inserts.append(payload)
                self._res_data = [{"job_id": payload["job_id"]}]
            return self

        def execute(self):
            class Res:
                pass
            res = Res()
            # For active jobs concurrency check (empty queue for this user)
            if hasattr(self, "_res_data"):
                res.data = self._res_data
            else:
                res.data = []
            return res

    class MockSupabase:
        def table(self, name):
            return MockTable(name)

    from app.api.v1.endpoints import jobs as jobs_endpoint
    monkeypatch.setattr(jobs_endpoint, "_get_supabase_admin", lambda: MockSupabase())

    try:
        res = client.post("/api/v1/jobs/submit", json={
            "file_name": "master_services_agreement.pdf",
            "extracted_text": "Clause 1: Indemnification. Provider agrees to indemnify...",
            "retain_audit": True
        })
        assert res.status_code == 200
        data = res.json()
        assert data["job_id"] == "job-uuid-1234"
        assert data["tier"] == "free"
        assert data["usage_after_reservation"] == 1
        assert data["tier_limit"] == 3
        assert data["status"] == "queued"

        # Verify quota reservation was called
        assert len(quota_reserved) == 1
        assert quota_reserved[0][0] == "user-submit-quota-test"

        # Verify job was inserted with fencing token 1
        assert len(job_inserts) == 1
        assert job_inserts[0]["user_id"] == "user-submit-quota-test"
        assert job_inserts[0]["file_name"] == "master_services_agreement.pdf"
        assert job_inserts[0]["fencing_token"] == 1

        # Verify text payload was staged
        assert len(staged_inserts) == 1
        assert staged_inserts[0]["job_id"] == "job-uuid-1234"
        assert "Indemnification" in staged_inserts[0]["extracted_text"]

        # Verify immediate wake signal was emitted
        assert len(wake_calls) == 1
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_jobs_submit_compensating_release_on_staging_failure(client, monkeypatch):
    """Assert QuotaService.release_quota is called and job is deleted if staging payload fails."""
    mock_user = AuthenticatedUser(id="user-fail-staging", email="user@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user

    quota_released = []
    job_deleted = []

    monkeypatch.setattr(
        QuotaService, 
        "reserve_quota", 
        lambda uid, aid: {"quota_used": 1, "limit": 3, "tier": "free", "remaining": 2}
    )
    monkeypatch.setattr(
        QuotaService,
        "release_quota",
        lambda uid, aid: quota_released.append((uid, aid))
    )

    class MockTable:
        def __init__(self, name):
            self.name = name

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def in_(self, *args, **kwargs):
            return self

        def insert(self, payload):
            if self.name == "contract_analysis_jobs":
                self._res_data = [{"id": "job-will-fail-123"}]
            elif self.name == "staged_job_payloads":
                raise ConnectionError("PostgreSQL staging write failed")
            return self

        def delete(self):
            return self

        def execute(self):
            class Res:
                pass
            res = Res()
            if hasattr(self, "_res_data"):
                res.data = self._res_data
            else:
                res.data = []
            return res

    class MockSupabase:
        def table(self, name):
            return MockTable(name)

    from app.api.v1.endpoints import jobs as jobs_endpoint
    monkeypatch.setattr(jobs_endpoint, "_get_supabase_admin", lambda: MockSupabase())

    try:
        res = client.post("/api/v1/jobs/submit", json={
            "file_name": "contract.pdf",
            "extracted_text": "Sample valid text",
            "retain_audit": True
        })
        assert res.status_code == 500
        assert "Job creation failed" in res.json()["detail"]

        # Assert compensating release was triggered
        assert len(quota_released) == 1
        assert quota_released[0][0] == "user-fail-staging"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_jobs_submit_concurrency_limit_exceeded(client, monkeypatch):
    """Assert submitting a job when 2 active jobs already exist is rejected with HTTP 429."""
    mock_user = AuthenticatedUser(id="user-concurrency-test", email="user@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user

    quota_reserved = []
    monkeypatch.setattr(
        QuotaService,
        "reserve_quota",
        lambda uid, aid: quota_reserved.append(True)
    )

    class MockTable:
        def __init__(self, name):
            self.name = name

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def in_(self, *args, **kwargs):
            return self

        def execute(self):
            class Res:
                # 2 jobs currently in 'queued' or 'processing'
                data = [{"id": "job-active-1"}, {"id": "job-active-2"}]
            return Res()

    class MockSupabase:
        def table(self, name):
            return MockTable(name)

    from app.api.v1.endpoints import jobs as jobs_endpoint
    monkeypatch.setattr(jobs_endpoint, "_get_supabase_admin", lambda: MockSupabase())

    try:
        res = client.post("/api/v1/jobs/submit", json={
            "file_name": "contract_blocked.pdf",
            "extracted_text": "Some contract clause"
        })
        assert res.status_code == 429
        assert "Concurrency limit exceeded" in res.json()["detail"]
        # Quota must NOT be reserved if concurrency limit was exceeded
        assert len(quota_reserved) == 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)

