"""Step 9. Run the safety rules on real measurements of temperature, pH and acids.

The measurements come from two full-scale digesters in Muscatine, USA. They treat sewage sludge
and food waste, so they are NOT used to train any model here. They answer two questions:
    How often would the rules raise an alarm in a plant that kept running?
    Does the pH formula of the simulated digester agree with a real pH sensor?

The digesters never failed in these years, so this cannot show that the rules save a plant.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd

from biogas import control, data
from biogas.digester import Digester, Plant

SOURCE = data.ROOT / "data" / "Public datasets" / "Muscatine" / "LABS-raw.csv"
LEVELS = ["normal", "hold", "reduce", "stop"]
CO2_SHARE = 0.35  # ASSUMPTION, typical for sewage sludge. The file has no gas analysis.


def load() -> dict[str, pd.DataFrame]:
    raw = pd.read_csv(SOURCE)
    raw.index = pd.to_datetime(raw[["Year", "Month", "Day"]])
    raw = raw.asfreq("D")
    return {name: pd.DataFrame({
        "temperature_c": (raw[f"{name}-T_degF"] - 32) / 1.8, "ph": raw[f"{name}-pH"],
        "vfa_mg_l": raw[f"{name}-VFA_mgL"], "vfa_alkalinity": raw[f"{name}-FOS-TAC"],
        "alkalinity_mg_l": raw[f"{name}-alk_mgL"]}) for name in ("Dig1", "Dig2")}


def apply_rules(table: pd.DataFrame) -> pd.DataFrame:
    """The safety level of every day, with the acids of the last 48 hours as in the live system."""
    seen = table[list(control.PLAUSIBLE)].copy()
    acids = ["vfa_mg_l", "vfa_alkalinity"]
    seen[acids] = seen[acids].rolling(2, min_periods=1).median()
    seen = seen.loc[table["vfa_alkalinity"].first_valid_index():]
    readings = [control.Reading(*(None if np.isnan(v) else v for v in row)) for row in seen.to_numpy()]
    answers = [control.check_safety(reading) for reading in readings]
    return seen.assign(level=[a.level for a in answers], reasons=["; ".join(a.reasons) for a in answers],
                       complete=seen.drop(columns="vfa_mg_l").notna().all(axis=1))


def ph_of_the_simulator(table: pd.DataFrame) -> pd.Series:
    """pH worked out from the measured acids, alkalinity and temperature."""
    def one(row):
        plant = Plant({}, {}, alkalinity=row.alkalinity_mg_l / 50040, methane_share=1 - CO2_SHARE)
        return Digester(plant).ph(row.temperature_c, row.vfa_mg_l / 1000)
    return table.dropna().apply(one, axis=1)


if __name__ == "__main__":
    days, summary = [], []
    for name, table in load().items():
        rules = apply_rules(table)
        days.append(rules.assign(digester=name))
        known = rules[rules["complete"]]
        ratio_high = table["vfa_alkalinity"] > control.LIMITS["vfa_alkalinity"]["normal"][1]
        low_ph = table["ph"] < control.LIMITS["ph"]["normal"][0]
        made, real = ph_of_the_simulator(table), table["ph"]
        gap = (made - real).dropna()
        summary.append({
            "digester": name, "days": len(rules), "days_with_all_readings": len(known),
            **{f"{level}_days": int((known["level"] == level).sum()) for level in LEVELS},
            "hold_days_only_for_missing_readings": int((~rules["complete"] & (rules["level"] == "hold")).sum()),
            "days_with_high_acid_ratio": int(ratio_high.sum()),
            "of_these_with_low_ph": int((ratio_high & low_ph).sum()),
            "ph_formula_mean_error": round(gap.mean(), 3), "ph_formula_spread": round(gap.std(), 3),
            "ph_formula_correlation": round(made.corr(real), 2),
        })
    days = pd.concat(days).rename_axis("date").reset_index()
    out = data.ROOT / "results" / "rules_on_real_data"
    out.mkdir(parents=True, exist_ok=True)
    summary = pd.DataFrame(summary).set_index("digester").T
    summary.to_csv(out / "summary.csv")
    days.round(3).to_csv(out / "days.csv", index=False)
    print(summary.to_string())
    print("\nDays on which the rules ask for less feed or none:")
    print(days[days["level"].isin(["reduce", "stop"])]
          [["digester", "date", "ph", "vfa_mg_l", "vfa_alkalinity", "level"]].round(2).to_string(index=False))
