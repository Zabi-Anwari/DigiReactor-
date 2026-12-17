"""REAL DATA. How often would the new rules call at plants that kept running? (plan, section 5.4)

Gas check   at Hainan. The equation is fitted again every 60 days, on earlier days only.
pH stop     at the two digesters of Muscatine.

    python docs/audit/real_plants.py          about 1 minute
"""
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
warnings.filterwarnings("ignore")
import numpy as np
import pandas as pd

from biogas import data
from biogas.forecaster import prepare
from biogas.mechanistic import DigestionModel

table, feeds = data.load("hainan")
table = prepare(table, feeds)
gas = table["gas_m3"].where(table["status"] == "ok")


def index(days, length=None, first=365, step=60) -> pd.Series:
    """Gas against expected gas over `days`, compared with the same five weeks to one week earlier."""
    out = pd.Series(np.nan, index=table.index)
    for start in range(first, len(table), step):
        begin = 0 if length is None else start - length
        part, seen = table[feeds].iloc[begin:start + step], gas.iloc[begin:start + step]
        model = DigestionModel(feeds).fit(part.iloc[:start - begin], seen.iloc[:start - begin])
        expected = model.simulate(part)
        share = (seen / expected).where(expected > 1000)
        usual = share.rolling(28, min_periods=10).median().shift(7)
        out.iloc[start:start + step] = (share.rolling(days).mean() / usual).iloc[start - begin:]
    return out


def calls_a_year(values, limit, quiet=7) -> float:
    """Calls with less than a week between them count once."""
    days = np.flatnonzero((values < limit).to_numpy())
    calls = 0 if not len(days) else 1 + int((np.diff(days) > quiet).sum())
    return calls / values.notna().sum() * 365


if __name__ == "__main__":
    print("Hainan: calls of the gas check a year, equation fitted on all earlier days")
    rows = {limit: {f"{days} days": calls_a_year(index(days), limit) for days in (2, 3, 5)} for limit in (0.6, 0.7, 0.8)}
    print(pd.DataFrame(rows).T.rename_axis("limit").round(1).to_string())
    print("\nHainan: the same at a limit of 0.7, equation fitted on the last days only")
    rows = {length: {f"{days} days": calls_a_year(index(days, length), 0.7) for days in (2, 3)}
            for length in (75, 90, 120, 180, 365)}
    print(pd.DataFrame(rows).T.rename_axis("days of data").round(1).to_string())

    raw = pd.read_csv(ROOT / "data" / "Public datasets" / "Muscatine" / "LABS-raw.csv")
    print("\nMuscatine: days with a very low pH, the plant never failed")
    for name in ("Dig1", "Dig2"):
        ph = raw[f"{name}-pH"].dropna()
        print(f"{name}: " + ", ".join(f"below {limit} on {(ph < limit).sum()} of {len(ph)} days "
                                      f"({(ph < limit).mean() * 365:.1f} a year)" for limit in (6.5, 6.8, 7.0)))
