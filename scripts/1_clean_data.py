"""Step 1. Clean both plants and save the tables plus a log of every correction."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from biogas import data

data.PROCESSED.mkdir(parents=True, exist_ok=True)
for name, clean in [("hainan", data.clean_hainan), ("hebei", data.clean_hebei)]:
    table, log = clean()
    table.to_csv(data.PROCESSED / f"{name}_daily.csv")
    log.to_csv(data.PROCESSED / f"{name}_cleaning_log.csv", index=False)
    print(f"{name}: {len(table)} days, {table.index.min():%Y-%m-%d} to {table.index.max():%Y-%m-%d}")
    print("  status:", table["status"].value_counts().to_dict())
    print("  corrections:", log.groupby("reason").size().to_dict())
