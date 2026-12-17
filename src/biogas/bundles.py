"""Trained models packed with everything needed to use them.

For each horizon a bundle holds two models, because they were tested separately:
    known     the feed plan for the coming days is given
    unknown   no plan is given, so the last 7-day average feed is assumed to continue
"""
from __future__ import annotations

from dataclasses import dataclass

import joblib
import pandas as pd

from . import settings as cfg
from .data import ROOT, load
from .evaluate import MODELS
from .forecaster import Forecaster

FOLDER = ROOT / "models"
PLANS = ("known", "unknown")


@dataclass
class Bundle:
    horizon: int
    name: str
    models: dict[str, Forecaster]
    error_range: dict[str, tuple[float, float]]  # actual / forecast, 10 % and 90 %
    max_tonnes_day: float
    trained_until: str


def train(horizon: int, until: str | None = None) -> Bundle:
    """Train on Hainan up to and including the day `until` (None: all days)."""
    table, feeds = load("hainan")
    table = table[:until]
    last_day = table.index[-1]
    learner, mechanistic = MODELS[cfg.FINAL_MODEL]
    models, ranges = {}, {}
    for plan in PLANS:
        model = Forecaster(feeds, horizon, learner, mechanistic)
        models[plan] = model.fit(table, plan_known=plan == "known")
        path = ROOT / "results" / "forecasts" / f"hainan_h{horizon}_{plan}.csv"
        test = pd.read_csv(path, parse_dates=["target_day"])
        test = test[test["scored"] & ~test["stop_in_target"] & (test["target_day"] <= last_day)]
        low, high = (test["truth"] / test[cfg.FINAL_MODEL]).quantile([0.1, 0.9])
        ranges[plan] = (float(low), float(high))
    load_week = table[feeds].sum(axis=1).rolling(7).mean()
    return Bundle(
        horizon, cfg.FINAL_MODEL, models, ranges,
        float(load_week.quantile(0.95)), str(last_day.date()),
    )


def save(bundle: Bundle, kind: str) -> None:
    (FOLDER / kind).mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, FOLDER / kind / f"h{bundle.horizon}.joblib")


def load_all(kind: str) -> dict[int, Bundle]:
    """Load the 'final' or 'replay' models."""
    paths = {h: FOLDER / kind / f"h{h}.joblib" for h in cfg.HORIZONS}
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        raise FileNotFoundError(f"Run scripts/5_train_final_model.py first. Missing: {missing}")
    return {h: joblib.load(p) for h, p in paths.items()}
