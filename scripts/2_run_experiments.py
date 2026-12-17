"""Step 2. Test every model in time order on both plants and save all forecasts.

Takes about 10-20 minutes on 8 cores. Results go to results/.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd
from joblib import Parallel, delayed

from biogas import data
from biogas import evaluate as ev
from biogas import settings as cfg

RESULTS = data.ROOT / "results"
BLOCK_DAYS = {"hainan": 60, "hebei": 30}  # Hebei is shorter


def run(plant, horizon, plan_known):
    import torch

    torch.set_num_threads(1)
    table, feeds = data.load(plant)
    out = ev.rolling_forecasts(table, feeds, horizon, plan_known, BLOCK_DAYS[plant])
    out = ev.add_stacking(out, ev.SINGLE_ML, "stacked_ml")
    out = ev.add_stacking(out, list(ev.MODELS), "stacked_all")
    key = {"plant": plant, "horizon": horizon, "feed_plan": "known" if plan_known else "unknown"}
    name = f"{plant}_h{horizon}_{key['feed_plan']}.csv"
    out.to_csv(RESULTS / "forecasts" / name)

    models = ["baseline", *ev.MODELS, "stacked_ml", "stacked_all"]
    score = ev.scores(out, models).rename_axis("model").reset_index()
    normal = ev.scores(out[~out["stop_in_target"]], models)["error_pct"]
    score["error_pct_without_stops"] = score["model"].map(normal)
    best_ml = score.set_index("model").loc[ev.SINGLE_ML, "error_pct"].idxmin()
    gains = []
    for model in models[1:]:
        for reference in ["baseline", best_ml]:
            if model != reference:
                gains.append(
                    {**key, "model": model, "against": reference, **ev.gain(out, model, reference)}
                )
    print("done", name, flush=True)
    return score.assign(**key), pd.DataFrame(gains)


if __name__ == "__main__":
    (RESULTS / "forecasts").mkdir(parents=True, exist_ok=True)
    jobs = [(p, h, k) for p in BLOCK_DAYS for h in cfg.HORIZONS for k in (True, False)]
    parts = Parallel(n_jobs=min(7, os.cpu_count() or 1))(delayed(run)(*job) for job in jobs)
    order = ["plant", "feed_plan", "horizon", "model"]
    scores = pd.concat([p[0] for p in parts])
    scores = scores[order + [c for c in scores if c not in order]]
    scores.to_csv(RESULTS / "scores.csv", index=False)
    pd.concat([p[1] for p in parts]).to_csv(RESULTS / "gains.csv", index=False)
    table = scores.pivot_table(
        index=["plant", "feed_plan", "model"], columns="horizon", values="error_pct", sort=False
    )
    print(table.round(1).to_string())
