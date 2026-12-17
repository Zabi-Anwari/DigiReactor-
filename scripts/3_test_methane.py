"""Step 3. Test the methane share and the methane volume on both plants."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd

from biogas import data, methane
from biogas import settings as cfg
from biogas.forecaster import target

RESULTS = data.ROOT / "results"
shares, volumes = [], []
for plant in ["hebei", "hainan"]:
    table, _ = data.load(plant)
    share = methane.share_pct(table)
    guess = methane.estimate(share, cfg.METHANE_WINDOW)
    for horizon in cfg.HORIZONS:
        result, chosen = methane.test_windows(table, horizon)
        for window, row in result.iterrows():
            shares.append(
                {"plant": plant, "horizon": horizon, "window_days": window,
                 "error_points": row["second_half"], "chosen_on_first_half": window == chosen}
            )
        # Methane volume: gas forecast times the recent methane share.
        daily = table.assign(gas_m3=methane.volume(table["gas_m3"], share))
        truth = pd.Series(target(daily, horizon), index=table.index)
        test = pd.read_csv(
            RESULTS / "forecasts" / f"{plant}_h{horizon}_known.csv", parse_dates=["issue_day"]
        ).set_index("issue_day")
        test = test[test["scored"]]
        actual, percent = truth[test.index], guess[test.index]
        keep = actual.notna() & percent.notna()
        for model in ["baseline", "ridge", "lstm", "equation", "hybrid_ridge", "hybrid_lstm"]:
            error = methane.volume(test[model], percent)[keep] - actual[keep]
            spread = ((actual[keep] - actual[keep].mean()) ** 2).sum()
            volumes.append(
                {"plant": plant, "horizon": horizon, "model": model,
                 "error_pct": error.abs().mean() / actual[keep].mean() * 100,
                 "r2": 1 - np.sum(error**2) / spread, "days": int(keep.sum())}
            )
shares, volumes = pd.DataFrame(shares), pd.DataFrame(volumes)
shares.to_csv(RESULTS / "methane_share.csv", index=False)
volumes.to_csv(RESULTS / "methane_volume.csv", index=False)
print("Error of the methane share, percentage points")
print(shares.pivot_table(index=["plant", "window_days"], columns="horizon",
                         values="error_points", sort=False).round(2).to_string())
print("\nError of the methane volume, %")
print(volumes.pivot_table(index=["plant", "model"], columns="horizon",
                          values="error_pct", sort=False).round(1).to_string())
