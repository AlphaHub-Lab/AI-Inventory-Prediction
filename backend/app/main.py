from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
import logging
import os
from pathlib import Path
import time
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from sqlalchemy import text
from slowapi.errors import RateLimitExceeded
from . import db as db_mod
from .config import get_settings, is_production_env
from .routers.api import api
from .routers.receipts_router import router as receipts_router
from .routers.reorders_router import router as reorders_router
from .routers.shared_reorders_router import router as shared_reorders_router
from .routers.catalog_router import router as catalog_router
from .routers.associate_management_router import router as associate_router
from .routers.admin_management_router import router as admin_system_router
from .rate_limit import limiter
from .db import engine
from .database_manager import is_single_database_mode

logger = logging.getLogger("main")
settings = get_settings()
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
AUTH_COOKIE_NAMES = ("session_token", "access_token", "refresh_token")
SLOW_REQUEST_THRESHOLD_MS = 1500.0


def _extract_origin_from_headers(headers: dict[bytes, bytes]) -> str | None:
    origin = headers.get(b"origin", b"").decode("latin-1").strip()
    if origin:
        return origin.rstrip("/")
    referer = headers.get(b"referer", b"").decode("latin-1").strip()
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return None


def _has_auth_cookie(headers: dict[bytes, bytes]) -> bool:
    raw_cookie = headers.get(b"cookie", b"")
    if not raw_cookie:
        return False
    cookie = SimpleCookie()
    try:
        cookie.load(raw_cookie.decode("latin-1"))
    except Exception:
        return False
    return any(bool(name in cookie and cookie[name].value) for name in AUTH_COOKIE_NAMES)


def _format_db_timing(stats: object) -> tuple[str | None, str]:
    if not isinstance(stats, dict):
        return None, ""
    count = stats.get("count", stats.get("query_count", stats.get("queries")))
    duration_ms = stats.get("total_ms", stats.get("duration_ms", stats.get("ms")))
    if duration_ms is None and count is None:
        return None, ""
    if duration_ms is not None and count is not None:
        return (
            f'db;dur={float(duration_ms):.1f};desc="{int(count)}q"',
            f" db_queries={int(count)} db_ms={float(duration_ms):.1f}",
        )
    if duration_ms is not None:
        return f"db;dur={float(duration_ms):.1f}", f" db_ms={float(duration_ms):.1f}"
    return f'db;desc="{int(count)}q"', f" db_queries={int(count)}"


