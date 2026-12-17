"""Closed-loop test: the controller's advice really changes what a simulated digester is fed.

Every day the controller sees only what a real plant would see (measured gas, feed, pH,
temperature, acids) and decides the feed of the next day. The digester (digester.py) reacts,
and its new gas is what the controller sees the day after.

No two test plants are the same, and none is the plant the model was trained on: feed
strength, tank size and buffer are drawn at random for every plant.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

from . import control, health
from . import settings as cfg
from .data import FEED_SPEED, ROOT, load
from .digester import ACID_SHARE, Digester, Plant
from .forecaster import prepare

DAYS = 120
WARM_UP = 400  # days of real Hainan feed before the test starts
FITTED = ROOT / "results" / "closed_loop" / "digester.json"
HISTORY_DAYS = 200  # what the controller is shown, as in the live system
NORMAL_TEMP = 36.5
GOOD = control.Reading(NORMAL_TEMP, 7.4, 1000.0, 0.15)  # what a controller without safety believes


# ================================================================ the simulated plant
def _acids(feeds) -> dict[str, float]:
    """Stored wet waste has already turned partly into acids, fibrous feed has not."""
    return {f: ACID_SHARE if FEED_SPEED[f] == "fast" else 0.0 for f in feeds}


def run_plant(plant: Plant, feed: pd.DataFrame, steps: int = 24) -> tuple[np.ndarray, Digester]:
    digester = Digester(plant, steps=steps)
    return np.array([digester.day(day) for day in feed.to_dict("records")]), digester


def fit_plant(until: str = cfg.REPLAY_UNTIL) -> tuple[Plant, dict]:
    """Fit the five feed strengths to the Hainan gas, then check them on the days after."""
    table, feeds = load("hainan")
    table = prepare(table, feeds)
    weekly = table["gas_m3"].where(table["status"] == "ok").rolling(7, min_periods=5).mean().to_numpy()
    cut = len(table[:until])

    def weekly_gas(strengths, days, steps):
        plant = Plant(dict(zip(feeds, strengths)), _acids(feeds))
        gas, _ = run_plant(plant, table[feeds].iloc[:days], steps)
        return plant, pd.Series(gas).rolling(7).mean().to_numpy()

    def miss(strengths):
        gap = (weekly_gas(strengths, cut, 6)[1] - weekly[:cut])[60:]
        return gap[np.isfinite(gap)] / 1e4

    start = [100.0] * len(feeds)
    best = least_squares(miss, start, bounds=(0, 600), diff_step=0.02, max_nfev=30).x
    plant, gas = weekly_gas(best, len(table), 24)
    checks = {}
    for name, part in (("fitted", slice(60, cut)), ("unseen", slice(cut, None))):
        real, made = weekly[part], gas[part]
        use = np.isfinite(real) & np.isfinite(made)
        real, made = real[use], made[use]
        checks[name] = {
            "error_pct": float(np.abs(made - real).mean() / real.mean() * 100),
            "r2": float(1 - ((made - real) ** 2).sum() / ((real - real.mean()) ** 2).sum()),
        }
    return plant, checks


def hainan_plant() -> Plant:
    """The plant fitted to Hainan. Step 8 saves it. Without that file it is fitted now."""
    if not FITTED.exists():
        save_plant(*fit_plant())
    solids = json.loads(FITTED.read_text())["solids_kg_per_tonne"]
    return Plant(solids, _acids(solids))


def save_plant(plant: Plant, checks: dict):
    FITTED.parent.mkdir(parents=True, exist_ok=True)
    FITTED.write_text(json.dumps({"solids_kg_per_tonne": plant.solids, **checks}, indent=2))


def simulated_past(until: str = cfg.REPLAY_UNTIL) -> tuple[pd.DataFrame, Digester]:
    """Hainan with its real feed but the gas of the simulated digester, and that digester."""
    table, feeds = load("hainan")
    table, plant = prepare(table, feeds)[:until], hainan_plant()
    gas, digester = run_plant(plant, table[feeds])
    gas = gas * np.random.default_rng(0).normal(1, 0.03, len(gas))
    ratio = plant.methane_share / cfg.BIOCNG_PURITY
    return table.assign(gas_m3=gas, biocng_m3=gas * ratio, biocng_ratio=ratio, status="ok"), digester


def vary(plant: Plant, rng: np.random.Generator) -> Plant:
    """Another plant of the same kind."""
    size = rng.uniform(0.8, 1.25)
    return Plant(
        solids={f: kg * rng.lognormal(0, 0.2) for f, kg in plant.solids.items()},
        acids=plant.acids,
        volume=plant.volume * size,
        flow=plant.flow * size,
        alkalinity=rng.uniform(0.12, 0.18),
    )


# ================================================================ situations
@dataclass(frozen=True)
class Situation:
    """What happens from day to day. Each function takes the day number."""

    text: str
    target: object = lambda day: 1.0  # times the gas of the starting feed
    temp_c: object = lambda day: NORMAL_TEMP
    health: object = lambda day: 1.0  # growth of methane formers
    strength: object = lambda day: 1.0  # digestible solids in the delivered feed
    gas_seen: object = lambda day: True
    ph_seen: object = lambda day: True
    mix: object = lambda day: None  # share of each feed, None: the controller's mix is delivered
    stuck: tuple[str, ...] = ()  # sensors that repeat their value of the first day for ever
    wrong: tuple[str, ...] = ()  # sensors that always show a healthy digester, but not stuck


@lru_cache
def _real_mix() -> np.ndarray:
    """Share of each feed in what Hainan really fed after the training period, 7-day average."""
    table, feeds = load("hainan")
    week = prepare(table, feeds)[feeds].rolling(7).mean()
    week = week[pd.Timestamp(cfg.REPLAY_UNTIL) + pd.Timedelta(days=1):]
    return week.div(week.sum(axis=1), axis=0).to_numpy()


def _between(first, last, inside, outside):
    return lambda day: inside if first <= day < last else outside


SITUATIONS = {
    "normal": Situation(
        "Target up 20 % on day 40, down to 10 % below the start on day 80",
        target=lambda day: 1.0 if day < 40 else 1.2 if day < 80 else 0.9),
    "greedy target": Situation(
        "The operator asks for 2.5 times the gas", target=lambda day: 2.5),
    "changing deliveries": Situation(
        "The plant gets the mix that Hainan really got, the controller only sets the tonnes",
        mix=lambda day: _real_mix()[day]),
    "strong feed": Situation(
        "Deliveries from day 40 hold 60 % more digestible matter and nobody says so",
        strength=_between(40, DAYS, 1.6, 1.0)),
    "sick bacteria": Situation(
        "Something in the feed slows the methane formers to 35 % from day 40 to 70",
        health=_between(40, 70, 0.35, 1.0)),
    "bacteria badly hurt": Situation(
        "The methane formers almost stop (20 %) from day 40 to 70",
        health=_between(40, 70, 0.2, 1.0)),
    "heater failure": Situation(
        "The tank cools to 27 C from day 40 and is warm again after day 70",
        temp_c=lambda day: float(np.interp(day, [40, 50, 60, 70], [NORMAL_TEMP, 27, 27, NORMAL_TEMP]))),
    "sensors fail": Situation(
        "No gas meter from day 40 to 50, no pH from day 60 to 70, target up 20 % on day 40",
        target=lambda day: 1.0 if day < 40 else 1.2,
        gas_seen=_between(40, 50, False, True), ph_seen=_between(60, 70, False, True)),
}


# ================================================================ controllers
class Constant:
    """No control: always the feed of the first day."""

    def __init__(self, feeds):
        self.feeds, self.feed = feeds, None

    def __call__(self, history, reading, target):
        if self.feed is None:
            self.feed = history[self.feeds].iloc[-7:].mean().to_numpy(float)
        return self.feed


class SimpleRule:
    """No model: change the feed by as much as the gas of the last week is off target.

    Safety rules, step limit, ramp and highest load are the same as in the project's
    controller, so the only difference between the two is the model.
    """

    def __init__(self, feeds, max_tonnes_day):
        self.feeds, self.max_tonnes_day = feeds, max_tonnes_day

    def __call__(self, history, reading, target):
        step, level = cfg.MAX_FEED_STEP, control.check_safety(reading).level
        recent, restart = control.base_load(history, self.feeds, level)
        if level == "stop" or recent.sum() == 0:
            return np.zeros(len(self.feeds))
        gas = history["gas_m3"].iloc[-7:].mean()
        wanted = target / gas - 1 if gas > 0 else 0.0
        highest = {"normal": step, "hold": 0.0, "reduce": -step}[level]
        highest = max(min(highest, self.max_tonnes_day / recent.sum() - 1), -step)
        change = np.clip(wanted, -step, highest)
        start = 1.0 if restart else control.ramp_start(history, self.feeds, level)
        return control.make_plans(recent, 1, np.array([change]), start)[0, 0]


class Hybrid:
    """The project's controller, exactly as the live system uses it."""

    def __init__(self, bundle, safety=True, gas_check=True):
        self.bundle, self.safety, self.gas_check = bundle, safety, safety and gas_check

    def __call__(self, history, reading, target):
        model = self.bundle.models["known"]
        findings = health.gas_findings(health.gas_check(history, model), reading) if self.gas_check else []
        advice = control.advise(
            model, history, reading if self.safety else GOOD, target,
            self.bundle.max_tonnes_day, self.bundle.error_range["known"], findings,
        )
        return advice.feed_plan.iloc[0].to_numpy(float)


