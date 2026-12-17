"""SIMULATED. Do the fixed limits fit a healthy plant with a higher acid ratio? (plan, problem 9)

The digester is healthy. Only the level of the measured ratio is moved up, as another plant would show.

    python docs/audit/fixed_limits.py          about 3 minutes
"""
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles, control
from biogas import closed_loop as loop
from stuck_sensors import DIGESTERS


class Higher:
    def __init__(self, controller, normal):
        self.controller, self.normal, self.add, self.levels = controller, normal, None, []

    def __call__(self, history, reading, target):
        if self.add is None:
            self.add = self.normal - reading.vfa_alkalinity
        reading = replace(reading, vfa_alkalinity=reading.vfa_alkalinity + self.add)
        self.levels.append(control.check_safety(reading).level)
        return self.controller(history, reading, target)


def one(seed, normal) -> dict:
    bundle = bundles.load_all("replay")[7]
    plant = loop.hainan_plant()
    feeds, start = list(plant.solids), loop.prepare_start(plant, seed)
    controller = Higher(loop.SimpleRule(feeds, bundle.max_tonnes_day), normal)
    result = loop.run(start, loop.SITUATIONS["normal"], controller, feeds)
    return {"normal acid ratio": normal, "gas, share of start": result["gas"].mean() / start.gas,
            "gas, last 2 weeks": result["gas"].iloc[-14:].mean() / start.gas,
            **{f"{level} days": controller.levels.count(level) for level in ("normal", "hold", "reduce", "stop")}}


if __name__ == "__main__":
    jobs = [(seed, normal) for seed in DIGESTERS for normal in (0.1, 0.2, 0.28, 0.35, 0.45, 0.55, 0.65)]
    out = pd.DataFrame(Parallel(n_jobs=6)(delayed(one)(*job) for job in jobs))
    print(f"{len(DIGESTERS)} healthy digesters, 120 days")
    print(out.groupby("normal acid ratio").mean().round(2).to_string())
