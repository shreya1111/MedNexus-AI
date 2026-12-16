"""Shared rate limiter instance.

Kept in its own module so routers can import it without importing
``app.main`` (which would be a circular import).
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

# Limits are applied explicitly per route with ``@limiter.limit(...)``: strict
# ones on auth endpoints (brute force) and on the costly AI endpoints.
# Behind a reverse proxy run uvicorn with --proxy-headers so the client IP
# (not the proxy's) is used as the key.
limiter = Limiter(
    key_func=get_remote_address,
    enabled=settings.RATE_LIMIT_ENABLED and not settings.is_test,
)
