from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from pathlib import Path

import psycopg
import pytest

from econsight.db import connection
from econsight.db.connection import db_connection_readonly, init_db

_ADMIN = "postgresql://postgres:x@localhost:5432/econsight"


def _use_reader(monkeypatch: pytest.MonkeyPatch, password: str) -> str:
    url = psycopg.conninfo.make_conninfo(
        connection.settings.db_url, user="econsight_reader", password=password
    )
    monkeypatch.setattr(connection.settings, "db_url_readonly", url)
    return url


@pytest.fixture
async def restore_reader() -> AsyncGenerator[None, None]:
    """Put the reader login back to the configured password."""
    original = connection.settings.db_url_readonly
    yield
    connection.settings.db_url_readonly = original
    await init_db()


def test_schema_contains_no_password() -> None:
    schema = (Path(connection.__file__).parent / "schema.sql").read_text()
    assert not re.search(r"PASSWORD\s+'", schema, re.IGNORECASE)


@pytest.mark.parametrize("url", ["", _ADMIN])
async def test_readonly_connection_never_uses_admin(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection.settings, "db_url", _ADMIN)
    monkeypatch.setattr(connection.settings, "db_url_readonly", url)
    with pytest.raises(RuntimeError, match="DB_URL_READONLY"):
        async with db_connection_readonly():
            pass


async def test_init_db_rotates_the_reader_password(
    restore_reader: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _use_reader(monkeypatch, "old-test-password")
    await init_db()
    _use_reader(monkeypatch, "new-test-password")
    await init_db()

    async with db_connection_readonly() as conn:
        row = await (await conn.execute("SELECT current_user")).fetchone()
        assert row == ("econsight_reader",)
    with pytest.raises(psycopg.OperationalError):
        await psycopg.AsyncConnection.connect(old)


async def test_reader_cannot_write_or_read_raw_data(
    restore_reader: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_reader(monkeypatch, "new-test-password")
    await init_db()
    for statement in (
        "SET TRANSACTION READ WRITE; DELETE FROM marts.model_forecasts",
        "SELECT * FROM raw.statcan_observations",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with db_connection_readonly() as conn:
                await conn.execute(statement)  # type: ignore[arg-type]


async def test_reader_login_is_disabled_when_unconfigured(
    restore_reader: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = _use_reader(monkeypatch, "new-test-password")
    await init_db()
    monkeypatch.setattr(connection.settings, "db_url_readonly", "")
    await init_db()
    with pytest.raises(psycopg.OperationalError):
        await psycopg.AsyncConnection.connect(url)
