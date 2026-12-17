"""SIMULATED. How often does the gas check call while the digester is healthy?"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles, control, health
from biogas import closed_loop as loop
HEALTHY = ["normal", "changing deliveries", "strong feed", "greedy target"]


def one(seed, case):
    plant = loop.hainan_plant()
    start, bundle, seen = loop.prepare_start(plant, seed), bundles.load_all("replay")[7], []
    controller = loop.Hybrid(bundle)

    def watched(history, reading, target):
        check = health.gas_check(history, bundle.models["known"])
        findings = health.gas_findings(check, reading)
        seen.append((check.low, control.check_safety(reading, findings).level))
        return controller(history, reading, target)

    loop.run(start, loop.SITUATIONS[case], watched, list(plant.solids))
    days = pd.DataFrame(seen, columns=["low", "level"])
    levels = {level: int((days.level == level).sum()) for level in ("normal", "hold", "reduce", "stop")}
    return {"case": case, "low_gas_days": int(days.low.sum()), "plants_with_call": int(days.low.any()), **levels}


if __name__ == "__main__":
    table = pd.DataFrame(Parallel(n_jobs=-1)(delayed(one)(seed, case) for seed in range(300, 330) for case in HEALTHY))
    print(table.groupby("case", sort=False).sum().to_string())
