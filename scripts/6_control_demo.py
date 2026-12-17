"""Step 6. Show what the control layer advises in different situations.

The gas and feed history is real Hainan data. The temperature, pH and acid readings are
examples chosen to show each rule.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd

from biogas import bundles, control, data, methane
from biogas import settings as cfg

bundle = bundles.load_all("final")[7]
model = bundle.models["known"]
table, feeds = data.load("hainan")
good = control.Reading(36.5, 7.4, 1500, 0.2)
settings = {"max_tonnes_day": bundle.max_tonnes_day, "error_range": bundle.error_range["known"]}
now = control.advise(model, table, good, **settings).gas_m3_day

cases = {
    "healthy, keep feeding": (good, None),
    "healthy, 5 % more gas wanted": (good, now * 1.05),
    "healthy, 5 % less gas needed": (good, now * 0.95),
    "pH 6.8, more gas wanted": (control.Reading(36.5, 6.8, 2500, 0.28), now * 1.05),
    "acids rising, pH still fine": (control.Reading(36.5, 7.2, 3800, 0.55), now * 1.05),
    "very acid digester": (control.Reading(36.5, 6.9, 5200, 0.75), now * 1.05),
    "cold digester (31 C)": (control.Reading(31.0, 7.3, 1800, 0.25), now),
    "pH sensor broken": (control.Reading(36.5, 14.0, 1500, 0.2), now * 1.05),
    "acids not measured": (control.Reading(36.5, 7.4), now * 1.05),
}
share = methane.estimate(methane.share_pct(table), cfg.METHANE_WINDOW).iloc[-1]
rows = []
for name, (reading, target) in cases.items():
    a = control.advise(model, table, reading, target, **settings)
    rows.append(
        {"situation": name, "safety": a.safety.level, "confidence": a.safety.confidence,
         "feed_change_pct": round(a.feed_change_pct), "tonnes_day": a.feed_plan.iloc[-1].sum(),
         "gas_m3_day": a.gas_m3_day, "gas_low": a.gas_low, "gas_high": a.gas_high,
         "methane_m3_day": float(methane.volume(a.gas_m3_day, share)),
         "target_m3_day": target if target else np.nan, "target_met": a.target_met,
         "reason": "; ".join(a.safety.reasons)}
    )
out = pd.DataFrame(rows)
out.round(1).to_csv(data.ROOT / "results" / "control_demo.csv", index=False)
print(f"Issue day {table.index[-1].date()}, model {bundle.name}, methane share {share:.0f} %")
print(out.round(0).drop(columns="reason").to_string(index=False))
print()
for row in rows:
    if row["reason"]:
        print(f"- {row['situation']}: {row['reason']}")
