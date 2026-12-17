"""Gas forecaster: digestion equation plus a machine learning correction.

What is forecast, standing at the end of day i:
    horizon 1         gas on day i+1
    horizon 7, 14, 28 average gas of the 7 days that end on day i+horizon

A forecast starts from an anchor, and a learner predicts what the anchor misses:
    mechanistic=True   anchor = digestion equation + its average recent error
    mechanistic=False  anchor = recent gas (yesterday, or the last 7-day average)

Every input uses days up to i only, plus the feed plan for the days after i.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import settings as cfg
from .learners import make_learner
from .mechanistic import DigestionModel


@dataclass
class Inputs:
    x: np.ndarray  # (rows, features)
    sequence: np.ndarray  # (rows, SEQUENCE_DAYS, channels)
    anchor: np.ndarray  # (rows,)
    names: list[str]

    def usable(self) -> np.ndarray:
        return (
            np.isfinite(self.x).all(1)
            & np.isfinite(self.sequence).all((1, 2))
            & np.isfinite(self.anchor)
        )

    def take(self, keep) -> "Inputs":
        return Inputs(self.x[keep], self.sequence[keep], self.anchor[keep], self.names)


def prepare(table: pd.DataFrame, feeds: list[str]) -> pd.DataFrame:
    """Fill unknown feed with the average of the 30 days before it."""
    out = table.copy()
    past = out[feeds].rolling(30, min_periods=1).mean().shift(1).ffill().fillna(0)
    out[feeds] = out[feeds].fillna(past)
    return out


def target(table: pd.DataFrame, horizon: int) -> np.ndarray:
    gas = table["gas_m3"]
    if horizon > 1:
        gas = gas.rolling(7, min_periods=5).mean()
    return gas.shift(-horizon).to_numpy(float)


def feed_plan(table, feeds, rows, horizon, known: bool = True) -> np.ndarray:
    """Tonnes for the days after each row, shape (horizon, rows, feeds).

    known=True   the plan is what the plant really fed
    known=False  nobody knows the plan, so the last 7-day average is repeated
    """
    feed = table[feeds].to_numpy(float)
    if known:
        days = np.asarray(rows) + np.arange(1, horizon + 1)[:, None]
        return feed[days]
    mean = table[feeds].rolling(7, min_periods=1).mean().to_numpy(float)[rows]
    return np.repeat(mean[None], horizon, axis=0)


class Forecaster:
    """learner: 'ridge', 'forest', 'lstm' or None (anchor only)."""

    def __init__(self, feeds, horizon, learner="ridge", mechanistic=True):
        self.feeds, self.horizon = list(feeds), horizon
        self.learner_name, self.mechanistic = learner, mechanistic

    # ---------------------------------------------------------------- inputs
    def inputs(self, table, rows, plan, factor: float = 1.0) -> Inputs:
        rows = np.asarray(rows)
        gas = table["gas_m3"]
        filled = gas.ffill(limit=7)
        feed = table[self.feeds]
        columns = {
            "gas_last": filled,
            "gas_7d": gas.rolling(7, min_periods=4).mean(),
            "gas_28d": gas.rolling(28, min_periods=14).mean(),
        }
        columns = {k: v.to_numpy(float)[rows] for k, v in columns.items()}
        channels = [filled.to_numpy(float)] + [feed[f].to_numpy(float) for f in self.feeds]

        if self.mechanistic:
            model = self.digestion
            now = model.simulate(feed)
            normal = gas.where(table["status"] == "ok")
            bias = (normal - now).rolling(14, min_periods=5).mean().to_numpy(float)[rows]
            ahead = model.project(model.stores(feed)[rows], plan, factor)
            expected = ahead[-7:].mean(axis=0)
            columns["equation"] = expected
            columns["equation_change"] = expected - now.rolling(7).mean().to_numpy(float)[rows]
            columns["equation_bias"] = bias
            channels.append(now.to_numpy(float))
            anchor = expected + bias
        else:
            past = feed.rolling(14, min_periods=7).mean().to_numpy(float)[rows]
            for j, name in enumerate(self.feeds):
                columns[f"past_{name}"] = past[:, j]
                columns[f"plan_{name}"] = plan[:, :, j].mean(axis=0)
                if self.horizon > 7:
                    columns[f"plan_last7_{name}"] = plan[-7:, :, j].mean(axis=0)
            anchor = columns["gas_last" if self.horizon == 1 else "gas_7d"]

        history = np.stack(channels, axis=1)
        days = rows[:, None] + np.arange(1 - cfg.SEQUENCE_DAYS, 1)
        sequence = np.where((days >= 0)[..., None], history[np.maximum(days, 0)], np.nan)
        return Inputs(np.column_stack(list(columns.values())), sequence, anchor, list(columns))

    # ---------------------------------------------------------------- train
    def fit(self, table: pd.DataFrame, plan_known: bool = True):
        """Train on a table that ends on the last day known."""
        table = prepare(table, self.feeds)
        if self.mechanistic:
            normal = table["gas_m3"].where(table["status"] == "ok")
            self.digestion = DigestionModel(self.feeds).fit(table[self.feeds], normal)
        if self.learner_name is None:
            return self
        rows = np.arange(cfg.BURN_IN_DAYS, len(table) - self.horizon)
        plan = feed_plan(table, self.feeds, rows, self.horizon, plan_known)
        data = self.inputs(table, rows, plan)
        y = target(table, self.horizon)[rows]
        keep = data.usable() & np.isfinite(y)
        data, y = data.take(keep), y[keep]
        self.learner = make_learner(self.learner_name, gap=self.horizon)
        self.learner.fit(data, y - data.anchor)
        return self

    # ---------------------------------------------------------------- use
    def predict(self, table, rows, plan, factor: float = 1.0) -> np.ndarray:
        """Forecast for each row. Rows without enough history give NaN."""
        data = self.inputs(prepare(table, self.feeds), rows, plan, factor)
        out, keep = np.full(len(data.x), np.nan), data.usable()
        if keep.any():
            data = data.take(keep)
            correction = 0.0 if self.learner_name is None else self.learner.predict(data)
            out[keep] = np.maximum(data.anchor + correction, 0.0)
        return out

    def predict_plans(self, history, plans, factor: float = 1.0) -> np.ndarray:
        """Forecast several feed plans from the last day of history.

        plans has shape (plans, horizon, feeds).
        """
        plans = np.asarray(plans, dtype=float)
        rows = np.full(len(plans), len(history) - 1)
        return self.predict(history, rows, plans.transpose(1, 0, 2), factor)
