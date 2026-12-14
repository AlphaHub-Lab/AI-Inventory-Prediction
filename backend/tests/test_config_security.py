from pathlib import Path
import sys

import pytest
from pydantic import SecretStr, ValidationError

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.config import Settings


def test_supabase_example_url_does_not_replace_local_database_url():
    settings = Settings(
        database_url="postgresql+psycopg://inventory:inventory@localhost:5432/inventory",
        supabase_url="https://<project-ref>.supabase.co",
        secret_key="d" * 48,
    )

    assert "@localhost:5432/inventory" in settings.database_url


def test_real_supabase_url_requires_explicit_database_password():
    with pytest.raises(ValidationError, match="SUPABASE_DB_PASSWORD is required"):
        Settings(
            database_url="postgresql+psycopg://inventory:inventory@localhost:5432/inventory",
            supabase_url="https://abc123project.supabase.co",
            supabase_db_password=None,
            secret_key="d" * 48,
        )


def test_supabase_database_url_uses_secret_and_explicit_pooler_config():
    settings = Settings(
        database_url="postgresql+psycopg://inventory:inventory@localhost:5432/inventory",
        supabase_url="https://abc123project.supabase.co",
        supabase_db_password=SecretStr("private-db-password"),
        admin_db_name="postgres",
        supabase_pooler_host="db-pool.example.test",
        secret_key="d" * 48,
    )

    assert "postgres.abc123project:" in settings.database_url
    assert "@db-pool.example.test:5432/postgres?sslmode=require" in settings.database_url


def test_production_rejects_missing_or_weak_secret_instead_of_generating_random_fallback():
    with pytest.raises(ValidationError, match="SECRET_KEY must be explicitly configured"):
        Settings(
            environment="production",
            database_url="postgresql+psycopg://inventory:inventory@db.example.test:5432/inventory",
            secret_key="short",
            supabase_url=None,
        )


def test_production_cors_does_not_add_localhost_origins():
    settings = Settings(
        environment="production",
        cors_origins="https://inventory.example.test",
        database_url="postgresql+psycopg://inventory:inventory@db.example.test:5432/inventory",
        secret_key="d" * 48,
        supabase_url=None,
    )

    assert settings.cors_origin_list == ["https://inventory.example.test"]


def test_development_cors_keeps_local_origins():
    settings = Settings(
        environment="development",
        cors_origins="",
        database_url="postgresql+psycopg://inventory:inventory@localhost:5432/inventory",
        secret_key="d" * 48,
        supabase_url=None,
    )

    assert "http://localhost:5173" in settings.cors_origin_list
    assert "http://127.0.0.1:5173" in settings.cors_origin_list


def test_production_rejects_wildcard_cors():
    with pytest.raises(ValidationError, match="Wildcard CORS origins are not allowed in production"):
        Settings(
            environment="production",
            cors_origins="*",
            database_url="postgresql+psycopg://inventory:inventory@db.example.test:5432/inventory",
            secret_key="d" * 48,
            supabase_url=None,
        )