class SecurityAndCSRFMiddleware:
    """Pure ASGI middleware for CSRF origin checks, security headers, and request timing."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        current_settings = get_settings()
        is_prod = is_production_env(current_settings)
        method = scope.get("method", "").upper()
        path = scope.get("path", "")
        raw_headers = dict(scope.get("headers") or ())

        reset_db_stats = getattr(db_mod, "reset_db_stats", None)
        get_db_stats = getattr(db_mod, "get_db_stats", None)
        if callable(reset_db_stats):
            reset_db_stats()

        started_at = time.perf_counter()
        status_code = 500
        logged = False

        def _apply_headers(message: Message) -> None:
            nonlocal status_code, logged
            status_code = int(message.get("status", 500))
            elapsed_ms = (time.perf_counter() - started_at) * 1000.0
            db_stats = get_db_stats() if callable(get_db_stats) else None
            db_timing, db_log_suffix = _format_db_timing(db_stats)

            headers = MutableHeaders(scope=message)
            headers.setdefault("X-Content-Type-Options", "nosniff")
            headers.setdefault("X-Frame-Options", "DENY")
            headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            if is_prod:
                headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            headers["X-Process-Time-Ms"] = f"{elapsed_ms:.1f}"
            server_timing = f"app;dur={elapsed_ms:.1f}"
            if db_timing:
                server_timing = f"{server_timing}, {db_timing}"
            headers["Server-Timing"] = server_timing

            if elapsed_ms > SLOW_REQUEST_THRESHOLD_MS:
                logged = True
                logger.warning(
                    "Slow request: method=%s path=%s status=%d duration_ms=%.1f%s",
                    method,
                    path,
                    status_code,
                    elapsed_ms,
                    db_log_suffix,
                )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                _apply_headers(message)
            await send(message)

        if method in MUTATING_METHODS:
            authorization = raw_headers.get(b"authorization", b"").decode("latin-1")
            has_bearer = authorization.lower().startswith("bearer ") and bool(authorization[7:].strip())
            if _has_auth_cookie(raw_headers) and not has_bearer:
                request_origin = _extract_origin_from_headers(raw_headers)
                allowed_origins = {origin.rstrip("/") for origin in current_settings.cors_origin_list}
                if request_origin:
                    if request_origin not in allowed_origins:
                        response = JSONResponse(
                            status_code=403,
                            content={"error": {"message": "CSRF origin validation failed", "status": 403}},
                        )
                        await response(scope, receive, send_with_headers)
                        return
                elif is_prod:
                    response = JSONResponse(
                        status_code=403,
                        content={"error": {"message": "Origin or Referer header required for cookie-authenticated requests", "status": 403}},
                    )
                    await response(scope, receive, send_with_headers)
                    return

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            if not logged:
                elapsed_ms = (time.perf_counter() - started_at) * 1000.0
                if elapsed_ms > SLOW_REQUEST_THRESHOLD_MS:
                    db_stats = get_db_stats() if callable(get_db_stats) else None
                    _, db_log_suffix = _format_db_timing(db_stats)
                    logger.warning(
                        "Slow request: method=%s path=%s status=%d duration_ms=%.1f%s",
                        method,
                        path,
                        status_code,
                        elapsed_ms,
                        db_log_suffix,
                    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # PostgreSQL deployments apply schema changes explicitly via Alembic so the
    # restricted runtime role never executes startup DDL.
    if engine.dialect.name == "sqlite":
        try:
            from .schema_migration import ensure_schema_compatibility
            ensure_schema_compatibility(engine)
        except Exception as e:
            logger.error("Notice on SQLite schema compatibility check: %s", e, exc_info=True)
    else:
        logger.info("Skipping startup DDL for %s; apply Alembic migrations explicitly.", engine.dialect.name)

    # In serverless environments like Vercel, avoid long-running migrations and seeding during cold start
    current_settings = get_settings()
    is_serverless = bool(
        os.getenv("VERCEL")
        or os.getenv("VERCEL_ENV")
        or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
        or os.getenv("SINGLE_DATABASE_MODE", "").lower() in ("1", "true", "yes")
        or "pooler.supabase.com" in current_settings.database_url.lower()
        or "supabase.co" in current_settings.database_url.lower()
        or "neon.tech" in current_settings.database_url.lower()
    )
    is_production = is_production_env(current_settings)
    if not is_serverless and not (os.getenv("SKIP_ALEMBIC_STARTUP") == "1" or current_settings.skip_alembic_startup or "inventory_system" in current_settings.database_url):
        try:
            from alembic import command
            from alembic.config import Config
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            command.upgrade(config, "head")
        except Exception as e:
            logger.warning("Warning on startup migration: %s", e)
    if not is_serverless and not is_production and not is_single_database_mode() and not (os.getenv("SKIP_SEEDING_STARTUP") == "1"):
        try:
            from .seed import seed
            seed()
        except Exception as e:
            logger.warning("Warning on startup database seeding: %s", e)
    else:
        logger.info(
            "Skipping startup database seeding (is_serverless=%s, is_production=%s, skip_flag=%s)",
            is_serverless, is_production, os.getenv("SKIP_SEEDING_STARTUP") == "1"
        )
    try:
        yield
    finally:
        try:
            from .services.chatbot import close_http_client
            await close_http_client()
        except Exception:
            logger.debug("Ignoring chatbot HTTP client shutdown error", exc_info=True)


app = FastAPI(
    title=settings.app_name,
    version="2.0.0",
    description="Multi-Tenant AI-Powered Inventory Management System with Dynamic PostgreSQL Routing, OCR Receipt Ingestion, Reorder Workflow, and Multi-Level RBAC.",
    lifespan=lifespan
)
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_exceeded_handler(_: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"error": {"message": f"Rate limit exceeded: {exc.detail}", "status": 429}},
    )


_is_prod = is_production_env(settings)
_cors_kwargs: dict = {
    "allow_origins": settings.cors_origin_list,
    "allow_credentials": True,
    "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"] if _is_prod else ["*"],
    "allow_headers": ["Authorization", "Content-Type", "X-Requested-With", "Accept"] if _is_prod else ["*"],
}
if not _is_prod:
    _cors_kwargs["allow_origin_regex"] = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
app.add_middleware(CORSMiddleware, **_cors_kwargs)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(SecurityAndCSRFMiddleware)


@app.exception_handler(StarletteHTTPException)
@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"message": str(exc.detail), "status": exc.status_code}}
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception):
    err_str = str(exc)
    err_lower = err_str.lower()
    exc_type = type(exc).__name__.lower()
    is_prod = is_production_env()

    logger.exception("Unhandled server exception: %s", exc)

    if (
        "operationalerror" in exc_type
        or "programmingerror" in exc_type
        or "undefinedcolumn" in err_lower
        or "undefinedtable" in err_lower
        or "relation does not exist" in err_lower
        or "column does not exist" in err_lower
        or "infailedsqltransaction" in err_lower
        or "syntax error" in err_lower
        or "statement error" in err_lower
        or "timeout" in err_lower
        or any(k in err_lower for k in [
            "connection refused", "could not translate host name", "operationalerror",
            "connection to server at", "password authentication failed", "ssl connection",
            "relation does not exist", "undefinedtable", "timeout", "timed out", "psycopg"
        ])
    ):
        return JSONResponse(
            status_code=503,
            content={"error": {"message": "Database temporary unavailability or initialization in progress. Please retry momentarily.", "status": 503}}
        )

    # In any environment, suppress raw SQL error text from API responses
    sql_keywords = ("select ", "insert ", "update ", "delete ", "alter table", "create table", "psycopg", "syntax error at or near", "column ", "relation ")
    if any(kw in err_lower for kw in sql_keywords):
        return JSONResponse(
            status_code=503,
            content={"error": {"message": "Database service is initializing or temporarily busy. Please refresh in a moment.", "status": 503}}
        )

    user_msg = "An unexpected server error occurred. Please contact system administrator." if is_prod else f"Server error: {err_str}"
    return JSONResponse(
        status_code=500,
        content={"error": {"message": user_msg, "status": 500}}
    )


@app.get("/ping", tags=["system"])
@app.get("/api/ping", tags=["system"])
def ping():
    return {"status": "ok", "service": settings.app_name, "environment": settings.environment}


@app.get("/health", tags=["system"])
@app.get("/api/health", tags=["system"])
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "service": settings.app_name, "database": "connected"}
    except Exception as exc:
        logger.warning("Health check database error: %s", exc)
        body: dict = {"status": "degraded", "error": "Database unavailable"}
        if not is_production_env():
            body["detail"] = str(exc)
        return JSONResponse(status_code=503, content=body)


# Include sub-routers first so more specific paths match
app.include_router(receipts_router)
app.include_router(shared_reorders_router if is_single_database_mode() else reorders_router)
app.include_router(catalog_router)
app.include_router(associate_router)
app.include_router(admin_system_router)
app.include_router(api)
