import os

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://flowmind:flowmind_dev@localhost/flowmind",
)


def async_url(url: str) -> tuple[str, dict]:
    """Accept a plain postgres:// URL (as Neon/Render give it) and make it asyncpg-ready.
    asyncpg does not understand libpq's sslmode/channel_binding, so they become connect_args."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    connect_args = {}
    mode = q.pop("sslmode", None)
    q.pop("channel_binding", None)
    if mode and mode != "disable":
        connect_args["ssl"] = "require"
    return urlunsplit(parts._replace(query=urlencode(q))), connect_args


_url, _connect_args = async_url(DATABASE_URL)
engine = create_async_engine(_url, echo=False, pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
                             pool_pre_ping=True, connect_args=_connect_args)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db(request: Request = None) -> AsyncSession:
    """Yield a session with ``app.tenant_id`` bound for RLS.

    When called from an authenticated route, the APIKey middleware has
    already populated ``request.state.tenant_ctx``; we bind that tenant
    onto every transaction so the Postgres RLS policies filter rows.
    Routes that legitimately cross tenants (admin backoffice) must use
    ``bypass_rls`` explicitly.
    """
    async with AsyncSessionLocal() as session:
        ctx = getattr(getattr(request, "state", None), "tenant_ctx", None) if request else None
        if ctx is not None:
            from services.rls_session import set_tenant

            await set_tenant(session, ctx.tenant_id)
        yield session
