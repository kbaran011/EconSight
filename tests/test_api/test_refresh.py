from unittest.mock import AsyncMock, patch

import pytest

from econsight.db import refresh


async def test_fresh_data_is_left_alone() -> None:
    run = AsyncMock()
    with (
        patch.object(refresh, "_is_stale", AsyncMock(return_value=False)),
        patch.object(refresh, "run_module", run),
    ):
        assert await refresh.refresh_if_stale() is False
    run.assert_not_awaited()


async def test_stale_data_is_fetched_before_the_models_run() -> None:
    run = AsyncMock()
    with (
        patch.object(refresh, "_is_stale", AsyncMock(return_value=True)),
        patch.object(refresh, "run_module", run),
    ):
        assert await refresh.refresh_if_stale() is True
    assert [c.args[0] for c in run.await_args_list] == [
        "econsight.pipeline",
        "econsight.models.forecaster",
        "econsight.models.backtest",
    ]


async def test_models_do_not_run_on_a_failed_fetch() -> None:
    run = AsyncMock(side_effect=RuntimeError("exit 1"))
    with (
        patch.object(refresh, "_is_stale", AsyncMock(return_value=True)),
        patch.object(refresh, "run_module", run),
        pytest.raises(RuntimeError),
    ):
        await refresh.refresh_if_stale()
    assert run.await_count == 1


async def test_a_failing_process_raises() -> None:
    with pytest.raises(RuntimeError, match="exited with code"):
        await refresh.run_module("econsight.no_such_module")
