"""How gas answers a feed change: two real reactors against the project's simulated test digester.

Run: python -I response.py <project root> <hellmann h5> <sempre daily_clean.csv>
"""
import sys
import h5py
import numpy as np
import pandas as pd

root, h5, sempre = sys.argv[1:4]
sys.path.insert(0, root + "/src")
from biogas.closed_loop import hainan_plant, simulated_past  # noqa: E402
from biogas.data import load  # noqa: E402

pd.set_option("display.width", 200)

# ---------------------------------------------------------------- Hellmann 2026, 15 L lab reactor
f = h5py.File(h5, "r")
a = lambda q: np.array(f[q]).ravel()  # noqa: E731
T = pd.Timestamp("2022-06-01 00:01")
t = T + pd.to_timedelta(a("online/time"), unit="D")
o = pd.DataFrame({"gas": a("online/gasflow"), "c": a("online/methane"), "o": a("online/co2")}, index=t)
cover = o["gas"].notna().resample("D").mean()
o = o.resample("D").mean()
o["ch4"] = 100 * o.c / (o.c + o.o)
o["feed"] = pd.Series(a("feed/mass"), index=T + pd.to_timedelta(a("feed/time"), unit="D")).resample("D").sum().reindex(o.index).fillna(0)
o["cover"] = cover
print("Hellmann, gas relative to the mean of the 3 days before (feed kg, coverage of minutes)")
for day in ("2022-07-05", "2022-07-07", "2022-07-12", "2022-07-14", "2022-07-19", "2022-07-26"):
    d = pd.Timestamp(day)
    base = o.loc[d - pd.Timedelta(days=3): d - pd.Timedelta(days=1), "gas"].mean()
    base_ch4 = o.loc[d - pd.Timedelta(days=3): d - pd.Timedelta(days=1), "ch4"].mean()
    w = o.loc[d: d + pd.Timedelta(days=2)]
    print(day, "feed", list(w.feed.round(2)), "gas x", list((w.gas / base).round(2)),
          "CH4 pts", list((w.ch4 - base_ch4).round(1)), "cover", list(w.cover.round(2)))

# ---------------------------------------------------------------- SEMPRE-BIO R1, feed cut on 26 March 2023
s = pd.read_csv(sempre, parse_dates=["date"]).set_index("date")
pre = s.loc["2023-03-22":"2023-03-25"]
w = s.loc["2023-03-24":"2023-04-04"]
print("\nSEMPRE-BIO, relative to 22-25 March")
print(pd.DataFrame({"feed x": (w.manure_g / pre.manure_g.mean()).round(2),
                    "gas x": (w.biogas_l_per_24h / pre.biogas_l_per_24h.mean()).round(2),
                    "CH4 pts": (w.methane_pct_from_volumes - pre.methane_pct_from_volumes.mean()).round(1)}).T.to_string())

# ---------------------------------------------------------------- the simulated test digester (Hainan plant)
table, digester = simulated_past()
table, feeds = table, [c for c in hainan_plant().solids]
mix = table[feeds].iloc[-28:].mean().to_dict()
for _ in range(60):  # settle on a constant feed
    digester.day(mix)


def run(factors):
    d = digester.copy()
    return np.array([d.day({k: v * x for k, v in mix.items()}) for x in factors]), d


base, _ = run([1] * 12)
print("\nSimulated digester, gas relative to constant feed (methane share is fixed at 57 % in it)")
for name, factors in (("double one day", [2] + [1] * 11), ("triple, then none", [3, 0] + [1] * 10),
                      ("cut to 44 %", [0.44] * 12)):
    gas, _ = run(factors)
    print(f"{name:18}", "gas x", list((gas / base).round(2)[:9]))

# how much more feed before it fails
for x in (1.5, 2, 3, 5):
    d = digester.copy()
    gas = [d.day({k: v * x for k, v in mix.items()}) for _ in range(60)]
    print(f"feed x{x}: gas after 60 days x{gas[-1] / base[-1]:.2f}, pH {d.ph():.2f}, acid ratio {d.acid_ratio():.2f}")
