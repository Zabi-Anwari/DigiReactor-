"""Can the sensors be believed, and does the digester give the gas it should?

The limits in control.py only help while the sensors tell the truth. These two checks look for
signs that they do not:

    stuck       a sensor repeats exactly the same value
    gas_check   there is much less gas than the digestion equation expects from the feed

Both work on plain values and keep nothing in memory, so the live system and the simulated
tests use the same code, and a restart changes nothing. Their findings go to
control.check_safety. They are no replacement for a sample taken by hand.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import settings as cfg
from .control import Finding, Reading, drop_faults
from .forecaster import prepare

NAMES = {"temperature_c": "temperature sensor", "ph": "pH sensor", "vfa_mg_l": "acid sensor",
         "vfa_alkalinity": "acid/alkalinity sensor", "gas_m3": "gas meter"}


def is_stuck(count: int, first: datetime, last: datetime) -> bool:
    """Did the newest value come `count` times without any change, from `first` to `last`?"""
    return count >= cfg.STUCK_VALUES and last - first >= timedelta(hours=cfg.STUCK_HOURS)


def stuck_findings(stuck: dict[str, float]) -> list[Finding]:
    """stuck: the value that each stuck sensor repeats"""
    if not stuck:
        return []
    names = " and ".join(f"{NAMES[sensor]} (always {value:g})" for sensor, value in stuck.items())
    return [Finding("hold", f"probably stuck: {names}")]


@dataclass(frozen=True)
class GasCheck:
    low: bool = False
    very_low: bool = False
    unknown: bool = False  # no gas values in the last days, so the check cannot see anything
    share: float | None = None  # gas of the last days against the usual gas for this feed


def _calling(share: np.ndarray, limits: tuple[float, float]) -> bool:
    """Is a call open at the end? It begins below the first limit and ends above the second one."""
    calling, calm = False, 0
    for now in share[np.isfinite(share)]:  # unknown gas changes nothing
        if not calling:
            calling, calm = bool(now < limits[0]), 0
        else:
            calm = calm + 1 if now > limits[1] else 0
            calling = calm < cfg.GAS_CALM_DAYS
    return calling


def gas_check(history: pd.DataFrame, model) -> GasCheck:
    """Compare the gas of every day with the gas the digestion equation expects from the feed.

    share = (gas / expected, last 2 days) / (gas / expected, usual)
    usual = the middle value from five weeks to one week before, so a weaker feed or a small
            error of the equation becomes normal after some weeks.
    """
    if history.empty:  # a new digester without a closed day: nothing to compare yet
        return GasCheck(unknown=True)
    table = prepare(history, model.feeds)
    expected = model.digestion.simulate(table[model.feeds]).to_numpy()
    gas = history["gas_m3"].to_numpy(float)
    # Almost no feed left in the tank: nothing to compare.
    enough = expected > cfg.GAS_CHECK_SMALLEST * expected[-cfg.USUAL_DAYS:].max()
    ratio = pd.Series(np.where(enough, gas / np.maximum(expected, 1e-9), np.nan))
    usual = ratio.rolling(28, min_periods=10).median().shift(7)
    share = (ratio.rolling(cfg.GAS_CHECK_DAYS).mean() / usual).to_numpy()
    watched = share[cfg.BURN_IN_DAYS:]
    return GasCheck(_calling(watched, cfg.GAS_LOW), _calling(watched, cfg.GAS_VERY_LOW),
                    bool(np.isnan(gas[-cfg.GAS_CHECK_DAYS:]).all()),
                    float(share[-1]) if np.isfinite(share[-1]) else None)


def gas_findings(check: GasCheck, reading: Reading) -> list[Finding]:
    """What too little gas means depends on what the safety sensors can still tell.

    pH and acids known    keep the feed and take a sample. With very little gas feed less, because
                          both sensors may be wrong
    one of them missing   feed less
    both missing          no feed, because nothing says that all is well

    Chosen on simulated digesters, and on how often it calls at a real plant that never failed
    (README, "When sensors or the connection fail").
    """
    found = []
    if check.unknown:
        found.append(Finding("hold", f"no gas values for {cfg.GAS_CHECK_DAYS} days"))
    clean, _ = drop_faults(reading)
    missing = (clean.ph is None) + (clean.vfa_alkalinity is None)
    if check.low or check.very_low:
        level = "stop" if missing == 2 else "reduce" if missing or check.very_low else "hold"
        share = "" if check.share is None else f" ({check.share:.0%} of the usual gas for this feed)"
        # A call ends some days after the gas is back, so the share can look good already.
        still = check.share is not None and check.share >= cfg.GAS_LOW[0]
        what = "the gas was much too low and is not safe yet" if still else "much less gas than expected"
        found.append(Finding(level, f"{what}{share}. Take a sample by hand and measure pH and acids"))
    return found
