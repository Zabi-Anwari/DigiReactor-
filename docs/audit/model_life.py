"""REAL DATA. The forecast over the life of a plant, on Hainan. (plan, section 6)

first-year   how many days of data does a new plant need, and which model is best until then?
ageing       does a model that is never trained again get worse?
plan         what if the plant does not follow its feed plan exactly?

Inside one comparison the test days are always the same, and nothing is trained on later days.

    python docs/audit/model_life.py first-year ageing plan          about 8 minutes
"""
import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
warnings.filterwarnings("ignore")
import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from biogas import data
from biogas import settings as cfg
from biogas.forecaster import Forecaster, feed_plan, prepare, target

table, feeds = data.load("hainan")
table = prepare(table, feeds)
DAYS, FIRST, STEP = len(table), 365, 60
# name: learner, uses the digestion equation
MODELS = {"equation alone": (None, True), "regression alone": ("ridge", False), "hybrid": ("ridge", True)}


def stays_the_same(horizon) -> np.ndarray:
    gas = table["gas_m3"]
    return (gas.ffill(limit=7) if horizon == 1 else gas.rolling(7, min_periods=4).mean()).to_numpy(float)


def scored(forecast, rows, horizon) -> pd.DataFrame:
    out = pd.DataFrame({"row": rows, "truth": target(table, horizon)[rows], "forecast": forecast,
                        "same": stays_the_same(horizon)[rows]})
    return out[np.isfinite(out).all(axis=1)]


def test(horizon, length=None, every=STEP, kind="hybrid") -> pd.DataFrame:
    """Train again every `every` days (None: only once) on the last `length` days (None: all earlier days)."""
    parts = []
    for start in range(FIRST, DAYS - horizon, every or DAYS):
        rows = np.arange(start, min(start + (every or DAYS), DAYS - horizon))
        begin = 0 if length is None else start - length
        model = Forecaster(feeds, horizon, *MODELS[kind]).fit(table.iloc[begin:start])
        forecast = model.predict(table.iloc[begin:], rows - begin, feed_plan(table, feeds, rows, horizon))
        parts.append(scored(forecast, rows, horizon))
    return pd.concat(parts)


def error(days, column="forecast", use=None, part=(0, DAYS)) -> float:
    days = days[days["row"].isin(use) if use is not None else slice(None)]
    days = days[days["row"].between(part[0], part[1] - 1)]
    return (days[column] - days["truth"]).abs().mean() / days["truth"].mean() * 100


def compare(title, variants, parts=None):
    """One row per variant, one column per horizon. Only days that every variant could forecast."""
    jobs = [(h, name) for h in cfg.HORIZONS for name in variants]
    results = dict(zip(jobs, Parallel(n_jobs=6)(delayed(test)(h, **variants[name]) for h, name in jobs)))
    out = {}
    for h in cfg.HORIZONS:
        mine = {name: results[h, name] for name in variants}
        use = set.intersection(*(set(days["row"]) for days in mine.values()))
        for label, part in (parts or {"": (0, DAYS)}).items():
            for name, days in mine.items():
                out[h, name + label] = error(days, use=use, part=part)
            out[h, "stays the same" + label] = error(days, "same", use, part)
        out[h, "test days"] = len(use)
    order = list(dict.fromkeys(name for _, name in out))
    print(f"\n{title}\n" + pd.Series(out).unstack(0).loc[order].round(1).to_string())


def follow_the_plan():
    """Trained until March 2016, tested from April to August 2016, as in the replay."""
    start, out = table.index.get_loc(pd.Timestamp(cfg.REPLAY_UNTIL)) + 1, {}
    for h in cfg.HORIZONS:
        rows = np.arange(start, DAYS - h)
        model, real = Forecaster(feeds, h).fit(table.iloc[:start]), feed_plan(table, feeds, rows, h)

        def off(plan, model=model):
            return error(scored(model.predict(table, rows, plan), rows, h))

        out[h, "plan followed exactly"] = off(real)
        for spread in (0.2, 0.5):
            tries = []
            for seed in range(5):
                factor = np.random.default_rng(seed).normal(1, spread, DAYS + 1).clip(0)
                tries.append(off(real * factor[rows + np.arange(1, h + 1)[:, None]][..., None]))
            out[h, f"every day {spread:.0%} off at random"] = np.mean(tries)
        for factor in (0.8, 0.9, 1.1, 1.2):
            out[h, f"plan is always {factor - 1:+.0%} against the feed"] = off(real * factor)
        out[h, "only the average of the coming days is known"] = off(np.repeat(real.mean(axis=0)[None], h, axis=0))
        blind = Forecaster(feeds, h).fit(table.iloc[:start], plan_known=False)
        out[h, "no plan"] = off(feed_plan(table, feeds, rows, h, False), blind)
        out[h, "stays the same"] = error(scored(model.predict(table, rows, real), rows, h), "same")
    order = list(dict.fromkeys(name for _, name in out))
    print("\nFeed plan not followed, error in %\n" + pd.Series(out).unstack(0).loc[order].round(1).to_string())


if __name__ == "__main__":
    began = time.time()
    if "first-year" in sys.argv:
        compare("Error in % by days of own data",
                {f"{n or 'all'} days, {kind}": {"length": n, "kind": kind}
                 for n in (75, 90, 120, 150, 180, 240, 300, 365, None) for kind in MODELS})
    if "ageing" in sys.argv:
        compare("Hybrid: error in % by how often it is trained again",
                {"never" if n is None else f"every {n} days": {"every": n} for n in (None, 60, 30, 7)},
                {"": (0, DAYS), ", more than a year later": (730, DAYS)})
    if "plan" in sys.argv:
        follow_the_plan()
    print(f"{time.time() - began:.0f} s")
