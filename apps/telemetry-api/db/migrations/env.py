"""Alembic environment — reads DATABASE_URL from env, runs sync or async."""
import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Make apps/telemetry-api importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from db.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Prefer env var so compose + local dev agree
sync_url = os.getenv("DATABASE_URL", config.get_main_option("sqlalchemy.url") or "")
# Alembic uses a sync driver; strip the asyncpg prefix if present
if sync_url.startswith("postgres://"):
    sync_url = "postgresql://" + sync_url[len("postgres://"):]
sync_url = sync_url.replace("+asyncpg", "+psycopg2") if "+asyncpg" in sync_url else sync_url.replace("postgresql://", "postgresql+psycopg2://", 1)
# psycopg2 (libpq) understands sslmode but not every libpq version knows channel_binding; it is optional
sync_url = sync_url.replace("&channel_binding=require", "").replace("channel_binding=require&", "").replace("?channel_binding=require", "")
config.set_main_option("sqlalchemy.url", sync_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
