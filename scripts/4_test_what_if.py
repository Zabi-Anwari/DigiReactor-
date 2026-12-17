"""Step 4. Ask each model: what if the plant feeds 15 % or 30 % more?

A control layer needs believable answers, not only accurate forecasts. The same mix fed
30 % more cannot give more than about 30 % more gas, and it should not give less gas.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from biogas import data
from biogas.evaluate import MODELS
from biogas.forecaster import Forecaster, feed_plan, prepare

HORIZON, EXTRA = 14, (0.15, 0.30)


def ask(name, start, stop):
    import torch

    torch.set_num_threads(1)
    table, feeds = data.load("hainan")
    table = prepare(table, feeds)
    learner, mechanistic = MODELS[name]
    model = Forecaster(feeds, HORIZON, learner, mechanistic).fit(table.iloc[:start])
    rows = np.arange(start, min(stop, len(table) - HORIZON), 5)
    plan = feed_plan(table, feeds, rows, HORIZON)
    usual = model.predict(table, rows, plan)
    fed = (plan.sum(axis=(0, 2)) / HORIZON >= 5) & (usual > 500)  # skip idle periods
    out = []
    for extra in EXTRA:
        change = model.predict(table, rows, plan * (1 + extra)) / usual - 1
        out.append(pd.DataFrame({"model": name, "extra": extra, "change": change[fed]}))
    return pd.concat(out)


if __name__ == "__main__":
    days = len(data.load("hainan")[0])
    jobs = [(m, s, s + 60) for m in MODELS for s in range(days // 2, days - HORIZON, 60)]
    answers = pd.concat(Parallel(n_jobs=min(7, os.cpu_count() or 1))(delayed(ask)(*j) for j in jobs))
    rows = []
    for (extra, name), part in answers.groupby(["extra", "model"], sort=False):
        change = part["change"].dropna()
        rows.append(
            {"extra_feed_pct": extra * 100, "model": name,
             "median_gas_change_pct": change.median() * 100,
             "impossible_pct": ((change < 0) | (change > extra * 1.05)).mean() * 100,
             "questions": len(change)}
        )
    out = pd.DataFrame(rows)
    out.to_csv(data.ROOT / "results" / "what_if.csv", index=False)
    print(out.round(1).to_string(index=False))
