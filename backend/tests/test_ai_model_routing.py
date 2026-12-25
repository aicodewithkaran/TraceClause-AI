import math
import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone, timedelta
from app.core.config import settings
from app.services.llm_analyzer import LLMAnalyzer
from app.services.vector_store import VectorStoreService, _l2_normalize, TokenBucketRateLimiter
from app.services.job_worker import JobWorker
from app.schemas.contract import ClauseAnalysis

def test_l2_normalization_math():
    """Verify that _l2_normalize produces unit vectors and handles zero vectors safely."""
    # Test arbitrary vector
    vec = [3.0, 4.0]
    normed = _l2_normalize(vec)
    assert math.isclose(normed[0], 0.6, rel_tol=1e-5)
    assert math.isclose(normed[1], 0.8, rel_tol=1e-5)
    assert math.isclose(math.sqrt(sum(x * x for x in normed)), 1.0, rel_tol=1e-5)

    # Test 1536-dimensional mock vector
    dim_1536 = [0.5] * 1536
    normed_1536 = _l2_normalize(dim_1536)
    assert len(normed_1536) == 1536
    length = math.sqrt(sum(x * x for x in normed_1536))
    assert math.isclose(length, 1.0, rel_tol=1e-5)

    # Test zero vector safely preserved without ZeroDivisionError
    zero_vec = [0.0] * 10
    assert _l2_normalize(zero_vec) == zero_vec


def test_gemini_tier_model_selection(monkeypatch):
    """Assert free tier routes to gemini-3.5-flash-lite and paid tiers route to gemini-3.6-flash."""
    analyzer = LLMAnalyzer()
    analyzer.provider = "gemini"
    analyzer.gemini_client = MagicMock()
    monkeypatch.setattr(settings, "GEMINI_MODEL", None)

    models_called = []

    def mock_review_batch(batch, model=None):
        models_called.append(model)
        return [
            ClauseAnalysis(
                clause_number=c["clause_number"],
                clause_name=c["clause_name"],
                original_text=c["text"],
                risk_level="Low",
                risk_explanation="Safe",
                suggested_counter_language="None",
                category="General"
            )
            for c in batch
        ]

    monkeypatch.setattr(analyzer, "_review_batch_gemini", mock_review_batch)
    dummy_clauses = [{"clause_number": 1, "clause_name": "Term", "text": "This is a 1-year contract."}]

    # 1. Free tier
    analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="free")
    assert models_called[-1] == settings.GEMINI_FREE_MODEL
    assert models_called[-1] == "gemini-3.5-flash-lite"

    # 2. Solo tier
    analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="solo")
    assert models_called[-1] == settings.GEMINI_PAID_MODEL
    assert models_called[-1] == "gemini-3.6-flash"

    # 3. Team tier
    analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="team")
    assert models_called[-1] == settings.GEMINI_PAID_MODEL
    assert models_called[-1] == "gemini-3.6-flash"

    # 4. Explicit override in settings
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-custom-override")
    analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="free")
    assert models_called[-1] == "gemini-custom-override"


def test_gemini_free_tier_fallback_to_flash_preview(monkeypatch):
    """Assert free tier falls back to gemini-3-flash-preview when gemini-3.5-flash-lite fails."""
    analyzer = LLMAnalyzer()
    analyzer.provider = "gemini"
    analyzer.gemini_client = MagicMock()
    monkeypatch.setattr(settings, "GEMINI_MODEL", None)

    models_attempted = []

    def mock_review_batch(batch, model=None):
        models_attempted.append(model)
        if model == settings.GEMINI_FREE_MODEL:
            raise RuntimeError("gemini-3.5-flash-lite overloaded")
        return [
            ClauseAnalysis(
                clause_number=c["clause_number"],
                clause_name=c["clause_name"],
                original_text=c["text"],
                risk_level="Low",
                risk_explanation="Reviewed via fallback",
                suggested_counter_language="None",
                category="General"
            )
            for c in batch
        ]

    monkeypatch.setattr(analyzer, "_review_batch_gemini", mock_review_batch)
    dummy_clauses = [{"clause_number": 1, "clause_name": "Term", "text": "This is a 1-year contract."}]

    res = analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="free")
    assert models_attempted == [settings.GEMINI_FREE_MODEL, settings.GEMINI_FREE_FALLBACK_MODEL]
    assert models_attempted[1] == "gemini-3-flash-preview"
    assert res.clauses[0].risk_explanation == "Reviewed via fallback"


def test_gemini_paid_tier_fallback_to_flash_lite(monkeypatch):
    """Assert paid tier falls back to gemini-3.1-flash-lite when gemini-3.6-flash fails."""
    analyzer = LLMAnalyzer()
    analyzer.provider = "gemini"
    analyzer.gemini_client = MagicMock()
    monkeypatch.setattr(settings, "GEMINI_MODEL", None)

    models_attempted = []

    def mock_review_batch(batch, model=None):
        models_attempted.append(model)
        if model == settings.GEMINI_PAID_MODEL:
            raise RuntimeError("gemini-3.6-flash 503 error")
        return [
            ClauseAnalysis(
                clause_number=c["clause_number"],
                clause_name=c["clause_name"],
                original_text=c["text"],
                risk_level="Medium",
                risk_explanation="Reviewed via paid fallback",
                suggested_counter_language="Counter text",
                category="Liability"
            )
            for c in batch
        ]

    monkeypatch.setattr(analyzer, "_review_batch_gemini", mock_review_batch)
    dummy_clauses = [{"clause_number": 1, "clause_name": "Liability", "text": "Full liability."}]

    res = analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="solo")
    assert models_attempted == [settings.GEMINI_PAID_MODEL, settings.GEMINI_PAID_FALLBACK_MODEL]
    assert models_attempted[1] == "gemini-3.1-flash-lite"
    assert res.clauses[0].risk_level == "Medium"