def _through_sensors(reading: control.Reading, situation: Situation, before: list) -> control.Reading:
    """What faulty sensors show, and what is left of it after the check for stuck sensors."""
    first = before[0] if before else reading
    shown = replace(reading, **{n: getattr(first, n) for n in situation.stuck},
                    **{n: getattr(GOOD, n) * (1 + 0.01 * np.sin(7.0 * len(before))) for n in situation.wrong})
    before.append(shown)
    gone = {}
    for name, value in vars(shown).items():
        count = 0
        while count < len(before) and value is not None and getattr(before[-1 - count], name) == value:
            count += 1
        if health.is_stuck(count, pd.Timestamp(0), pd.Timestamp(0) + pd.Timedelta(days=count - 1)):
            gone[name] = None
    return replace(shown, **gone)


# ================================================================ one run
@dataclass
class Start:
    """A plant that has been running on real feed, ready for a test."""

    digester: Digester
    history: pd.DataFrame
    gas: float  # steady gas of the starting feed
    seed: int = field(default=0)


def prepare_start(plant: Plant, seed: int, until: str = cfg.REPLAY_UNTIL) -> Start:
    rng = np.random.default_rng(seed)
    plant = vary(plant, rng)
    table, feeds = load("hainan")
    table = prepare(table, feeds)[:until].iloc[-WARM_UP:]
    gas, digester = run_plant(plant, table[feeds])
    history = table[feeds].assign(gas_m3=gas * rng.normal(1, 0.03, len(gas)), status="ok")
    steady, feed = digester.copy(), history[feeds].iloc[-7:].mean().to_dict()
    for _ in range(100):
        level = steady.day(feed)
    return Start(digester, history, level, seed)


