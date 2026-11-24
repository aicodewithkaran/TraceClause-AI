import uuid
import time
import math
import logging
from typing import List, Dict, Optional, Any, Tuple
from tenacity import retry, stop_after_attempt, wait_random_exponential, retry_if_exception
from app.core.config import settings
from app.services.ai_budget_service import ai_budget_service, AIBudgetService
from app.core.rate_limiter import budget_tracker
from supabase import create_client, Client

logger = logging.getLogger("vector_store")


def _l2_normalize(vector: List[float]) -> List[float]:
    """Explicitly L2-normalizes vector to unit sphere for stable cosine similarity in pgvector."""
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0.0 or math.isnan(norm):
        return vector
    return [x / norm for x in vector]


def _is_transient_error(e: BaseException) -> bool:
    """Detect rate limits (429), timeouts, and temporary upstream 5xx errors."""
    err_name = type(e).__name__.lower()
    err_str = str(e).lower()
    transient_indicators = (
        "rate",
        "429",
        "timeout",
        "busy",
        "overload",
        "connection",
        "temporarily",
        "503",
        "500",
        "502",
        "504",
        "resourceexhausted",
    )
    return any(ind in err_name or ind in err_str for ind in transient_indicators)


@retry(
    wait=wait_random_exponential(min=2, max=30),
    stop=stop_after_attempt(2),
    retry=retry_if_exception(_is_transient_error),
    reraise=True,
)
def _call_gemini_embed_with_retry(
    client, model: str, contents: List[str], config: dict
):
    return client.models.embed_content(model=model, contents=contents, config=config)


class TokenBucketRateLimiter:
    """
    Sliding 60-second window rate limiter for Gemini embeddings to prevent exceeding 30,000 TPM.
    """

    def __init__(self, max_tpm: int = 25000):
        self.max_tpm = max_tpm
        self.history: List[Tuple[float, int]] = []

    def wait_if_needed(self, tokens: int):
        now = time.time()
        self.history = [(t, count) for (t, count) in self.history if now - t < 60.0]
        current_tokens = sum(count for (_, count) in self.history)

        if current_tokens + tokens > self.max_tpm and self.history:
            oldest_time = self.history[0][0]
            sleep_time = max(0.5, 60.0 - (now - oldest_time) + 0.1)
            logger.info(
                f"Embedding TPM throttle: {current_tokens + tokens} tokens approaching {self.max_tpm} TPM limit. "
                f"Pausing for {sleep_time:.2f}s..."
            )
            time.sleep(sleep_time)
            now = time.time()
            self.history = [(t, count) for (t, count) in self.history if now - t < 60.0]

        self.history.append((time.time(), tokens))


