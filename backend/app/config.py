from functools import lru_cache
from pathlib import Path
from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "Inventory Intelligence API"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://inventory:inventory@localhost:5432/inventory"
    migration_database_url: SecretStr | None = None
    database_topology: str = "auto"
    secret_key: str = "change-this-before-production"
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    cors_origins: str = ""
    llm_api_key: str | None = None
    llm_model: str = "Llama-V3p2-3b-Reasoning"
    llm_base_url: str = "https://api.nugen.in/api/v3"
    chatbot_model_id: str = "Qwen/Qwen2.5-3B-Instruct"
    chatbot_model_local_only: bool = False
    qwen_commercial_license_confirmed: bool = False
    forecast_engine: str = "xgboost"
    chronos_model_id: str = "amazon/chronos-2"
    chronos_device: str = "cpu"
    timesfm_model_id: str = "google/timesfm-2.5-200m-pytorch"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_use_ssl: bool = False
    skip_alembic_startup: bool = True
    supabase_url: str | None = None
    supabase_db_password: SecretStr | None = None
    admin_db_name: str = "admin_db"
    supabase_pooler_host: str = "aws-0-ap-southeast-2.pooler.supabase.com"
    supabase_publishable_key: str | None = None
    supabase_secret_key: str | None = None
    supabase_jwks_url: str | None = None
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    @field_validator("database_url")
    @classmethod
    def require_postgresql(cls, value: str) -> str:
        if value.startswith("sqlite"):
            return value
        if value.startswith("postgres://"):
            value = "postgresql://" + value[len("postgres://"):]
        if not value.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("DATABASE_URL must use PostgreSQL (postgresql:// or postgresql+psycopg://) or SQLite (sqlite://)")
        return value

    @field_validator("database_topology")
    @classmethod
    def validate_database_topology(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"auto", "shared", "dedicated"}:
            raise ValueError("DATABASE_TOPOLOGY must be auto, shared, or dedicated")
        return normalized

    @field_validator("forecast_engine")
    @classmethod
    def validate_forecast_engine(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"xgboost", "auto", "chronos2", "timesfm25", "timesfm-2.5"}:
            raise ValueError("FORECAST_ENGINE must be xgboost, auto, chronos2, or timesfm25")
        return normalized

    @model_validator(mode="after")
    def resolve_supabase_database_url(self):
        # If DATABASE_URL is localhost default, but SUPABASE_URL is provided (e.g. on Vercel):
        if ("localhost" in self.database_url or "127.0.0.1" in self.database_url) and self.supabase_url:
            ref = self.supabase_url.replace("https://", "").replace("http://", "").split(".")[0].strip()
            is_example_ref = not ref or ref.startswith("<") or "project-ref" in ref.lower()
            if not is_example_ref:
                db_pwd = self.supabase_db_password.get_secret_value() if self.supabase_db_password else ""
                if not db_pwd:
                    raise ValueError("SUPABASE_DB_PASSWORD is required when resolving DATABASE_URL from SUPABASE_URL")
                self.database_url = f"postgresql+psycopg://postgres.{ref}:{db_pwd}@{self.supabase_pooler_host}:5432/{self.admin_db_name}?sslmode=require"
        return self

    @model_validator(mode="after")
    def require_production_secret(self):
        if len(self.secret_key) < 32 or self.secret_key in {"change-this-before-production", "replace-with-a-long-random-secret"}:
            import warnings
            warnings.warn("Using default or weak SECRET_KEY. Please configure SECRET_KEY in your Vercel Project Settings.", UserWarning, stacklevel=2)
            if self.environment.lower() in {"production", "prod"}:
                raise ValueError("SECRET_KEY must be explicitly configured as a stable random value of at least 32 characters in production")
        return self

    @model_validator(mode="after")
    def validate_production_cors(self):
        if self.environment.strip().lower() in {"production", "prod"}:
            origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
            if "*" in origins:
                raise ValueError("Wildcard CORS origins are not allowed in production")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        if self.environment.strip().lower() not in {"production", "prod"}:
            for default in ["http://localhost:5173", "http://127.0.0.1:5173"]:
                if default not in origins:
                    origins.append(default)
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()

