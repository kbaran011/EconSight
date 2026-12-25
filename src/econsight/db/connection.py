import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from econsight.config import settings

_READER_ROLE = "econsight_reader"

# In local dev, derive from __file__. In Docker (non-editable install),
# __file__ is in site-packages so we rely on APP_ROOT env var instead.
PROJECT_ROOT = Path(os.environ.get("APP_ROOT", str(Path(__file__).parent.parent.parent.parent)))


@asynccontextmanager
async def db_connection() -> AsyncGenerator[psycopg.AsyncConnection, None]:
    async with await psycopg.AsyncConnection.connect(settings.db_url) as conn:
        yield conn


@asynccontextmanager
async def db_connection_readonly() -> AsyncGenerator[psycopg.AsyncConnection, None]:
    """Connection for untrusted SQL. Refuses to run with the application's own login."""
    if not settings.db_url_readonly:
        raise RuntimeError("DB_URL_READONLY is not set")
    reader = conninfo_to_dict(settings.db_url_readonly).get("user")
    if reader == conninfo_to_dict(settings.db_url).get("user"):
        raise RuntimeError("DB_URL_READONLY must not use the same login as DB_URL")
    async with await psycopg.AsyncConnection.connect(settings.db_url_readonly) as conn:
        yield conn


async def _sync_reader_login(conn: psycopg.AsyncConnection) -> None:
    """Make the reader's password match DB_URL_READONLY, or disable its login."""
    reader = conninfo_to_dict(settings.db_url_readonly) if settings.db_url_readonly else {}
    password = reader.get("password")
    role = sql.Identifier(_READER_ROLE)
    if reader.get("user") != _READER_ROLE or not password:
        await conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(role))
        return
    # Hashed client-side so the password never reaches the server's logs.
    hashed = conn.pgconn.encrypt_password(
        str(password).encode(), _READER_ROLE.encode(), b"scram-sha-256"
    )
    await conn.execute(
        sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(hashed.decode()))
    )


async def execute_sql_file(conn: psycopg.AsyncConnection, relative_path: str) -> None:
    """Execute a SQL file resolved from the project root."""
    sql = (PROJECT_ROOT / relative_path).read_text()
    await conn.execute(sql)


async def init_db() -> None:
    """Create all schemas, tables, and staging views. Safe to re-run."""
    import asyncio

    schema_sql = (Path(__file__).parent / "schema.sql").read_text()
    stg_statcan = (PROJECT_ROOT / "sql" / "stg_statcan.sql").read_text()
    stg_boc = (PROJECT_ROOT / "sql" / "stg_boc.sql").read_text()

    last_exc: psycopg.OperationalError | None = None
    for attempt in range(5):
        try:
            async with await psycopg.AsyncConnection.connect(
                settings.db_url, autocommit=True
            ) as conn:
                await conn.execute(schema_sql)
                await conn.execute(stg_statcan)
                await conn.execute(stg_boc)
                await _sync_reader_login(conn)
            return
        except psycopg.OperationalError as exc:
            last_exc = exc
            if attempt < 4:
                await asyncio.sleep(2**attempt)

    assert last_exc is not None
    raise last_exc


def init_db_entrypoint() -> None:
    import asyncio
    asyncio.run(init_db())
