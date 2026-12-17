"""Step 8. Let the controller run simulated plants for 120 days each and score the result.

The controller was improved on the plants 0 to 7. The plants used here were not looked at
before the controller was finished. After another change of the controller, use new numbers:
100 to 129 were used before the rules got a level for stopping the feed, 200 to 229 before the
stop for a low pH and the checks of health.py.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles, data
from biogas import closed_loop as loop

PLANTS = range(300, 330)
OUT = data.ROOT / "results" / "closed_loop"


def controllers(bundle, feeds) -> dict:
    return {
        "controller": loop.Hybrid(bundle),
        "controller without safety rules": loop.Hybrid(bundle, safety=False),
        "simple rule": loop.SimpleRule(feeds, bundle.max_tonnes_day),
        "constant feed": loop.Constant(feeds),
    }


def one_plant(plant, seed) -> tuple[list, list]:
    bundle, feeds = bundles.load_all("replay")[7], list(plant.solids)
    start = loop.prepare_start(plant, seed)
    scores, days = [], []
    for situation, what in loop.SITUATIONS.items():
        for name, controller in controllers(bundle, feeds).items():
            result = loop.run(start, what, controller, feeds)
            key = {"plant": seed, "situation": situation, "controller": name}
            scores.append({**key, **loop.score(result, start)})
            days.append(result.reset_index().assign(**key, start_gas=start.gas))
    return scores, days


if __name__ == "__main__":
    began = time.time()
    plant, checks = loop.fit_plant()
    loop.save_plant(plant, checks)
    print("Simulated digester against the real weekly gas of Hainan:")
    for part, check in checks.items():
        print(f"  {part:7s} days: error {check['error_pct']:.1f} %, R2 {check['r2']:.2f}")

    parts = Parallel(n_jobs=-1)(delayed(one_plant)(plant, seed) for seed in PLANTS)
    scores = pd.DataFrame([row for part in parts for row in part[0]])
    days = pd.concat([table for part in parts for table in part[1]], ignore_index=True)
    scores.round(3).to_csv(OUT / "scores.csv", index=False)
    days.round(3).to_csv(OUT / "days.csv", index=False)

    table = scores.pivot_table(index="situation", columns="controller", sort=False,
                               values=["error_pct", "crashed"], aggfunc={"error_pct": "mean", "crashed": "sum"})
    print(f"\n{len(PLANTS)} plants, {loop.DAYS} days each, {time.time() - began:.0f} s")
    print("\nWeekly gas off target, % of target")
    print(table["error_pct"].round(1).to_string())
    print(f"\nPlants that crashed, of {len(PLANTS)}")
    print(table["crashed"].astype(int).to_string())
