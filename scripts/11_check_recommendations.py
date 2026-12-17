"""Step 11. How often would the recommendations ask for something at plants that kept running?

Heating and acid buffer: the two Muscatine digesters (daily temperature, pH and acids, as in
step 9). Gas quality: the methane share of the Hainan plant. All of these plants kept running,
so a recommendation that asks for action on many days would only teach people to ignore it.
Days without a lab value are counted apart: there the live tile would ask for a sample.

Then the whole replay of demo A runs through the live code, without and with the faults of
--faults, and every tile is counted at the end of each plant day. Its temperature is assumed and
its pH and acids are simulated, so this checks the live code more than the rules.
"""
import json
import importlib
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src"), str(Path(__file__).resolve().parent)]
import numpy as np
import pandas as pd

from biogas import bundles, control, data, recommend
from biogas import settings as cfg
from biogas.live.messages import topic
from biogas.live.plant import LivePlant
from biogas.live.store import Store

rules_on_real_data = importlib.import_module("9_check_rules_on_real_data")


def known(value):
    return None if value is None or np.isnan(value) else float(value)


def muscatine_levels(table: pd.DataFrame) -> pd.DataFrame:
    seen = table[list(control.PLAUSIBLE)].copy()
    acids = ["vfa_mg_l", "vfa_alkalinity"]
    seen[acids] = seen[acids].rolling(2, min_periods=1).median()  # acids of the last 48 hours
    seen = seen.loc[table["vfa_alkalinity"].first_valid_index():]
    rows = []
    for i, (day, row) in enumerate(seen.iterrows()):
        snapshot = recommend.Snapshot(
            reading=control.Reading(*(known(v) for v in row.to_numpy())),
            temperature_day_ago=known(seen["temperature_c"].iloc[i - 1]) if i else None,
            ratio_week_ago=known(seen["vfa_alkalinity"].iloc[i - 7]) if i >= 7 else None,
        )
        reading = snapshot.reading
        rows.append({"date": day,
                     # A day without a lab sample is not a fault at these plants, so it is left out.
                     "heating": recommend.heating(snapshot).level if reading.temperature_c is not None else None,
                     "buffer": recommend.buffer(snapshot).level
                     if reading.ph is not None or reading.vfa_alkalinity is not None else None})
    return pd.DataFrame(rows).set_index("date")


def hainan_levels() -> pd.Series:
    table, _ = data.load("hainan")
    share = table["biocng_ratio"] * cfg.BIOCNG_PURITY * 100
    levels = {}
    for end in range(cfg.USUAL_DAYS + 7, len(share) + 1):
        window = share.iloc[end - cfg.USUAL_DAYS - 7:end]
        recent, before = window.iloc[-7:], window.iloc[:-7]
        if recent.notna().sum() < 4:
            continue
        snapshot = recommend.Snapshot(
            methane_pct=float(recent.mean()),
            methane_usual_pct=float(before.median()) if before.notna().sum() >= 20 else None)
        levels[share.index[end - 1]] = recommend.gas(snapshot).level
    return pd.Series(levels, name="gas")


def replay_levels(faults: bool) -> pd.DataFrame:
    replay_sensors = importlib.import_module("replay_sensors")
    table, feeds = data.load("hainan")
    first = pd.Timestamp(cfg.REPLAY_UNTIL) + pd.Timedelta(days=1)
    store = Store(":memory:")
    store.load_history(table[: cfg.REPLAY_UNTIL])
    plant = LivePlant(store, bundles.load_all("replay"), recorded=True)
    tank, rng = replay_sensors.Tank(table, feeds, first), np.random.default_rng(0)
    rows = []
    for number, day in enumerate(table.loc[first:].index):
        for sensor, payload in replay_sensors.day_messages(table, feeds, day, number, rng, tank, faults, True)[0]:
            plant.receive(topic("hainan", sensor), json.dumps(payload).encode())
        items = plant.recommendations()["items"]
        rows.append({"date": day, **{item["domain"]: item["level"] for item in items}})
    store.close()
    return pd.DataFrame(rows).set_index("date")


def shares(levels: pd.Series) -> dict:
    missing = int(levels.isna().sum())
    levels = levels.dropna()
    counts = levels.value_counts()
    return {"days": len(levels), "days_without_values": missing, **{f"{level}_pct": round(100 * counts.get(level, 0) / len(levels), 1)
                                    for level in recommend.LEVELS[1:]}}


if __name__ == "__main__":
    summary = {}
    for name, table in rules_on_real_data.load().items():
        levels = muscatine_levels(table)
        for domain in levels:
            summary[f"{name} {domain}"] = shares(levels[domain])
    summary["Hainan gas"] = shares(hainan_levels())
    for faults in (False, True):
        levels = replay_levels(faults)
        for domain in levels:
            summary[f"replay{' with faults' if faults else ''} {domain}"] = shares(levels[domain])
    summary = pd.DataFrame(summary).T
    out = data.ROOT / "results" / "recommendations_on_real_data"
    out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(out / "summary.csv")
    print("Share of days per level. check and act ask for something, tip is a calm hint.")
    print(summary.to_string())
