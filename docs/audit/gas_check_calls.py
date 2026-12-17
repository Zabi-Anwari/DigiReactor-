"""REAL DATA. How often does the gas check of the app call at Hainan, a plant that kept running?

Runs health.gas_check day by day on the last 200 days, as the live system does, with the equation
fitted on the days before (again every 60 days).

    python docs/audit/gas_check_calls.py          about 1 minute
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from types import SimpleNamespace

import pandas as pd

from biogas import data, health
from biogas.forecaster import prepare
from biogas.mechanistic import DigestionModel

table, feeds = data.load("hainan")
clean = prepare(table, feeds)
gas = table["gas_m3"].where(table["status"] == "ok")
days = {}
for begin in range(365, len(table), 60):
    digestion = DigestionModel(feeds).fit(clean[feeds].iloc[:begin], gas.iloc[:begin])
    model = SimpleNamespace(feeds=feeds, digestion=digestion)
    for row in range(begin, min(begin + 60, len(table))):
        days[table.index[row]] = health.gas_check(table.iloc[max(row - 199, 0):row + 1], model)
for name in ("low", "very_low"):
    calling = pd.Series({day: getattr(check, name) for day, check in days.items()})
    starts = calling.index[calling & ~calling.shift(fill_value=False)]
    print(f"{name}: {len(calling)} real days, {len(starts)} calls, {len(starts) / len(calling) * 365:.1f} a year, "
          f"{calling.sum()} days in a call ({calling.mean():.0%}), "
          f"{calling['2016-04-01':].sum()} of them in the replay of the demo")
    print("  " + ", ".join(str(start.date()) for start in starts))
