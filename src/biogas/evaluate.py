"""Time-ordered testing. Models only ever see days before the days they are tested on.

The data is cut into blocks. For each block every model is trained again on all earlier
days and then forecasts the block. Blocks start at 35 % of the data. Only blocks after
50 % are scored, because stacking needs earlier forecasts to learn its weights.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import nnls

from . import settings as cfg
from .forecaster import Forecaster, feed_plan, prepare, target

# name: (learner, uses the digestion equation)
MODELS = {
    "ridge": ("ridge", False),
    "forest": ("forest", False),
    "lstm": ("lstm", False),
    "equation": (None, True),
    "hybrid_ridge": ("ridge", True),
    "hybrid_lstm": ("lstm", True),
}
SINGLE_ML = ["ridge", "forest", "lstm"]


def rolling_forecasts(table, feeds, horizon, plan_known=True, block_days=60, models=MODELS):
    table = prepare(table, feeds)
    truth = target(table, horizon)
    gas = table["gas_m3"]
    week = gas.rolling(7, min_periods=4).mean().to_numpy(float)
    baseline = gas.ffill(limit=7).to_numpy(float) if horizon == 1 else week
    stopped = (table["status"] == "stopped").astype(float)
    if horizon > 1:
        stopped = stopped.rolling(7, min_periods=1).max()
    stopped = stopped.shift(-horizon).to_numpy(float)

    rows = np.arange(cfg.BURN_IN_DAYS, len(table) - horizon)
    rows = rows[np.isfinite(truth[rows]) & np.isfinite(baseline[rows])]
    first, scored = rows[int(len(rows) * 0.35)], rows[int(len(rows) * 0.5)]

    blocks = []
    for start in range(first, rows[-1] + 1, block_days):
        test = rows[(rows >= start) & (rows < start + block_days)]
        if len(test) < 5:
            continue
        plan = feed_plan(table, feeds, test, horizon, plan_known)
        block = pd.DataFrame(
            {
                "block": len(blocks),
                "target_day": table.index[test + horizon],
                "truth": truth[test],
                "baseline": baseline[test],
                "stop_in_target": stopped[test] > 0,
                "scored": test >= scored,
            },
            index=table.index[test],
        )
        known = table.iloc[:start]
        for name, (learner, mechanistic) in models.items():
            model = Forecaster(feeds, horizon, learner, mechanistic)
            model.fit(known, plan_known)
            block[name] = model.predict(table, test, plan)
        blocks.append(block)
    out = pd.concat(blocks)
    out.index.name = "issue_day"
    return out.dropna(subset=list(models))


def add_stacking(forecasts, members, name="stacked"):
    """Combine models with non-negative weights learned on earlier forecasts only."""
    out = forecasts.copy()
    out[name] = out[members].mean(axis=1)
    block = out["block"]
    for b in sorted(block.unique())[1:]:
        now = block == b
        past = out[(block < b) & (out["target_day"] < out.index[now][0])]
        if len(past) < 40:
            continue
        scale = past["truth"].mean()
        # The extra row pulls the weights towards a sum of 1.
        pull = np.sqrt(len(past))
        a = np.vstack([past[members] / scale, np.full(len(members), pull)])
        weights, _ = nnls(a, np.append(past["truth"] / scale, pull))
        out.loc[now, name] = out.loc[now, members].to_numpy() @ weights
    return out


def scores(forecasts, models) -> pd.DataFrame:
    data = forecasts[forecasts["scored"]]
    truth = data["truth"]
    rows = {}
    for name in models:
        error = data[name] - truth
        rows[name] = {
            "error_pct": error.abs().mean() / truth.mean() * 100,
            "mae_m3": error.abs().mean(),
            "rmse_m3": np.sqrt((error**2).mean()),
            "r2": 1 - (error**2).sum() / ((truth - truth.mean()) ** 2).sum(),
            "days": len(data),
        }
    return pd.DataFrame(rows).T


def gain(forecasts, model, reference, block=14, draws=4000, seed=0) -> dict:
    """Error points saved by `model` against `reference` with a 95 % range.

    Whole blocks of days are resampled because neighbouring days are alike.
    """
    data = forecasts[forecasts["scored"]]
    truth = data["truth"]
    saved = ((data[reference] - truth).abs() - (data[model] - truth).abs()).to_numpy()
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, len(saved) - block + 1, (draws, max(len(saved) // block, 1)))
    means = saved[starts[..., None] + np.arange(block)].mean(axis=(1, 2))
    low, high = np.percentile(means, [2.5, 97.5]) / truth.mean() * 100
    return {"saved_pct_points": saved.mean() / truth.mean() * 100, "low": low, "high": high}
