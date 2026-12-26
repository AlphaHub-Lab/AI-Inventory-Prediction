from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from urllib.parse import urlparse
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from slowapi.errors import RateLimitExceeded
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


def _extract_request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin", "").strip()
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer", "").strip()
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return None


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
    yield
    # Shutdown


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
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if not _is_prod:
    _cors_kwargs["allow_origin_regex"] = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
app.add_middleware(CORSMiddleware, **_cors_kwargs)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def csrf_and_security_headers_middleware(request: Request, call_next):
    current_settings = get_settings()
    is_prod = is_production_env(current_settings)

    if request.method in MUTATING_METHODS:
        authorization = request.headers.get("authorization", "")
        has_bearer = authorization.lower().startswith("bearer ") and bool(authorization[7:].strip())
        has_auth_cookie = any(bool(request.cookies.get(name)) for name in AUTH_COOKIE_NAMES)
        if has_auth_cookie and not has_bearer:
            request_origin = _extract_request_origin(request)
            allowed_origins = {origin.rstrip("/") for origin in current_settings.cors_origin_list}
            if request_origin:
                if request_origin not in allowed_origins:
                    return JSONResponse(
                        status_code=403,
                        content={"error": {"message": "CSRF origin validation failed", "status": 403}},
                    )
            elif is_prod:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"message": "Origin or Referer header required for cookie-authenticated requests", "status": 403}},
                )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if is_prod:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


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
