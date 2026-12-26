from logging.config import fileConfig
from alembic import context
from sqlalchemy import create_engine, pool
from app.config import get_settings, normalize_database_url
from app.db import Base
import app.models  # noqa: F401 - register model metadata

config = context.config
settings = get_settings()
raw_migration_url = (
    settings.migration_database_url.get_secret_value()
    if settings.migration_database_url
    else settings.database_url
)
# Bypass ConfigParser so URL-encoded passwords containing '%' are never interpolated.
migration_url = normalize_database_url(raw_migration_url)
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=migration_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(migration_url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
