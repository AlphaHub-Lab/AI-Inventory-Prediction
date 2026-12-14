from logging.config import fileConfig
from alembic import context
from app.config import get_settings
from app.db import Base, _sqlalchemy_database_url
import app.models  # noqa: F401 - register model metadata

config = context.config
settings = get_settings()
migration_url = settings.migration_database_url.get_secret_value() if settings.migration_database_url else settings.database_url
config.set_main_option("sqlalchemy.url", _sqlalchemy_database_url(migration_url))
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from sqlalchemy import engine_from_config, pool
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode(): run_migrations_offline()
else: run_migrations_online()
