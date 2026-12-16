"""
Configuration management for MedNexus-AI backend.

Loads configuration from environment variables (and an optional ``.env`` file).
Production deployments fail fast on unsafe configuration instead of starting
with weak defaults.
"""

import os as _os
from typing import List

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Secrets that must never be used outside local development/testing.
_INSECURE_SECRET_MARKERS = (
    "change-me",
    "changeme",
    "your-secret",
    "your_secret",
    "secret-key",
    "dev-secret",
    "development",
    "example",
    "password",
)

MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "MedNexus-AI"
    APP_VERSION: str = "1.0.0"
    ENVIRONMENT: str = "development"  # development | test | staging | production
    DEBUG: bool = False

    # Server
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Database
    DATABASE_URL: str
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    # Create tables on startup. Convenient in development; production should
    # use `alembic upgrade head` instead (set to false).
    AUTO_CREATE_TABLES: bool = True

    # JWT
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Security
    BCRYPT_ROUNDS: int = 12
    ALLOWED_ORIGINS: str = "http://localhost:3000"
    # Comma separated Host header allow-list (enforced in production).
    ALLOWED_HOSTS: str = "*"

    # Email (password reset + email verification). With SMTP_HOST unset, emails
    # are not sent; in development the message (including its link) is logged.
    FRONTEND_URL: str = "http://localhost:3000"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "MedNexus <no-reply@localhost>"
    SMTP_STARTTLS: bool = True
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30
    EMAIL_VERIFY_EXPIRE_HOURS: int = 24

    # Rate Limiting (slowapi syntax, e.g. "10/minute")
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_DEFAULT: str = "120/minute"
    RATE_LIMIT_LOGIN: str = "10/minute"
    RATE_LIMIT_REGISTER: str = "5/minute"
    RATE_LIMIT_REFRESH: str = "30/minute"
    RATE_LIMIT_AI: str = "20/minute"

    # File Upload
    MAX_UPLOAD_SIZE: int = 10485760  # 10MB
    ALLOWED_EXTENSIONS: str = "pdf,txt,md"
    UPLOAD_DIR: str = "storage/uploads"

    # AI providers
    # SambaNova is the sole provider for chat + embeddings (OpenAI-compatible).
    SAMBANOVA_API_KEY: str = ""

    # ChromaDB
    CHROMA_PERSIST_DIR: str = "storage/chroma"
    CHROMA_HOST: str = "localhost"
    CHROMA_PORT: int = 8001

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"  # json | text

    # Features
    ENABLE_REGISTRATION: bool = True
    ENABLE_FILE_UPLOAD: bool = True
    ENABLE_ADMIN_PANEL: bool = True

    # API
    API_V1_PREFIX: str = "/api/v1"
    DOCS_URL: str = "/docs"
    REDOC_URL: str = "/redoc"

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in {"production", "prod"}

    @property
    def is_test(self) -> bool:
        return self.ENVIRONMENT.lower() == "test"

    def get_allowed_origins(self) -> List[str]:
        """CORS origins as a list."""
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    def get_allowed_hosts(self) -> List[str]:
        """Trusted Host header values as a list."""
        return [h.strip() for h in self.ALLOWED_HOSTS.split(",") if h.strip()]

    def get_allowed_extensions(self) -> List[str]:
        """Allowed upload extensions (lower-case, no dot)."""
        return [e.strip().lower().lstrip(".") for e in self.ALLOWED_EXTENSIONS.split(",") if e.strip()]

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #
    @model_validator(mode="after")
    def _validate_security(self) -> "Settings":
        """Refuse to start a production deployment with unsafe settings."""
        if self.is_test:
            return self

        key = self.SECRET_KEY
        if not key.strip():
            raise ValueError(
                "SECRET_KEY is not set. Generate one with: "
                "python -c \"import secrets; print(secrets.token_urlsafe(64))\""
            )
        weak = len(key) < MIN_SECRET_KEY_LENGTH or any(
            marker in key.lower() for marker in _INSECURE_SECRET_MARKERS
        )

        if self.is_production:
            problems = []
            if weak:
                problems.append(
                    f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} random characters "
                    "and must not be a placeholder (generate one with: "
                    "python -c \"import secrets; print(secrets.token_urlsafe(64))\")"
                )
            if self.DEBUG:
                problems.append("DEBUG must be false in production")
            if "*" in self.get_allowed_origins():
                problems.append("ALLOWED_ORIGINS must not contain '*' in production")
            if self.get_allowed_hosts() == ["*"]:
                problems.append("ALLOWED_HOSTS must list the real host names in production")
            if self.DATABASE_URL.startswith("sqlite"):
                problems.append("DATABASE_URL must point to PostgreSQL in production, not SQLite")
            if problems:
                raise ValueError(
                    "Unsafe production configuration:\n  - " + "\n  - ".join(problems)
                )
        elif weak:
            # Development: warn, don't block.
            import warnings

            warnings.warn(
                "SECRET_KEY is short or looks like a placeholder; "
                "this is only acceptable for local development.",
                stacklevel=2,
            )
        return self


# Global settings instance
settings = Settings()

# The AI/RAG stack (scripts/) reads provider keys straight from os.environ via
# os.getenv(). Pydantic loads .env into `settings` but does NOT populate
# os.environ, so mirror the keys back so the embedder/assistant can find them.
for _key in ("SAMBANOVA_API_KEY",):
    _val = getattr(settings, _key, "")
    if _val and not _os.environ.get(_key):
        _os.environ[_key] = _val
