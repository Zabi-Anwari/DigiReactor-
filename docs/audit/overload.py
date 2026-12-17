"""SIMULATED. How much feed at once does the test digester survive? (plan, problem 19 and section 6.3)

    python docs/audit/overload.py          about 1 minute
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import numpy as np
import pandas as pd

from biogas import closed_loop as loop
from biogas import data
from biogas.forecaster import prepare
from stuck_sensors import DIGESTERS

if __name__ == "__main__":
    table, feeds = data.load("hainan")
    table = prepare(table, feeds)[:"2016-03-31"]
    week, rows = table[feeds].iloc[-7:].mean(), []
    for seed in DIGESTERS:
        plant = loop.vary(loop.hainan_plant(), np.random.default_rng(seed))
        _, start = loop.run_plant(plant, table[feeds].iloc[-400:])
        load = sum(week[f] * plant.solids[f] for f in feeds) / plant.volume
        for times in (1, 2, 3, 4, 5, 6, 8, 10):
            digester, ph = start.copy(), []
            for _ in range(60):
                digester.day((week * times).to_dict())
                ph.append(digester.ph())
            rows.append({"times the usual feed": times, "kg digestible solids per m3 and day": load * times,
                         "lowest pH": min(ph), "dead": min(ph) < 6})
    print(f"{len(DIGESTERS)} digesters, usual feed {week.sum():.0f} t a day, 60 days")
    print(pd.DataFrame(rows).groupby("times the usual feed").agg(
        {"kg digestible solids per m3 and day": "mean", "lowest pH": "min", "dead": "sum"}).round(2).to_string())
