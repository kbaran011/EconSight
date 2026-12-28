from __future__ import annotations

import asyncio
import sys

from econsight.config import get_logger
from econsight.db.connection import db_connection

logger = get_logger(__name__)

_CHECK_EVERY_SECONDS = 6 * 60 * 60
# A run that fails before the forecasts are written is retried at the next check.
_IS_STALE_SQL = """
    SELECT COALESCE(max(created_at) < now() - INTERVAL '7 days', false)
    FROM marts.model_forecasts
"""


async def _is_stale() -> bool:
    async with db_connection() as conn:
        row = await (await conn.execute(_IS_STALE_SQL)).fetchone()
    return bool(row and row[0])


async def run_module(module: str) -> None:
    """Run in a separate process, so model training cannot freeze the API."""
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", module)
    if code := await process.wait():
        raise RuntimeError(f"{module} exited with code {code}")


async def refresh_if_stale() -> bool:
    """Fetch new data and rerun the models if the forecasts are over a week old."""
    if not await _is_stale():
        return False
    logger.info("refresh.start")
    await run_module("econsight.pipeline")
    await run_module("econsight.models.forecaster")
    await run_module("econsight.models.backtest")
    logger.info("refresh.done")
    return True


async def refresh_forever() -> None:
    while True:
        try:
            await refresh_if_stale()
        except Exception as exc:
            logger.error("refresh.failed", error=str(exc))
        await asyncio.sleep(_CHECK_EVERY_SECONDS)