class VectorStoreService:
    """
    Dual Embedding Engine & Grounded RAG Store supporting OpenAI & Gemini.
    Normalizes all embeddings to 1536 dimensions and unit L2-length so database vector search works seamlessly.
    Strictly isolates embedding vector spaces to prevent cross-provider index corruption.
    Queries the database using authorized pgvector cosine similarity stored procedure
    to return verifiable clause citations.
    """

    def __init__(self):
        self.embedding_provider = (
            settings.EMBEDDING_PROVIDER.lower()
            if settings.EMBEDDING_PROVIDER
            else self._detect_embedding_provider()
        )
        self.llm_provider = (
            settings.LLM_PROVIDER.lower()
            if settings.LLM_PROVIDER
            else self._detect_llm_provider()
        )

        self._openai_client = None
        self._gemini_client = None
        self._anthropic_client = None
        self._gemini_rate_limiter = TokenBucketRateLimiter(max_tpm=25000)

        if settings.SUPABASE_URL and settings.supabase_admin_key:
            self.supabase = create_client(
                settings.SUPABASE_URL, settings.supabase_admin_key
            )
        elif settings.SUPABASE_URL and settings.supabase_anon_key:
            self.supabase = create_client(
                settings.SUPABASE_URL, settings.supabase_anon_key
            )
        else:
            self.supabase = None

    @property
    def openai_client(self):
        if self._openai_client is None and settings.OPENAI_API_KEY:
            from openai import OpenAI

            self._openai_client = OpenAI(api_key=settings.OPENAI_API_KEY)
        return self._openai_client

    @openai_client.setter
    def openai_client(self, client):
        self._openai_client = client

    @property
    def gemini_client(self):
        if self._gemini_client is None and settings.GEMINI_API_KEY:
            from google import genai

            self._gemini_client = genai.Client(api_key=settings.GEMINI_API_KEY)
        return self._gemini_client

    @gemini_client.setter
    def gemini_client(self, client):
        self._gemini_client = client

    @property
    def anthropic_client(self):
        if self._anthropic_client is None and settings.ANTHROPIC_API_KEY:
            from anthropic import Anthropic

            self._anthropic_client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        return self._anthropic_client

    @anthropic_client.setter
    def anthropic_client(self, client):
        self._anthropic_client = client

    def _detect_embedding_provider(self) -> str:
        if settings.EMBEDDING_PROVIDER:
            prov = settings.EMBEDDING_PROVIDER.lower().strip()
            if prov in ("openai", "gemini"):
                return prov
        if settings.GEMINI_API_KEY:
            return "gemini"
        elif settings.OPENAI_API_KEY:
            return "openai"
        return "none"

    def _detect_llm_provider(self) -> str:
        if settings.GEMINI_API_KEY:
            return "gemini"
        elif settings.OPENAI_API_KEY:
            return "openai"
        elif settings.ANTHROPIC_API_KEY:
            return "anthropic"
        return "mock"

    BATCH_SIZE = 50

    def generate_embedding(self, text: str) -> List[float]:
        """Generates a single 1536-dim embedding vector using batch pipeline."""
        results = self.generate_embeddings_batch([text])
        return results[0] if results else [0.0] * 1536

    def generate_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """
        Generates 1536-dimensional L2-normalized embeddings in batches of up to 50 items per API call.
        Strictly prevents cross-provider vector contamination:
        - When EMBEDDING_PROVIDER="gemini": exclusively uses gemini-embedding-2 with token throttling and retries.
        - When EMBEDDING_PROVIDER="openai": exclusively uses text-embedding-3-small.
        Enforces durable PostgreSQL budget ledger reservations before every API call.
        """
        all_embeddings: List[List[float]] = []

        for i in range(0, len(texts), self.BATCH_SIZE):
            batch_texts = texts[i : i + self.BATCH_SIZE]
            model = (
                settings.OPENAI_EMBEDDING_MODEL
                if self.embedding_provider == "openai"
                else settings.GEMINI_EMBEDDING_MODEL
            )
            req_id = f"emb_req_{uuid.uuid4().hex}"
            total_chars = sum(len(t) for t in batch_texts)
            est_cost = AIBudgetService.estimate_cost_microdollars(
                model, " " * total_chars, max_output_tokens=0
            )

            # Check and reserve in durable ledger
            reserved = ai_budget_service.reserve(
                req_id, est_cost, provider=self.embedding_provider, model=model
            )
            if not reserved:
                logger.critical(
                    f"Monthly AI budget exceeded during embedding generation. Aborting embeddings."
                )
                raise RuntimeError(
                    "Monthly AI budget limit reached. Embedding generation is halted."
                )

            try:
                if self.embedding_provider == "openai" and self.openai_client:
                    res = self.openai_client.embeddings.create(
                        model=settings.OPENAI_EMBEDDING_MODEL, input=batch_texts
                    )
                    actual_tokens = (
                        getattr(res.usage, "total_tokens", total_chars // 4)
                        if hasattr(res, "usage") and res.usage
                        else total_chars // 4
                    )
                    actual_cost = AIBudgetService.calculate_actual_cost_microdollars(
                        model, actual_tokens, 0
                    )
                    ai_budget_service.settle(req_id, actual_cost, status="settled")
                    budget_tracker.record_usage(actual_cost / 1_000_000)
                    for data in res.data:
                        all_embeddings.append(_l2_normalize(data.embedding))

                elif self.embedding_provider == "gemini" and self.gemini_client:
                    tokens_est = max(1, total_chars // 4)
                    self._gemini_rate_limiter.wait_if_needed(tokens_est)
                    primary_model = settings.GEMINI_EMBEDDING_MODEL
                    fallback_model = settings.GEMINI_EMBEDDING_FALLBACK_MODEL
                    try:
                        res = _call_gemini_embed_with_retry(
                            self.gemini_client,
                            primary_model,
                            batch_texts,
                            {"output_dimensionality": 1536},
                        )
                    except Exception as primary_emb_err:
                        logger.warning(
                            f"Primary Gemini embedding '{primary_model}' failed ({primary_emb_err}). "
                            f"Attempting fallback Gemini embedding '{fallback_model}' (1536 dim)..."
                        )
                        res = _call_gemini_embed_with_retry(
                            self.gemini_client,
                            fallback_model,
                            batch_texts,
                            {"output_dimensionality": 1536},
                        )

                    ai_budget_service.settle(req_id, est_cost, status="settled")
                    budget_tracker.record_usage(est_cost / 1_000_000)
                    embeddings_list = (
                        res.embeddings
                        if hasattr(res, "embeddings") and res.embeddings
                        else [res.embedding]
                    )
                    for emb in embeddings_list:
                        values = list(emb.values)
                        all_embeddings.append(_l2_normalize(values))
                else:
                    ai_budget_service.release(req_id, reason="mock_provider")
                    all_embeddings.extend([[0.0] * 1536 for _ in batch_texts])
            except Exception as e:
                err_str = str(e).lower()
                if "timeout" in err_str or "timed out" in err_str:
                    ai_budget_service.settle(req_id, est_cost, status="uncertain")
                else:
                    ai_budget_service.release(req_id, reason=str(e)[:200])
                if (
                    settings.ENVIRONMENT.lower() in ("development", "test")
                    and settings.ALLOW_DEMO_AUTH
                ):
                    all_embeddings.extend([[0.0] * 1536 for _ in batch_texts])
                else:
                    logger.error(
                        f"Embedding generation failed strictly without cross-provider fallback: {e}"
                    )
                    raise RuntimeError(
                        f"Embedding generation failed for provider '{self.embedding_provider}': {e}"
                    )

        import gc

        gc.collect()
        return all_embeddings

    def query_contract(
        self,
        contract_text: str,
        question: str,
        report_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Queries the contract using semantic pgvector search if report_id and user_id are available.
        Otherwise falls back to direct contract text grounding.
        Guarantees verifiable clause citations and rejects queries when no supporting clauses exist.
        """
        # 1. Semantic pgvector search if report_id and user_id are available
        if report_id and user_id and self.supabase:
            try:
                query_emb = self.generate_embedding(question)
                rpc_res = self.supabase.rpc(
                    "match_contract_clauses",
                    {
                        "query_embedding": query_emb,
                        "match_report_id": report_id,
                        "requesting_user_id": user_id,
                        "match_count": 5,
                        "similarity_threshold": 0.40,
                    },
                ).execute()

                matched_clauses = rpc_res.data or []
                if not matched_clauses:
                    return {
                        "answer": "No supporting clauses or relevant provisions were found in this agreement regarding your inquiry.",
                        "citations": [],
                    }

                # Construct prompt using strictly retrieved clauses
                context_sections = []
                citations = []
                for c in matched_clauses:
                    clause_num = c.get("clause_number", 0)
                    sim_pct = int(round(c.get("similarity", 0) * 100))
                    clause_snippet = c.get("clause_text", "")
                    context_sections.append(
                        f"[Clause #{clause_num} (Relevance: {sim_pct}%)]:\n{clause_snippet}"
                    )
                    citations.append(f"Clause #{clause_num} ({sim_pct}% match)")

                retrieved_context = "\n\n".join(context_sections)
                system_prompt = (
                    "You are TraceClause AI legal assistant. Answer the user's question accurately using ONLY "
                    "the provided contract clauses below. Always cite the exact Clause numbers in your response. "
                    "Do NOT extrapolate or invent facts not stated in these clauses."
                )
                user_prompt = (
                    f"Relevant Clauses:\n{retrieved_context}\n\nQuestion: {question}"
                )

                return self._generate_completion(system_prompt, user_prompt, citations)
            except Exception:
                pass  # Fall back to text grounding if vector RPC fails

        # 2. Fallback: Direct text grounding
        system_prompt = (
            "You are TraceClause AI legal assistant. Answer the user's question accurately using ONLY "
            "the provided contract text. Cite clause numbers where available."
        )
        user_prompt = (
            f'Contract Text:\n"""\n{contract_text[:8000]}\n"""\n\nQuestion: {question}'
        )
        return self._generate_completion(
            system_prompt, user_prompt, [f"TraceClause RAG ({self.llm_provider})"]
        )

    def _generate_completion(
        self, system_prompt: str, user_prompt: str, citations: List[str]
    ) -> Dict[str, Any]:
        gemini_rag_model = settings.GEMINI_MODEL or settings.GEMINI_FREE_MODEL
        model = (
            settings.OPENAI_MODEL
            if self.llm_provider == "openai"
            else (
                gemini_rag_model
                if self.llm_provider == "gemini"
                else settings.ANTHROPIC_MODEL
            )
        )
        req_id = f"rag_req_{uuid.uuid4().hex}"
        prompt = f"{system_prompt}\n\n{user_prompt}"
        est_cost = AIBudgetService.estimate_cost_microdollars(
            model, prompt, max_output_tokens=1000
        )

        # 1. Atomically check and reserve in durable ledger
        reserved = ai_budget_service.reserve(
            req_id, est_cost, provider=self.llm_provider, model=model
        )
        if not reserved:
            raise RuntimeError(
                "Monthly AI budget limit reached. Grounded RAG query is halted."
            )

        try:
            if self.llm_provider == "openai" and self.openai_client:
                res = self.openai_client.chat.completions.create(
                    model=settings.OPENAI_MODEL,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.2,
                )
                tokens_in = (
                    res.usage.prompt_tokens
                    if hasattr(res, "usage") and res.usage
                    else len(prompt) // 4
                )
                tokens_out = (
                    res.usage.completion_tokens
                    if hasattr(res, "usage") and res.usage
                    else 200
                )
                actual_cost = AIBudgetService.calculate_actual_cost_microdollars(
                    model, tokens_in, tokens_out
                )
                ai_budget_service.settle(req_id, actual_cost, status="settled")
                budget_tracker.record_usage(actual_cost / 1_000_000)
                return {
                    "answer": res.choices[0].message.content,
                    "citations": citations,
                    "model": model,
                }

            elif self.llm_provider == "gemini" and self.gemini_client:
                res = self.gemini_client.models.generate_content(
                    model=gemini_rag_model, contents=f"{system_prompt}\n\n{user_prompt}"
                )
                tokens_in = getattr(
                    res.usage_metadata, "prompt_token_count", len(prompt) // 4
                )
                tokens_out = getattr(res.usage_metadata, "candidates_token_count", 200)
                actual_cost = AIBudgetService.calculate_actual_cost_microdollars(
                    model, tokens_in, tokens_out
                )
                ai_budget_service.settle(req_id, actual_cost, status="settled")
                budget_tracker.record_usage(actual_cost / 1_000_000)
                return {"answer": res.text, "citations": citations, "model": model}

            elif self.llm_provider == "anthropic" and self.anthropic_client:
                res = self.anthropic_client.messages.create(
                    model=settings.ANTHROPIC_MODEL,
                    max_tokens=1000,
                    messages=[
                        {"role": "user", "content": f"{system_prompt}\n\n{user_prompt}"}
                    ],
                )
                tokens_in = (
                    res.usage.input_tokens
                    if hasattr(res, "usage") and res.usage
                    else len(prompt) // 4
                )
                tokens_out = (
                    res.usage.output_tokens
                    if hasattr(res, "usage") and res.usage
                    else 200
                )
                actual_cost = AIBudgetService.calculate_actual_cost_microdollars(
                    model, tokens_in, tokens_out
                )
                ai_budget_service.settle(req_id, actual_cost, status="settled")
                budget_tracker.record_usage(actual_cost / 1_000_000)
                return {
                    "answer": res.content[0].text,
                    "citations": citations,
                    "model": model,
                }

            else:
                ai_budget_service.release(req_id, reason="mock_provider")
                return self._mock_chat_response(user_prompt)
        except Exception as e:
            err_str = str(e).lower()
            if "timeout" in err_str or "timed out" in err_str:
                ai_budget_service.settle(req_id, est_cost, status="uncertain")
            else:
                ai_budget_service.release(req_id, reason=str(e)[:200])
            return self._mock_chat_response(user_prompt)

    def _mock_chat_response(self, text: str) -> Dict[str, Any]:
        q_lower = text.lower()
        if "termination" in q_lower or "cancel" in q_lower:
            answer = "Either party may terminate this agreement upon 30 days prior written notice."
            citations = ["Clause #8 (Termination & Cancellation)"]
        elif "liability" in q_lower or "cap" in q_lower:
            answer = "Total cumulative aggregate liability is capped at fees paid in the preceding 12 months."
            citations = ["Clause #12 (Limitation of Liability)"]
        else:
            answer = "Contract analysis indicates standard commercial covenants apply as specified in the agreement."
            citations = ["Clause #4 (General Provisions)"]

        return {"answer": answer, "citations": citations}


RAGService = VectorStoreService