def test_pure_gemini_no_openai_or_anthropic_fallback(monkeypatch):
    """Assert that when both Gemini primary and fallback fail, it raises without calling OpenAI or Anthropic."""
    analyzer = LLMAnalyzer()
    analyzer.provider = "gemini"
    analyzer.gemini_client = MagicMock()
    monkeypatch.setattr(settings, "GEMINI_MODEL", None)

    def always_failing_gemini(batch, model=None):
        raise RuntimeError(f"Gemini {model} down")

    monkeypatch.setattr(analyzer, "_review_batch_gemini", always_failing_gemini)
    
    mock_openai = MagicMock()
    mock_anthropic = MagicMock()
    monkeypatch.setattr(analyzer, "_review_batch_openai", mock_openai)
    monkeypatch.setattr(analyzer, "_review_batch_anthropic", mock_anthropic)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-proj-test")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test")

    dummy_clauses = [{"clause_number": 1, "clause_name": "Term", "text": "Contract text."}]
    with pytest.raises(RuntimeError) as exc_info:
        analyzer.analyze_clauses("doc.pdf", "contract text", dummy_clauses, tier="free")

    assert "Gemini analysis failed on primary" in str(exc_info.value)
    mock_openai.assert_not_called()
    mock_anthropic.assert_not_called()


def test_gemini_embedding_fallback_to_gemini_embedding_001(monkeypatch):
    """Assert gemini-embedding-2 falls back to gemini-embedding-001 (both 1536-dim L2-normalized)."""
    service = VectorStoreService()
    service.embedding_provider = "gemini"

    mock_gemini = MagicMock()
    models_called = []

    class MockEmbedding:
        values = [3.0] * 1536
    class MockResponse:
        embeddings = [MockEmbedding()]

    def mock_embed(client, model, contents, config):
        models_called.append(model)
        assert config.get("output_dimensionality") == 1536
        if model == settings.GEMINI_EMBEDDING_MODEL:
            raise RuntimeError("gemini-embedding-2 rate limited")
        return MockResponse()

    monkeypatch.setattr("app.services.vector_store._call_gemini_embed_with_retry", mock_embed)
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.reserve", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.settle", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.release", lambda *a, **kw: True)
    service.gemini_client = mock_gemini
    monkeypatch.setattr(service._gemini_rate_limiter, "wait_if_needed", lambda tokens: None)

    embeddings = service.generate_embeddings_batch(["Sample legal text"])
    assert len(embeddings) == 1
    assert len(embeddings[0]) == 1536

    # Verify fallback model was called
    assert models_called == [settings.GEMINI_EMBEDDING_MODEL, settings.GEMINI_EMBEDDING_FALLBACK_MODEL]
    assert models_called[1] == "gemini-embedding-001"

    # Verify L2 normalization
    norm = math.sqrt(sum(x * x for x in embeddings[0]))
    assert math.isclose(norm, 1.0, rel_tol=1e-5)


def test_rag_interactive_chat_routes_to_gemini_free_model(monkeypatch):
    """Assert interactive RAG grounded chat defaults to GEMINI_FREE_MODEL."""
    service = VectorStoreService()
    service.llm_provider = "gemini"
    mock_gemini = MagicMock()
    
    generated_models = []
    class MockContent:
        text = "This is a grounded answer."
        usage_metadata = MagicMock(prompt_token_count=100, candidates_token_count=50)

    def mock_generate_content(*args, **kwargs):
        generated_models.append(kwargs.get("model"))
        return MockContent()

    mock_gemini.models.generate_content = mock_generate_content
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.reserve", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.settle", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.vector_store.ai_budget_service.release", lambda *a, **kw: True)
    service.gemini_client = mock_gemini

    monkeypatch.setattr(settings, "GEMINI_MODEL", None)
    monkeypatch.setattr(settings, "GEMINI_FREE_MODEL", "gemini-3.5-flash-lite")

    res = service._generate_completion("System prompt", "User query", ["Doc 1"])
    assert res["model"] == "gemini-3.5-flash-lite"
    assert generated_models[-1] == "gemini-3.5-flash-lite"


def test_token_bucket_rate_limiter():
    """Verify TokenBucketRateLimiter tracks token usage within sliding window."""
    limiter = TokenBucketRateLimiter(max_tpm=1000)
    limiter.wait_if_needed(500)
    assert len(limiter.history) == 1
    assert limiter.history[0][1] == 500


def test_job_worker_tier_resolution():
    """Assert JobWorker._resolve_user_tier correctly resolves free vs active paid vs expired."""
    worker = JobWorker(worker_id="test_worker_1")
    
    mock_supabase = MagicMock()
    worker.supabase = mock_supabase

    # Case 1: Active Solo subscription
    future_date = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"subscription_tier": "solo", "subscription_expires_at": future_date}]
    )
    tier = worker._resolve_user_tier("user-solo-123")
    assert tier == "solo"

    # Case 2: Expired Team subscription -> falls back to "free"
    past_date = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"subscription_tier": "team", "subscription_expires_at": past_date}]
    )
    tier_expired = worker._resolve_user_tier("user-team-expired")
    assert tier_expired == "free"

    # Case 3: Free tier user
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"subscription_tier": "free", "subscription_expires_at": None}]
    )
    tier_free = worker._resolve_user_tier("user-free-123")
    assert tier_free == "free"
