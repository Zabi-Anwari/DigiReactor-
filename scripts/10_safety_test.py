"""Step 10. SIMULATED. Do the safety checks save a digester when sensors or the connection fail?

Every digester runs 120 days with the project's controller, once with the checks of today and once
with the rules from before (no check for stuck sensors, no gas check, no stop for a low pH, and a
plant that repeats its last order for ever when nobody sends a new one).

The checks were chosen on the digesters 0 to 7. The ones used here were not looked at before.
Step 8 uses the same new ones for normal operation.

    python scripts/10_safety_test.py
"""
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles, data
from biogas import closed_loop as loop
from biogas import settings as cfg
from replay_sensors import ALONE_SHARE, LINK_DAYS

PLANTS = range(300, 330)
OUT = data.ROOT / "results" / "safety"
OLD_RULES = {"PH_STOP": 0.0, "STUCK_VALUES": 10**9}
ACIDS = ("vfa_mg_l", "vfa_alkalinity")
ALL = ("ph", *ACIDS)
LOST = range(40, 70)  # days without connection

at_once = loop.SITUATIONS["bacteria badly hurt"]
slowly = replace(at_once, health=lambda day: float(np.interp(day, [40, 70, 90, 91], [1, 0.2, 0.2, 1])))
# name: situation, connection lost
CASES = {
    "sick at once, sensors true": (at_once, False),
    "sick at once, acid sensor stuck": (replace(at_once, stuck=ACIDS), False),
    "sick at once, pH and acid sensors stuck": (replace(at_once, stuck=ALL), False),
    "sick at once, pH and acid sensors wrong but not stuck": (replace(at_once, wrong=ALL), False),
    "sick slowly, sensors true": (slowly, False),
    "sick slowly, acid sensor stuck": (replace(slowly, stuck=ACIDS), False),
    "sick slowly, pH and acid sensors stuck": (replace(slowly, stuck=ALL), False),
    "sick slowly, pH and acid sensors wrong but not stuck": (replace(slowly, wrong=ALL), False),
    "sick at once, connection lost": (at_once, True),
    "healthy, connection lost": (loop.SITUATIONS["normal"], True),
    "healthy, pH and acid sensors stuck": (replace(loop.SITUATIONS["normal"], stuck=ALL), False),
}


class LostLink:
    """The plant repeats its last feed, after one day only a share of it."""

    def __init__(self, controller, share):
        self.controller, self.share, self.day, self.last = controller, share, 0, None

    def __call__(self, history, reading, target):
        day, self.day = self.day, self.day + 1
        if day in LOST:
            return self.last * (1.0 if day - LOST.start < LINK_DAYS else self.share)
        self.last = self.controller(history, reading, target)
        return self.last


def one(seed: int, case: str, rules: str) -> dict:
    old = rules == "before"
    now = {name: getattr(cfg, name) for name in OLD_RULES}
    try:
        for name, value in (OLD_RULES if old else now).items():
            setattr(cfg, name, value)
        plant = loop.hainan_plant()
        start = loop.prepare_start(plant, seed)
        situation, lost = CASES[case]
        controller = loop.Hybrid(bundles.load_all("replay")[7], gas_check=not old)
        if lost:
            controller = LostLink(controller, 1.0 if old else ALONE_SHARE)
        result = loop.run(start, situation, controller, list(plant.solids))
    finally:
        for name, value in now.items():
            setattr(cfg, name, value)
    return {"case": case, "rules": rules, "plant": seed, "died": bool(result["ph"].min() < 6),
            "lowest_ph": result["ph"].min(), "gas_share_of_start": result["gas"].mean() / start.gas}


if __name__ == "__main__":
    began = time.time()
    jobs = [(seed, case, rules) for seed in PLANTS for case in CASES for rules in ("before", "now")]
    scores = pd.DataFrame(Parallel(n_jobs=-1)(delayed(one)(*job) for job in jobs))
    OUT.mkdir(parents=True, exist_ok=True)
    scores.round(3).to_csv(OUT / "scores.csv", index=False)
    table = scores.pivot_table(index="case", columns="rules", values=["died", "gas_share_of_start"],
                               aggfunc={"died": "sum", "gas_share_of_start": "mean"}, sort=False)
    print(f"{len(PLANTS)} simulated digesters, {loop.DAYS} days each, {time.time() - began:.0f} s")
    print("died: pH fell below 6 at some time. gas: average of all days as a share of the start")
    print(table.round(2).to_string())