def run(start: Start, situation: Situation, controller, feeds) -> pd.DataFrame:
    """Let the controller run the plant and return what really happened, day by day."""
    rng = np.random.default_rng(1000 + start.seed)  # the same luck for every controller
    digester, history = start.digester.copy(), start.history.copy()
    temp, rows, seen_before = NORMAL_TEMP, [], []
    for day in range(DAYS):
        # What the plant can measure at the end of the day before
        luck = rng.normal(size=6)
        reading = control.Reading(
            temperature_c=temp + 0.2 * luck[0],
            ph=digester.ph(temp) + 0.03 * luck[1] if situation.ph_seen(day) else None,
            vfa_mg_l=1000 * digester.acids * (1 + 0.05 * luck[2]),
            vfa_alkalinity=digester.acid_ratio() * (1 + 0.05 * luck[3]),
        )
        reading = _through_sensors(reading, situation, seen_before)
        target = situation.target(day) * start.gas
        tonnes = np.maximum(controller(history.iloc[-HISTORY_DAYS:], reading, target), 0)
        if (mix := situation.mix(day)) is not None:
            tonnes = tonnes.sum() * mix

        # What then happens
        temp = situation.temp_c(day)
        strength = situation.strength(day) * np.exp(0.1 * luck[4])
        gas = digester.day(dict(zip(feeds, tonnes)), temp, situation.health(day), strength)
        seen = gas * (1 + 0.03 * luck[5]) if situation.gas_seen(day) else np.nan
        date = history.index[-1] + pd.Timedelta(days=1)
        history.loc[date, [*feeds, "gas_m3"]] = [*tonnes, seen]
        history.loc[date, "status"] = "ok"
        rows.append({
            "day": day, "target": target, "gas": gas, "tonnes": tonnes.sum(), "ph": digester.ph(temp),
            "acids": digester.acids, "safety": control.check_safety(reading).level,
        })
    return pd.DataFrame(rows).set_index("day")


def score(result: pd.DataFrame, start: Start) -> dict:
    """Weekly average of the true gas against the target, and how close it came to a crash."""
    before = start.history["gas_m3"].iloc[-6:]
    weekly = pd.concat([before, result["gas"]]).rolling(7).mean().iloc[6:].to_numpy()
    load = result["tonnes"].rolling(7).mean()
    off = np.abs(weekly - result["target"])[7:]
    return {
        "error_pct": off.mean() / result["target"][7:].mean() * 100,
        "days_within_10_pct": (off <= 0.1 * result["target"][7:]).mean() * 100,
        "lowest_ph": result["ph"].min(),
        "days_ph_below_6_5": int((result["ph"] < cfg.PH_LIMIT[0]).sum()),
        "highest_acids_mg_l": result["acids"].max() * 1000,
        "crashed": bool(result["gas"].iloc[-14:].mean() < 0.3 * start.gas),
        "tonnes_day": result["tonnes"].mean(),
        "gas_m3_day": result["gas"].mean(),
        "largest_day_change_pct": result["tonnes"].pct_change().abs().max() * 100,
        "largest_week_rise_pct": load.pct_change(7).max() * 100,
    }
