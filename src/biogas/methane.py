"""Methane share of the gas and methane volume.

No model tested on these datasets beat a plain recent average for the methane share, so
the estimate is the average of the last days. The window is chosen on the first half of
the data and scored on the second half.

Hebei has a measured methane share. Hainan has none: its purified gas divided by its raw
gas is used as a stand-in. Methane lost during purification is not counted there, so the
Hainan value is a low estimate.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import settings as cfg

WINDOWS = (1, 7, 14, 28)


def share_pct(table: pd.DataFrame) -> pd.Series:
    if "methane_pct" in table:
        return table["methane_pct"]
    return table["biocng_ratio"] * cfg.BIOCNG_PURITY * 100


def estimate(share: pd.Series, window: int) -> pd.Series:
    """Average of the last `window` days, known at the end of each day."""
    if window == 1:
        return share.ffill(limit=7)
    return share.rolling(window, min_periods=max(window // 3, 2)).mean()


def future_share(share: pd.Series, horizon: int) -> pd.Series:
    if horizon > 1:
        share = share.rolling(7, min_periods=5).mean()
    return share.shift(-horizon)


def test_windows(table: pd.DataFrame, horizon: int) -> tuple[pd.DataFrame, int]:
    """Mean error in percentage points per window, and the window chosen."""
    share = share_pct(table)
    truth = future_share(share, horizon)
    guesses = pd.DataFrame({w: estimate(share, w) for w in WINDOWS})
    keep = truth.notna() & guesses.notna().all(axis=1)
    error = guesses[keep].sub(truth[keep], axis=0).abs()
    half = len(error) // 2
    # Targets of the last `horizon` days before the split reach into the second half.
    first, second = error.iloc[: half - horizon].mean(), error.iloc[half:].mean()
    result = pd.DataFrame({"first_half": first, "second_half": second})
    result.index.name = "window_days"
    return result, int(first.idxmin())


def volume(gas_m3, methane_share_pct):
    return np.asarray(gas_m3) * np.asarray(methane_share_pct) / 100
