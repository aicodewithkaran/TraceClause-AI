import os
import json
from pydantic_settings import BaseSettings, SettingsConfigDict, NoDecode
from pydantic import field_validator
from typing import Annotated, List, Optional, Union

class Settings(BaseSettings):
    PROJECT_NAME: str = "TraceClause AI"
    VERSION: str = "2.0.0"
    API_V1_STR: str = "/api/v1"
    
    # Environment Control: "production", "staging", "development", or "test"
    ENVIRONMENT: str = "production"
    
    # Strict Development-Only Demo Mode (Must be False in production)
    ALLOW_DEMO_AUTH: bool = False
    
    # Emergency Kill Switches (Operational Circuit Breakers)
    AI_PROCESSING_ENABLED: bool = True
    UPLOADS_ENABLED: bool = True
    
    # Synchronous Analysis Gating: strictly disabled in production to enforce asynchronous queue
    ALLOW_SYNCHRONOUS_ANALYSIS: bool = False
    
    # Worker Concurrency Setting: 1-2 concurrent jobs for controlled Beta phase
    WORKER_CONCURRENCY: int = 2
    
    # Rate Limiting & Abuse Protection
    REDIS_URL: Optional[str] = None
    TRUSTED_PROXIES: Annotated[List[str], NoDecode] = ["127.0.0.1", "::1"]
    MAX_REQUESTS_PER_MINUTE_PER_IP: int = 60
    MAX_UPLOADS_PER_MINUTE_PER_USER: int = 5
    MAX_AUDIT_SUBMISSIONS_PER_MINUTE_PER_USER: int = 10
    MAX_RAG_QUERIES_PER_MINUTE_PER_USER: int = 20
    MAX_CONCURRENT_ACTIVE_JOBS_PER_USER: int = 2
    FAIL_CLOSED_ON_REDIS_ERROR: bool = True
    ENABLE_RATE_LIMITER_IN_TEST: bool = False
    MONTHLY_AI_BUDGET_HARD_LIMIT_USD: float = 250.0

    @field_validator("TRUSTED_PROXIES", mode="before")
    @classmethod
    def assemble_trusted_proxies(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return ["127.0.0.1", "::1"]
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        return ["127.0.0.1", "::1"]
    
    # Core Secret Key (Must be at least 32 chars in production)
    SECRET_KEY: str = ""
    ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return ["http://localhost:3000", "http://127.0.0.1:3000"]
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        return ["http://localhost:3000", "http://127.0.0.1:3000"]
    
    # Provider Selection: "openai", "gemini", or "anthropic" (Auto-detected if blank)
    LLM_PROVIDER: Optional[str] = ""
    
    # API Keys for all 3 supported providers
    OPENAI_API_KEY: Optional[str] = ""
    GEMINI_API_KEY: Optional[str] = ""
    ANTHROPIC_API_KEY: Optional[str] = ""
    
    # Default LLM model names & Gemini Tier-Based Routing & Fallbacks
    OPENAI_MODEL: str = "gpt-4o"
    GEMINI_FREE_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_FREE_FALLBACK_MODEL: str = "gemini-3-flash-preview"
    GEMINI_PAID_MODEL: str = "gemini-3.6-flash"
    GEMINI_PAID_FALLBACK_MODEL: str = "gemini-3.1-flash-lite"
    GEMINI_MODEL: Optional[str] = None  # Optional explicit override for testing or manual pinning
    ANTHROPIC_MODEL: str = "claude-3-5-sonnet-20240620"
    
    # Embedding Engine Options (Pure Gemini 1536-dimensional L2-normalized embeddings)
    EMBEDDING_PROVIDER: Optional[str] = "gemini"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-2"
    GEMINI_EMBEDDING_FALLBACK_MODEL: str = "gemini-embedding-001"

    # Supabase Database & Auth Keys
    SUPABASE_URL: Optional[str] = ""
    SUPABASE_KEY: Optional[str] = ""
    SUPABASE_PUBLISHABLE_KEY: Optional[str] = ""
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = ""
    SUPABASE_SECRET_KEY: Optional[str] = ""
    SUPABASE_JWKS_URL: Optional[str] = ""

    @property
    def supabase_anon_key(self) -> str:
        return self.SUPABASE_KEY or self.SUPABASE_PUBLISHABLE_KEY or ""

    @property
    def supabase_admin_key(self) -> str:
        return self.SUPABASE_SERVICE_ROLE_KEY or self.SUPABASE_SECRET_KEY or ""
    
    # Razorpay Payment Gateway & Webhook (Stripe removed)
    RAZORPAY_KEY_ID: Optional[str] = ""
    RAZORPAY_KEY_SECRET: Optional[str] = ""
    RAZORPAY_WEBHOOK_SECRET: Optional[str] = ""
    RAZORPAY_SOLO_LINK: Optional[str] = "https://razorpay.com"
    RAZORPAY_TEAM_LINK: Optional[str] = "https://razorpay.com"

    # Worker Process Architecture & Serverless Sleep Management
    RUN_WORKER_IN_PROCESS: bool = True
    WORKER_IDLE_SLEEP_MINUTES: int = 15
    WORKER_IDLE_POLL_SECONDS: int = 300

    # Document Upload Hardening Limits
    MAX_UPLOAD_SIZE_MB: int = 15
    MAX_PAGE_COUNT: int = 100
    MAX_ZIP_ENTRIES: int = 500
    MAX_DECOMPRESSED_SIZE_MB: int = 50
    MAX_COMPRESSION_RATIO: float = 20.0
    PARSER_TIMEOUT_SECONDS: int = 15

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore"
    )

    def validate_security_configuration(self):
        """
        Enforce strict fail-safe security assertions at application startup.
        Prevents starting with weak secrets, missing keys, or demo authentication enabled in production.
        """
        env = self.ENVIRONMENT.lower()
        if env not in ("production", "staging", "development", "test"):
            raise RuntimeError(f"FATAL: Unrecognized ENVIRONMENT '{self.ENVIRONMENT}'. Must be 'production', 'staging', 'development', or 'test'.")

        if env in ("production", "staging"):
            # 1. Assert demo authentication is completely disabled
            if self.ALLOW_DEMO_AUTH:
                raise RuntimeError("FATAL SECURITY MISCONFIGURATION: ALLOW_DEMO_AUTH cannot be True in production or staging.")

            # 2. Assert SECRET_KEY is set and strong
            if not self.SECRET_KEY or self.SECRET_KEY in ("supersecretkey", "secret", "changeme", "default") or len(self.SECRET_KEY) < 32:
                raise RuntimeError("FATAL SECURITY MISCONFIGURATION: SECRET_KEY must be a cryptographically secure key of at least 32 characters in production.")

            # 3. Assert Supabase keys are configured
            if not self.SUPABASE_URL or not self.supabase_anon_key:
                raise RuntimeError("FATAL SECURITY MISCONFIGURATION: SUPABASE_URL and SUPABASE_KEY / SUPABASE_PUBLISHABLE_KEY must be configured in production.")
            
            if not self.supabase_admin_key:
                raise RuntimeError("FATAL SECURITY MISCONFIGURATION: SUPABASE_SERVICE_ROLE_KEY / SUPABASE_SECRET_KEY is required for server-side operations in production.")

            # 4. Assert at least one LLM API key is present
            if not (self.OPENAI_API_KEY or self.GEMINI_API_KEY or self.ANTHROPIC_API_KEY):
                raise RuntimeError("FATAL SECURITY MISCONFIGURATION: At least one AI provider API key (OPENAI_API_KEY, GEMINI_API_KEY, or ANTHROPIC_API_KEY) must be set.")

    def validate_worker_configuration(self):
        """
        Validate environment variables for the dedicated background worker.
        Worker requires database access and at least one LLM provider configured.
        """
        env = self.ENVIRONMENT.lower()
        if env not in ("production", "staging", "development", "test"):
            raise RuntimeError(f"FATAL: Unrecognized ENVIRONMENT '{self.ENVIRONMENT}'.")

        if env in ("production", "staging"):
            if not self.SUPABASE_URL or not self.supabase_admin_key:
                raise RuntimeError("FATAL WORKER MISCONFIGURATION: SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for background worker operation.")
            if not (self.OPENAI_API_KEY or self.GEMINI_API_KEY or self.ANTHROPIC_API_KEY):
                raise RuntimeError("FATAL WORKER MISCONFIGURATION: At least one AI provider API key must be configured for the background worker.")

settings = Settings()
