"""First-order digestion model with one store per feedstock.

Each tonne fed enters a store. Every day part of the store is digested into gas and
part leaves with the digestate:

    digested = store * (1 - exp(-(k*f + 1/HRT))) * k*f / (k*f + 1/HRT)
    gas      = sum over feeds of (yield * digested) + base

k      digestion rate, one value for fast feeds and one for slow feeds (fitted)
yield  m3 of gas per tonne (fitted, never negative)
f      activity factor from temperature and pH, 1 when conditions are normal
HRT    retention time (see settings)
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear

from . import settings as cfg
from .data import FEED_SPEED


def temperature_factor(temp_c):
    """Cardinal temperature model, 0 outside T_MIN..T_MAX and 1 at T_OPT."""
    t = np.asarray(temp_c, dtype=float)
    lo, opt, hi = cfg.T_MIN, cfg.T_OPT, cfg.T_MAX
    ta = (opt - hi) * (opt + lo - 2 * t)
    tb = (opt - lo) * (t - opt)
    with np.errstate(divide="ignore", invalid="ignore"):
        value = (t - hi) * (t - lo) ** 2 / ((opt - lo) * (tb - ta))
    return np.where((t <= lo) | (t >= hi), 0.0, value)


def ph_factor(ph):
    """pH activity factor, scaled so its best value is 1."""
    ph = np.asarray(ph, dtype=float)
    lo, hi = cfg.PH_LOW_HALF, cfg.PH_HIGH_HALF
    return (1 + 2 * 10 ** (0.5 * (lo - hi))) / (1 + 10 ** (ph - hi) + 10 ** (lo - ph))


def activity(temp_c=None, ph=None) -> float:
    factor = 1.0
    if temp_c is not None:
        factor *= float(temperature_factor(temp_c))
    if ph is not None:
        factor *= float(ph_factor(ph))
    return factor


class DigestionModel:
    def __init__(self, feeds: list[str], retention_days: float = cfg.RETENTION_DAYS):
        self.feeds = list(feeds)
        self.washout = 1.0 / retention_days

    # ---- one day of digestion, works on any array whose last axis is feeds
    def _rates(self, k, factor=1.0):
        active = np.asarray(k) * factor
        total = active + self.washout
        kept = np.exp(-total)
        return kept, (1 - kept) * active / total

    def _digested(self, feed: np.ndarray, k) -> np.ndarray:
        kept, share = self._rates(k)
        store, out = np.zeros(feed.shape[1]), np.empty_like(feed)
        for day, amount in enumerate(feed):
            store = store + amount
            out[day] = store * share
            store = store * kept
        return out

    def _k(self, fast, slow):
        return np.array([fast if FEED_SPEED[f] == "fast" else slow for f in self.feeds])

    # ---- fitting
    def fit(self, feed: pd.DataFrame, gas: pd.Series):
        """Fit on the rows given. Rows with missing gas are skipped."""
        x, y = feed[self.feeds].to_numpy(float), gas.to_numpy(float)
        use = np.isfinite(y) & (np.arange(len(y)) >= cfg.BURN_IN_DAYS)
        has_fast = any(FEED_SPEED[f] == "fast" for f in self.feeds)
        best = np.inf
        for fast, slow in itertools.product(cfg.K_FAST if has_fast else (0.0,), cfg.K_SLOW):
            k = self._k(fast, slow)
            a = np.column_stack([self._digested(x, k), np.ones(len(y))])[use]
            upper = np.r_[np.full(len(self.feeds), cfg.MAX_YIELD), np.inf]
            fit = lsq_linear(a, y[use], bounds=(np.zeros(len(upper)), upper))
            if fit.cost < best:
                best, self.k = fit.cost, k
                self.yields, self.base = fit.x[:-1], fit.x[-1]
        return self

    # ---- use
    def simulate(self, feed: pd.DataFrame) -> pd.Series:
        gas = self._digested(feed[self.feeds].to_numpy(float), self.k) @ self.yields
        return pd.Series(gas + self.base, index=feed.index)

    def stores(self, feed: pd.DataFrame) -> np.ndarray:
        """Undigested feed left in the tank at the end of each day."""
        kept, _ = self._rates(self.k)
        x = feed[self.feeds].to_numpy(float)
        store, out = np.zeros(x.shape[1]), np.empty_like(x)
        for day, amount in enumerate(x):
            store = (store + amount) * kept
            out[day] = store
        return out

    def project(self, store: np.ndarray, plan: np.ndarray, factor: float = 1.0) -> np.ndarray:
        """Daily gas for a feed plan.

        store  (..., feeds)        tank content at the issue day
        plan   (days, ..., feeds)  tonnes fed on each coming day
        """
        kept, share = self._rates(self.k, factor)
        store, out = np.array(store, dtype=float), []
        for amount in plan:
            store = store + amount
            out.append((store * share) @ self.yields + self.base * factor)
            store = store * kept
        return np.stack(out)
