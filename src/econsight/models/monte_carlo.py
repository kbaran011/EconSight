from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from econsight.models.xgb_model import HORIZONS, TARGETS, XGBForecastModel


@dataclass
class SimulationResult:
    # keyed by (target, horizon) tuple; each value has p10/p50/p90
    bands: dict[tuple[str, int], dict[str, float]]
    # keyed by "base"/"upside"/"downside"; derived from 3-month horizon
    scenarios: dict[str, dict[str, float]]


def scenarios_for(
    bands: dict[tuple[str, int], dict[str, float]], horizon: int
) -> dict[str, dict[str, float]]:
    picks = {
        "base": {t: "p50" for t in TARGETS},
        "upside": {"cpi": "p10", "unemployment_rate": "p10", "overnight_rate": "p90"},
        "downside": {"cpi": "p90", "unemployment_rate": "p90", "overnight_rate": "p10"},
    }
    return {
        name: {t: bands[(t, horizon)][pct] for t, pct in by_target.items()}
        for name, by_target in picks.items()
    }


def simulate(
    models: dict[tuple[str, int], XGBForecastModel],
    X: pd.DataFrame,
    n_sims: int = 1000,
) -> SimulationResult:
    """Bands from resampling each model's out-of-sample errors around its point forecast."""
    rng = np.random.default_rng(42)
    bands: dict[tuple[str, int], dict[str, float]] = {}

    for target in TARGETS:
        for h in HORIZONS:
            model = models[(target, h)]
            if len(model.oos_errors) == 0:
                raise RuntimeError(f"No out-of-sample errors for {target} h={h}")
            paths = model.predict(X) + rng.choice(model.oos_errors, size=n_sims, replace=True)
            bands[(target, h)] = {
                "p10": float(np.percentile(paths, 10)),
                "p50": float(np.percentile(paths, 50)),
                "p90": float(np.percentile(paths, 90)),
            }

    return SimulationResult(bands=bands, scenarios=scenarios_for(bands, horizon=3))
