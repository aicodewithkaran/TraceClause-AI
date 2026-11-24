import io
import fitz
import pytest
from app.core.security import get_current_user, AuthenticatedUser
from app.main import app
from app.core.config import settings

def create_sample_pdf_bytes() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), "1. Term: This agreement shall commence on the Effective Date and remain in effect for two years.")
    pdf_bytes = doc.write()
    doc.close()
    return pdf_bytes

def test_cors_preflight_for_localhost_origins(client):
    """Assert OPTIONS preflight succeeds from localhost, 127.0.0.1, and arbitrary local dev ports."""
    origins_to_test = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:8000"
    ]

    for origin in origins_to_test:
        res = client.options(
            "/api/v1/documents/upload",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type"
            }
        )
        assert res.status_code == 200, f"CORS preflight failed for {origin}"
        assert res.headers.get("access-control-allow-origin") == origin, f"Missing allow-origin for {origin}"

def test_document_upload_success_on_localhost(client):
    """Assert valid PDF contract upload parses successfully and returns DocumentExtractResponse."""
    mock_user = AuthenticatedUser(id="user-local-test", email="user@localhost")
    app.dependency_overrides[get_current_user] = lambda: mock_user

    try:
        pdf_bytes = create_sample_pdf_bytes()
        files = {"file": ("commercial_lease.pdf", pdf_bytes, "application/pdf")}
        res = client.post(
            "/api/v1/documents/upload",
            files=files,
            headers={"Origin": "http://localhost:3000", "Authorization": "Bearer dev-token"}
        )
        assert res.status_code == 200
        data = res.json()
        assert data["filename"] == "commercial_lease.pdf"
        assert "Term: This agreement shall commence" in data["extracted_text"]
        assert data["clause_count"] >= 1
        assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        app.dependency_overrides.pop(get_current_user, None)

def test_job_submit_success_with_worker_wake(client, monkeypatch):
    """Assert job submit returns queued status and wakes in-process worker daemon."""
    mock_user = AuthenticatedUser(id="user-local-test", email="user@localhost")
    app.dependency_overrides[get_current_user] = lambda: mock_user

    wake_notified = []
    from app import worker_daemon
    monkeypatch.setattr(worker_daemon, "notify_worker_new_job", lambda: wake_notified.append(True))

    class MockTableQuery:
        def __init__(self, table_name):
            self.table_name = table_name

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def in_(self, *args, **kwargs):
            return self

        def insert(self, payload):
            self.payload = payload
            return self

        def delete(self):
            return self

        def execute(self):
            class Res:
                pass
            res = Res()
            if self.table_name == "contract_analysis_jobs":
                res.data = [{"id": "job-local-999"}]
            elif self.table_name == "staged_job_payloads":
                res.data = [{"job_id": "job-local-999"}]
            else:
                res.data = []
            return res

    class MockSupabase:
        def table(self, name):
            return MockTableQuery(name)

    from app.services.quota_service import QuotaService
    monkeypatch.setattr(QuotaService, "reserve_quota", lambda uid, aid: {
        "quota_used": 1,
        "limit": 3,
        "tier": "free",
        "remaining": 2
    })

    from app.api.v1.endpoints import jobs as jobs_endpoint
    monkeypatch.setattr(jobs_endpoint, "_get_supabase_admin", lambda: MockSupabase())

    try:
        res = client.post(
            "/api/v1/jobs/submit",
            json={
                "file_name": "contract.pdf",
                "extracted_text": "Sample contract clause text",
                "retain_audit": True
            },
            headers={"Origin": "http://localhost:3000", "Authorization": "Bearer dev-token"}
        )
        assert res.status_code == 200
        data = res.json()
        assert data["job_id"] == "job-local-999"
        assert data["status"] == "queued"
        assert len(wake_notified) == 1
        assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        app.dependency_overrides.pop(get_current_user, None)

