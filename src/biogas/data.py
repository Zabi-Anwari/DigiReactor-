"""Load and clean the two training plants.

Raw files are never changed. Every correction is returned in a log so it can be
listed in the report.

Day status (Hainan)
    ok        gas reading is usable
    no_log    the whole row is zero, including electricity: the log was not filled in
    bad_meter gas is zero or below the purified gas made from it, which is impossible
    stopped   plant had power but recorded no gas: an operating stop, not biology
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "Public datasets"
PROCESSED = ROOT / "data" / "processed"

# City waste (kitchen waste, fecal residue) starts in October 2016.
HAINAN_END = "2016-08-31"

HAINAN_FEEDS = {
    "pig_manure": ["Pig Manure (t)"],
    "cassava": ["Cassava (t)"],
    "bagasse": ["Bagasse feed (t)"],
    "liquid_waste": ["Fish waste water (t)", "Alcohol waste (t)"],
    "other_organic": ["Other waste (t)", "Tea waste (t)", "Energy grass (t)"],
}
# Fast feeds are wet and easy to digest, slow feeds are fibrous.
FEED_SPEED = {
    "pig_manure": "fast",
    "liquid_waste": "fast",
    "cassava": "slow",
    "bagasse": "slow",
    "other_organic": "slow",
    "feed": "slow",
}


def _entry(date, column, old, new, reason):
    return {"date": date, "column": column, "old": old, "new": new, "reason": reason}


def clean_hainan() -> tuple[pd.DataFrame, pd.DataFrame]:
    text = pd.read_csv(RAW / "Hainan" / "HainanClean.csv", dtype=str)
    text.index = pd.to_datetime(
        text["Year"] + text["Month"].str.strip() + text["Day"], format="%Y%B%d"
    )
    text = text[:HAINAN_END]
    log = []

    def number(column):
        raw = text[column].str.strip()
        value = pd.to_numeric(raw, errors="coerce")
        for day in raw.index[value.isna() & raw.notna() & (raw != "")]:
            fixed = pd.to_numeric(raw[day].strip("`'"), errors="coerce")
            log.append(_entry(day, column, raw[day], fixed, "stray character in number"))
            value[day] = fixed
        return value

    out = pd.DataFrame(index=text.index)
    out["gas_m3"] = number("Raw Biogas Produced (m3)").astype(float)
    purified = next(c for c in text.columns if c.startswith("BioCNG Produced"))
    out["biocng_m3"] = number(purified).astype(float)
    electricity = number("Project electricity use/kWh").astype(float)

    pig = "Pig Manure (t)"
    parts = {c: number(c).astype(float) for cs in HAINAN_FEEDS.values() for c in cs}
    for day in parts[pig].index[parts[pig] > 1000]:
        old = parts[pig][day]
        parts[pig][day] = old / 1000
        log.append(_entry(day, pig, old, old / 1000, "kilograms typed as tonnes"))
    for name, columns in HAINAN_FEEDS.items():
        out[name] = sum(parts[c].fillna(0) for c in columns)
    feeds = list(HAINAN_FEEDS)

    no_log = (
        (out["gas_m3"] == 0)
        & (out["biocng_m3"] == 0)
        & (out[feeds].sum(axis=1) == 0)
        & (electricity.fillna(0) == 0)
    )
    bad_meter = ~no_log & (out["biocng_m3"] > out["gas_m3"])
    stopped = ~no_log & ~bad_meter & (out["gas_m3"] < 100)
    out["status"] = np.select(
        [no_log, bad_meter, stopped], ["no_log", "bad_meter", "stopped"], "ok"
    )
    reasons = {
        "no_log": "whole row is zero: log not filled in",
        "bad_meter": "purified gas exceeds raw gas: gas meter error",
        "stopped": "operating stop: value kept, day flagged",
    }
    for day, status in out.loc[out["status"] != "ok", "status"].items():
        new = out.at[day, "gas_m3"] if status == "stopped" else np.nan
        log.append(_entry(day, "gas_m3", out.at[day, "gas_m3"], new, reasons[status]))
    out.loc[no_log | bad_meter, "gas_m3"] = np.nan
    out.loc[no_log, "biocng_m3"] = np.nan
    # Feed on unlogged days is unknown. Use the average of the 7 days before.
    past = out[feeds].mask(no_log).rolling(7, min_periods=1).mean().shift(1).ffill()
    out.loc[no_log, feeds] = past[no_log].fillna(0)

    # Purified gas is mostly methane, so this ratio is a methane proxy.
    ratio = out["biocng_m3"] / out["gas_m3"].where(out["status"] == "ok")
    out["biocng_ratio"] = ratio.where(ratio.between(0.4, 0.75))
    out.index.name = "date"
    return out, pd.DataFrame(log).sort_values("date").reset_index(drop=True)


def clean_hebei() -> tuple[pd.DataFrame, pd.DataFrame]:
    raw = pd.read_csv(RAW / "Srpihot" / "Hebei_daily_395.csv", parse_dates=["date"])
    raw = raw.set_index("date")
    log = []

    # Columns whose June-September values repeat exactly in the next year.
    first, second = raw.loc["2022-06":"2022-09"], raw.loc["2023-06":"2023-09"]
    for column in raw.select_dtypes("number").columns.difference(["segment_id"]):
        a, b = first[column].to_numpy(), second[column].to_numpy()
        if len(a) == len(b) and np.array_equal(a, b):
            log.append(
                _entry(None, column, "all values", "dropped", "2022 values repeated in 2023")
            )
    out = pd.DataFrame(
        {
            "gas_m3": raw["biogas_m3"].astype(float),
            "feed": raw["material_m3"].astype(float),
            "methane_pct": raw["methane_pct"].astype(float),
        }
    ).asfreq("D")  # October-December 2022 stay empty
    out["status"] = np.where(out["gas_m3"].isna(), "no_log", "ok")
    out.index.name = "date"
    return out, pd.DataFrame(log)


def load(plant: str) -> tuple[pd.DataFrame, list[str]]:
    """Return the cleaned daily table and the names of its feed columns."""
    path = PROCESSED / f"{plant}_daily.csv"
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing. Run scripts/1_clean_data.py first.")
    table = pd.read_csv(path, parse_dates=["date"]).set_index("date").asfreq("D")
    feeds = list(HAINAN_FEEDS) if plant == "hainan" else ["feed"]
    return table, feeds
