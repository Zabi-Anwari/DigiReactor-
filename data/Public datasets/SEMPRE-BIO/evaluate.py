"""Clean the published SEMPRE-BIO manure run and evaluate fixed next-day rules."""

import csv
import hashlib
import math
import random
import statistics as stats
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
CHECKSUM = "a3790b4c4b150cbc043859444400c35c"
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
WINDOW = 7
RULES = ("yesterday", "gas_mean_7d", "feed_weighted_gas_7d")


@dataclass(frozen=True)
class Day:
    date: date
    trial_day: int
    manure_g: float
    organic_loading_g_vs_per_l: float
    biogas_l_per_24h: float | None
    methane_l_per_24h: float | None


def read_workbook(path):
    if hashlib.md5(path.read_bytes()).hexdigest() != CHECKSUM:
        raise ValueError("Workbook differs from the published Zenodo file.")
    with ZipFile(path) as archive:
        # For this checksum sheet8 is 'Manure AD', the dated manure-only run.
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet8.xml"))
    days = []
    for row in sheet.findall(".//s:row", NS):
        if int(row.attrib["r"]) < 3:
            continue
        cells = {}
        for cell in row.findall("s:c", NS):
            col = cell.attrib["r"].rstrip("0123456789")
            val = cell.findtext("s:v", namespaces=NS)
            if col in {"A", "B", "D", "E", "I", "K"} and val is not None:
                cells[col] = float(val)
        if not cells:
            continue
        if not all(math.isfinite(v) for v in cells.values()):
            raise ValueError(f"Nonfinite source value in row {row.attrib['r']}")
        day = Day(date(1899, 12, 30) + timedelta(days=cells["A"]),
                  int(cells["B"]), cells["D"], cells["E"], cells.get("I"), cells.get("K"))
        if day.trial_day != len(days) + 1 or (days and day.date != days[-1].date + timedelta(days=1)):
            raise ValueError(f"Unexpected trial day, duplicate or date gap at {day.date}")
        if day.manure_g < 0 or day.organic_loading_g_vs_per_l < 0:
            raise ValueError(f"Invalid loading at {day.date}")
        if days:
            if (day.biogas_l_per_24h is None or day.biogas_l_per_24h <= 0 or
                    day.methane_l_per_24h is None or not 0 <= day.methane_l_per_24h <= day.biogas_l_per_24h):
                raise ValueError(f"Invalid gas record at {day.date}")
        days.append(day)
    if (len(days) != 168 or days[0].date != date(2023, 2, 13) or
            days[0].biogas_l_per_24h is not None or days[0].methane_l_per_24h != 0):
        raise ValueError("Unexpected start-up record or number of dated rows.")
    return days


def forecast(history):
    # The caller supplies records through the issue day, never the target day.
    if len(history) < WINDOW + 1:
        raise ValueError("Seven observed gas days and their preceding feeds are required.")
    gas = [day.biogas_l_per_24h for day in history[-WINDOW:]]
    distances = [abs(day.manure_g - history[-1].manure_g) for day in history[-WINDOW-1:-1]]
    # Closest dose gets weight 7, farthest 1. Equal distances share the mean rank.
    weights = [1 + sum(d > x for d in distances) + (distances.count(x) - 1) / 2
               for x in distances]
    return dict(zip(RULES, (gas[-1], stats.mean(gas),
                            sum(g*w for g, w in zip(gas, weights)) / sum(weights))))


def score(rows, name):
    actuals = [row["actual_l_per_24h"] for row in rows]
    errors = [row[name] - a for row, a in zip(rows, actuals)]
    mse = stats.mean(e*e for e in errors)
    return {"n": len(rows), "mae_l_per_24h": stats.mean(map(abs, errors)),
            "rmse_l_per_24h": math.sqrt(mse), "r2": 1 - mse / stats.pvariance(actuals),
            "bias_l_per_24h": stats.mean(errors)}


def paired_check(rows):
    # Positive is improvement from adding feed to the same gas window.
    delta = [abs(r[RULES[1]] - r["actual_l_per_24h"]) -
             abs(r[RULES[2]] - r["actual_l_per_24h"]) for r in rows]
    # Approximate uncertainty: resample consecutive seven-day blocks of paired errors.
    rng = random.Random(42)
    samples = []
    for _ in range(5000):
        sample = []
        while len(sample) < len(delta):
            start = rng.randrange(len(delta) - WINDOW + 1)
            sample.extend(delta[start:start + WINDOW])
        samples.append(stats.mean(sample[:len(delta)]))
    samples.sort()
    return (stats.mean(delta), sum(x > 0 for x in delta), sum(x < 0 for x in delta),
            samples[124], samples[4874])


def write_csv(filename, rows):
    with (ROOT / filename).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    days = read_workbook(ROOT / "source.xlsx")
    clean = [dict(asdict(d), methane_pct_from_volumes=100 * d.methane_l_per_24h / d.biogas_l_per_24h)
             for d in days[1:]]
    predictions = []
    for i in range(WINDOW + 1, len(days)):
        estimates = forecast(days[:i])
        predictions.append({"issue_date": days[i-1].date, "target_date": days[i].date,
                            "issue_day_manure_g": days[i-1].manure_g,
                            "actual_l_per_24h": days[i].biogas_l_per_24h, **estimates})
    periods = {"all": predictions, "before_final_30": predictions[:-30],
               "final_30": predictions[-30:]}
    for row in predictions:
        periods.setdefault(row["target_date"].strftime("%Y-%m"), []).append(row)
    scores = [{"period": label, "rule": name, **score(rows, name)}
              for label, rows in periods.items() for name in RULES]
    write_csv("daily_clean.csv", clean)
    write_csv("next_day_comparison.csv", predictions)
    write_csv("scores.csv", scores)
    print(f"{len(clean)} complete days, {len(predictions)} common forecasts")
    print("Paired MAE gain, better days, worse days, approximate 95% interval:", paired_check(predictions))
    for row in scores:
        print(row["period"], row["rule"], row["n"],
              *(round(row[k], 4) for k in ("mae_l_per_24h", "rmse_l_per_24h", "r2")))


if __name__ == "__main__":
    main()
