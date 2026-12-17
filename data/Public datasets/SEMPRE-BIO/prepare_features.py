"""Build issue-day inputs for next-day R1 biogas, without fitting a model."""

import math
import statistics as stats
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from evaluate import NS, ROOT, read_workbook, write_csv


def read_h2s(path, days):
    # read_workbook has verified the source checksum. Sheet 10 is Mnure_H2S.
    by_trial_day = {day.trial_day: day for day in days}
    readings = {}
    with ZipFile(path) as archive:
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet10.xml"))
    for row in sheet.findall(".//s:row", NS):
        cells = {c.attrib["r"].rstrip("0123456789"): c.findtext("s:v", namespaces=NS)
                 for c in row.findall("s:c", NS) if c.get("t") != "s"}
        if cells.get("A") is None or cells.get("F") is None:
            continue
        day = by_trial_day[int(cells["A"])]
        value = float(cells["F"])
        if (day.date in readings or not math.isfinite(value) or value < 0
                or float(cells["C"]) != day.manure_g):
            raise ValueError(f"Invalid or mismatched R1 hydrogen sulfide record on {day.date}")
        readings[day.date] = value
    return readings


def prepare_rows(days, h2s):
    rows = []
    for i in range(1, len(days) - 1):
        issue = days[i]
        target = days[i + 1]
        row = {"issue_date": issue.date, "target_date": target.date}
        # All lag counts are relative to the target. Lag 1 is the closed issue day.
        for lag in (1, 2, 3, 7):
            history_index = i + 1 - lag
            past = days[history_index] if history_index >= 0 else None
            row[f"gas_l_lag{lag}"] = past.biogas_l_per_24h if past else None
            row[f"manure_g_lag{lag}"] = past.manure_g if past else None
        row["methane_l_lag1"] = issue.methane_l_per_24h
        row["methane_pct_lag1"] = 100 * issue.methane_l_per_24h / issue.biogas_l_per_24h
        row["loading_g_vs_per_l_lag1"] = issue.organic_loading_g_vs_per_l
        row["h2s_ppm_lag1"] = h2s.get(issue.date)
        previous_gas = days[i - 1].biogas_l_per_24h
        row["gas_change_l_1d"] = issue.biogas_l_per_24h - previous_gas if previous_gas is not None else None
        for width in (3, 7):
            window = days[max(0, i + 1 - width):i + 1]
            full = len(window) == width
            gas = [d.biogas_l_per_24h for d in window if d.biogas_l_per_24h is not None]
            row[f"gas_mean_l_{width}d"] = stats.mean(gas) if len(gas) == width else None
            row[f"manure_total_g_{width}d"] = sum(d.manure_g for d in window) if full else None
            row[f"loading_mean_g_vs_per_l_{width}d"] = stats.mean(
                d.organic_loading_g_vs_per_l for d in window) if full else None
            if width == 7:
                row["gas_sd_l_7d"] = stats.stdev(gas) if len(gas) == 7 else None
        row["target_biogas_l_per_24h"] = target.biogas_l_per_24h
        rows.append(row)
    return rows


if __name__ == "__main__":
    path = ROOT / "source.xlsx"
    days = read_workbook(path)
    rows = prepare_rows(days, read_h2s(path, days))
    write_csv("next_day_features.csv", rows)
    print(f"Wrote {len(rows)} forecast dates, including "
          f"{sum(r['gas_l_lag7'] is not None for r in rows)} with seven days of gas history.")
