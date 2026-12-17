"""Feeding advice: safety rules first, then the smallest feed that meets the gas target.

Only the total amount of feed is changed and the mix stays as it is. The fitted gas
yields of pig manure and other organic waste change too much between periods (see
README) to justify advice on the mix.

The limits come from published sources (see settings). The training data has no usable
temperature, pH or acid values. Scripts 8 and 9 test the rules on simulated digesters and on
the measurements of two real ones.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import settings as cfg
from .forecaster import Forecaster, feed_plan, prepare, target
from .mechanistic import activity

STEPS = np.arange(-15, 16) / 15 * cfg.MAX_FEED_STEP  # -15 % ... +15 % in steps of 1 %
STOP = np.array([-1.0])  # the only step when feeding must stop
RAMP_DAYS = 3  # a change is spread over three days


@dataclass
class Reading:
    """Latest sensor or lab values. None means missing."""

    temperature_c: float | None = None
    ph: float | None = None
    vfa_mg_l: float | None = None
    vfa_alkalinity: float | None = None


@dataclass(frozen=True)
class Finding:
    """Something other than a sensor value that asks for care, from health.py or the live plant."""

    level: str  # hold, reduce or stop
    text: str


@dataclass
class Safety:
    level: str  # normal: any step, hold: no increase, reduce: feed must go down, stop: no feed
    reasons: list[str] = field(default_factory=list)
    confidence: str = "normal"


@dataclass
class Advice:
    feed_change_pct: float
    feed_plan: pd.DataFrame
    gas_m3_day: float
    gas_low: float
    gas_high: float
    target_met: bool | None
    safety: Safety
    options: pd.DataFrame
    restart: bool = False  # feeding begins again after a stop, the change is not against last week


# Values outside these ranges cannot be real for a wet digester: sensor fault.
PLAUSIBLE = {"temperature_c": (0, 80), "ph": (3, 11), "vfa_mg_l": (0, 50000), "vfa_alkalinity": (0, 10)}


# The same limits for display. Outside `normal` the feed is not raised, outside `reduce` it
# must go down, outside `stop` nothing is fed. None means no limit on that side.
LIMITS = {
    "temperature_c": {"normal": (cfg.TEMPERATURE_RANGE[0] - cfg.TEMPERATURE_TOLERANCE,
                                 cfg.TEMPERATURE_RANGE[1] + cfg.TEMPERATURE_TOLERANCE),
                      "reduce": (None, None), "stop": (None, None)},
    "ph": {"normal": (cfg.PH_NORMAL[0], cfg.PH_LIMIT[1]), "reduce": (cfg.PH_STOP, cfg.PH_LIMIT[1]),
           "stop": (cfg.PH_STOP, None)},
    "vfa_mg_l": {"normal": (None, cfg.VFA_LIMIT), "reduce": (None, cfg.VFA_LIMIT), "stop": (None, None)},
    "vfa_alkalinity": {"normal": (None, cfg.VFA_ALKALINITY_STABLE),
                       "reduce": (None, cfg.VFA_ALKALINITY_REDUCE),
                       "stop": (None, cfg.VFA_ALKALINITY_STOP)},
}


def is_alarm(sensor: str, value: float) -> bool:
    """Is this value alone a reason to feed less or nothing?"""
    low, high = LIMITS[sensor]["reduce"]
    return (low is not None and value < low) or (high is not None and value > high)


def drop_faults(reading: Reading) -> tuple[Reading, list[str]]:
    clean, notes = {}, []
    for name, (low, high) in PLAUSIBLE.items():
        value = getattr(reading, name)
        if value is not None and not (low <= value <= high):  # also catches NaN
            notes.append(f"{name} reading {value} is impossible and was ignored")
            value = None
        clean[name] = value
    return Reading(**clean), notes


def check_safety(reading: Reading, findings: Sequence[Finding] = ()) -> Safety:
    reading, notes = drop_faults(reading)
    hold, reduce, stop = [], [], []
    low, high = cfg.TEMPERATURE_RANGE
    slack = cfg.TEMPERATURE_TOLERANCE
    t, ph = reading.temperature_c, reading.ph
    if t is not None and not (low - slack <= t <= high + slack):
        hold.append(f"temperature {t:.1f} C is outside {low - slack:.0f}-{high + slack:.0f} C")
    if ph is not None:
        if ph < cfg.PH_STOP:
            stop.append(f"pH {ph:.2f} is below {cfg.PH_STOP}")
        elif not (cfg.PH_LIMIT[0] <= ph <= cfg.PH_LIMIT[1]):
            reduce.append(f"pH {ph:.2f} is outside {cfg.PH_LIMIT[0]}-{cfg.PH_LIMIT[1]}")
        elif ph < cfg.PH_NORMAL[0]:
            hold.append(f"pH {ph:.2f} is below the normal {cfg.PH_NORMAL[0]}")
    if reading.vfa_mg_l is not None and reading.vfa_mg_l > cfg.VFA_LIMIT:
        reduce.append(f"acids {reading.vfa_mg_l:.0f} mg/L are above {cfg.VFA_LIMIT:.0f}")
    ratio = reading.vfa_alkalinity
    if ratio is not None:
        for found, limit in ((stop, cfg.VFA_ALKALINITY_STOP), (reduce, cfg.VFA_ALKALINITY_REDUCE),
                             (hold, cfg.VFA_ALKALINITY_STABLE)):
            if ratio > limit:
                found.append(f"acid/alkalinity {ratio:.2f} is above {limit}")
                break

    # Acids give the earliest warning, so without them the feed is not raised either.
    names = {"temperature_c": "temperature", "ph": "pH", "vfa_alkalinity": "acid/alkalinity"}
    missing = [name for n, name in names.items() if getattr(reading, n) is None]
    if missing:
        hold.append("no recent reading for " + " and ".join(missing))
    for finding in findings:
        {"hold": hold, "reduce": reduce, "stop": stop}[finding.level].append(finding.text)
    level = "stop" if stop else "reduce" if reduce else "hold" if hold else "normal"
    return Safety(level, notes + stop + reduce + hold, "low" if missing or notes or findings else "normal")


def base_load(table: pd.DataFrame, feeds: list[str], level: str) -> tuple[np.ndarray, bool]:
    """Tonnes of each feed that every change is counted from, and whether this is a restart.

    Normally the average of the last 7 days. After a week without feed that is nothing, and no
    percentage of nothing starts the plant again. Then it is a small share of the usual load,
    but only when every reading is normal.
    """
    week = table[feeds].iloc[-7:].mean().to_numpy(float)
    small = table[feeds].iloc[-cfg.USUAL_DAYS:].mean().to_numpy(float) * cfg.RESTART_SHARE
    restart = bool(level == "normal" and week.sum() < small.sum())
    return (small if restart else week), restart


def make_plans(recent: np.ndarray, horizon: int, steps=STEPS, start: float = 1.0) -> np.ndarray:
    """Daily tonnes for each step, shape (steps, horizon, feeds).

    start   load of the last days as a share of `recent`. The ramp goes on from there, so
            asking for advice every day does not begin the ramp again every day.
    """
    ramp = np.minimum(np.arange(1, horizon + 1) / RAMP_DAYS, 1.0)
    return (start + (1 + steps[:, None] - start) * ramp)[:, :, None] * recent


def ramp_start(table: pd.DataFrame, feeds: list[str], level: str) -> float:
    """Load of the last days against the 7-day average, within the step limit.

    The ramp protects the bacteria from overload. In an alarm it would only delay the cut, so
    the whole cut comes on the first day.
    """
    if level == "stop":
        return 0.0
    if level == "reduce":
        return 1 - cfg.MAX_FEED_STEP
    load = table[feeds].sum(axis=1)
    week = load.iloc[-7:].mean()
    if not week > 0:
        return 1.0
    highest = 1 + cfg.MAX_FEED_STEP if level == "normal" else 1.0
    return float(np.clip(load.iloc[-RAMP_DAYS:].mean() / week, 1 - cfg.MAX_FEED_STEP, highest))


def recent_error(model: Forecaster, table: pd.DataFrame, limits: tuple[float, float]) -> float:
    """Factor that corrects the forecast by part of its own recent error.

    Repeats the forecasts of the last days with the feed that was really given and compares
    them with the gas measured since. A larger error than the tested range (`limits`) is not
    the model's: something is wrong in the tank, and that must not be answered with feed.
    """
    last = len(table) - 1 - model.horizon  # latest issue day with a known outcome
    rows = np.arange(last - cfg.ERROR_DAYS + 1, last + 1)
    if rows[0] < cfg.SEQUENCE_DAYS:
        return 1.0
    normal = table.assign(gas_m3=table["gas_m3"].where(table["status"] == "ok"))
    truth = target(normal, model.horizon)[rows]
    forecast = model.predict(table, rows, feed_plan(table, model.feeds, rows, model.horizon))
    use = np.isfinite(truth) & np.isfinite(forecast) & (forecast > 0)
    if use.sum() < cfg.ERROR_DAYS / 2:
        return 1.0
    ratio = float(np.mean(truth[use] / forecast[use]))
    return 1 + cfg.ERROR_WEIGHT * (float(np.clip(ratio, *limits)) - 1)


def advise(
    model: Forecaster,
    history: pd.DataFrame,
    reading: Reading,
    target_m3_day: float | None = None,
    max_tonnes_day: float = np.inf,
    error_range: tuple[float, float] = (1.0, 1.0),
    findings: Sequence[Finding] = (),
) -> Advice:
    """Choose the feed for the coming days.

    target_m3_day    wanted average gas. None keeps the current feed if it is safe, also when
                     nothing was fed: starting again needs a target.
    max_tonnes_day   highest load the plant has shown it can run on
    error_range      actual/forecast ratios from the time-ordered test (10 %, 90 %). Also the
                     most that the recent error may correct, so the default corrects nothing.
    findings         what the checks of health.py and the live plant found
    """
    feeds = model.feeds
    safety = check_safety(reading, findings)
    table = prepare(history, feeds)
    recent, restart = base_load(table, feeds, safety.level if target_m3_day else "hold")
    steps = STOP if safety.level == "stop" else STEPS
    start = 1.0 if restart else ramp_start(table, feeds, safety.level)
    plans = make_plans(recent, model.horizon, steps, start)
    clean, _ = drop_faults(reading)
    factor = activity(clean.temperature_c, clean.ph)
    gas = model.predict_plans(history, plans, factor) * recent_error(model, table, error_range)
    final_load = plans[:, -1].sum(axis=1)

    options = pd.DataFrame(
        {"feed_change_pct": steps * 100, "tonnes_day": final_load, "gas_m3_day": gas}
    )
    if safety.level == "reduce":
        allowed = steps <= -cfg.MAX_FEED_STEP + 1e-9
    elif safety.level == "hold":
        allowed = steps <= 1e-9
    else:
        allowed = np.ones(len(steps), bool)
    within = final_load <= max_tonnes_day
    if (allowed & within).any():
        allowed = allowed & within
    else:  # already above the highest load: take the largest allowed cut
        allowed = steps <= -cfg.MAX_FEED_STEP + 1e-9
    options["allowed"] = allowed

    choices = np.flatnonzero(allowed)
    if not np.isfinite(gas[choices]).all():
        safety.confidence = "low"
        safety.reasons.append("not enough recent gas data for a forecast")
        target_m3_day = None
    if target_m3_day is None:
        pick, met = choices[np.argmin(np.abs(steps[choices]))], None
    else:
        enough = choices[gas[choices] >= target_m3_day]
        met = len(enough) > 0
        pick = enough[np.argmin(final_load[enough])] if met else choices[np.argmax(gas[choices])]

    days = pd.date_range(history.index[-1] + pd.Timedelta(days=1), periods=model.horizon)
    return Advice(
        feed_change_pct=float(steps[pick] * 100),
        feed_plan=pd.DataFrame(plans[pick], index=days, columns=feeds),
        gas_m3_day=float(gas[pick]),
        gas_low=float(gas[pick] * error_range[0]),
        gas_high=float(gas[pick] * error_range[1]),
        target_met=met,
        safety=safety,
        options=options,
        restart=restart,
    )
