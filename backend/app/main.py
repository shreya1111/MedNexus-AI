"""
MedNexus-AI Backend Application.

FastAPI application for the medical AI assistant platform.
"""

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import admin, auth, chat, dashboard, documents, profile, reports, search
from app.core.config import settings
from app.core.exceptions import MedNexusException
from app.core.limiter import limiter
from app.core.logging import configure_logging
from app.database.models import APIUsage
from app.database.session import AsyncSessionLocal, check_db, close_db, init_db

configure_logging()
logger = logging.getLogger("app")

# Slack for multipart framing on top of the maximum file size.
MAX_REQUEST_BYTES = settings.MAX_UPLOAD_SIZE + 1024 * 1024

# Paths that are not recorded in the usage log.
_UNLOGGED_PATHS = {"/health", "/ready", "/live", "/"}

# Fire-and-forget usage writes; held so they are not garbage collected.
_background_tasks: set = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown."""
    logger.info(
        "starting",
        extra={"app": settings.APP_NAME, "version": settings.APP_VERSION, "env": settings.ENVIRONMENT},
    )

    if not settings.is_test and settings.AUTO_CREATE_TABLES:
        await init_db()
        logger.info("database_tables_ensured")

    if not settings.SAMBANOVA_API_KEY:
        logger.warning("SAMBANOVA_API_KEY is not set: chat, search and report analysis will return 503")

    yield

    logger.info("shutting_down")
    for task in list(_background_tasks):
        task.cancel()
    await close_db()


# API documentation is only exposed outside production.
_docs_enabled = not settings.is_production

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Backend for the MedNexus-AI medical assistant platform",
    docs_url=settings.DOCS_URL if _docs_enabled else None,
    redoc_url=settings.REDOC_URL if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
    lifespan=lifespan,
)

# Rate limiter (limits are applied per route with @limiter.limit)
app.state.limiter = limiter


# --------------------------------------------------------------------------- #
# Middleware
# --------------------------------------------------------------------------- #
# Starlette runs middleware added last first, so the order below is:
# request context -> trusted host -> CORS -> routes.

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    expose_headers=["X-Request-ID", "Retry-After"],
)

if settings.is_production:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.get_allowed_hosts())


def _record_usage(request: Request, status_code: int, elapsed_ms: float, request_id: str) -> Optional[asyncio.Task]:
    """Persist one API usage row for authenticated requests (best effort)."""
    user_id = getattr(request.state, "user_id", None)
    if user_id is None or request.url.path in _UNLOGGED_PATHS:
        return None

    route = request.scope.get("route")
    endpoint = getattr(route, "path", None) or request.url.path
    method = request.method
    user_agent = (request.headers.get("user-agent") or "")[:512] or None
    ip = request.client.host[:45] if request.client else None

    async def write() -> None:
        try:
            async with AsyncSessionLocal() as session:
                session.add(
                    APIUsage(
                        user_id=user_id,
                        endpoint=endpoint[:255],
                        method=method[:10],
                        status_code=status_code,
                        response_time_ms=elapsed_ms,
                        user_agent=user_agent,
                        ip_address=ip,
                        request_id=request_id,
                    )
                )
                await session.commit()
        except Exception:
            logger.warning("usage_log_failed", exc_info=True)

    task = asyncio.create_task(write())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Request ID, body-size cap, timing, usage log and security headers."""
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    # Only trust a client-supplied ID if it is a sane, short token.
    if len(request_id) > 64 or not request_id.replace("-", "").isalnum():
        request_id = str(uuid.uuid4())
    request.state.request_id = request_id

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
        return JSONResponse(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            content={"error": "Request body too large", "details": None, "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )

    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000

    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time"] = f"{elapsed_ms:.2f}ms"

    # Security headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    path = request.url.path
    is_docs = path.startswith(("/docs", "/redoc", "/openapi"))
    if not is_docs:
        # JSON API: never cache, and nothing here should be framed or scripted.
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")

    _record_usage(request, response.status_code, elapsed_ms, request_id)
    return response


# --------------------------------------------------------------------------- #
# Exception handlers (all errors share {"error", "details", "request_id"})
# --------------------------------------------------------------------------- #
def _error_response(request: Request, status_code: int, message: str, details=None, headers=None):
    return JSONResponse(
        status_code=status_code,
        content={
            "error": message,
            "details": details,
            "request_id": getattr(request.state, "request_id", None),
        },
        headers=headers,
    )


@app.exception_handler(MedNexusException)
async def mednexus_exception_handler(request: Request, exc: MedNexusException):
    headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
    return _error_response(request, exc.status_code, exc.message, exc.details, headers)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return _error_response(request, exc.status_code, message, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    problems = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path")]
        msg = str(err.get("msg", "Invalid value")).removeprefix("Value error, ")
        problems.append({"field": ".".join(loc), "message": msg})

    summary = "; ".join(
        f"{p['field']}: {p['message']}" if p["field"] else p["message"] for p in problems[:3]
    )
    return _error_response(
        request, 422, summary or "Validation failed", problems
    )


app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.exception(
        "unhandled_exception",
        extra={"path": request.url.path, "request_id": getattr(request.state, "request_id", None)},
    )
    return _error_response(
        request,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "Internal server error",
        str(exc) if settings.DEBUG else None,
    )


# --------------------------------------------------------------------------- #
# Health endpoints
# --------------------------------------------------------------------------- #
@app.get("/health", tags=["Health"])
async def health_check():
    """Basic health (does not touch dependencies)."""
    return {
        "status": "healthy",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.ENVIRONMENT,
    }


@app.get("/ready", tags=["Health"])
async def readiness_check():
    """Readiness: 200 only if the database answers; otherwise 503."""
    database_ok = await check_db()
    body = {
        "status": "ready" if database_ok else "not_ready",
        "service": settings.APP_NAME,
        "checks": {"database": "ok" if database_ok else "unavailable"},
    }
    return JSONResponse(status_code=200 if database_ok else 503, content=body)


@app.get("/live", tags=["Health"])
async def liveness_check():
    """Liveness: the process is up."""
    return {"status": "alive", "service": settings.APP_NAME}


# --------------------------------------------------------------------------- #
# API routes
# --------------------------------------------------------------------------- #
for _router in (auth, chat, search, dashboard, reports, documents, profile, admin):
    app.include_router(_router.router, prefix=settings.API_V1_PREFIX)


@app.get("/", tags=["Root"])
async def root():
    """API information."""
    return {
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": settings.DOCS_URL if _docs_enabled else None,
        "health": "/health",
        "api": {"v1": settings.API_V1_PREFIX},
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
        proxy_headers=True,
    )
