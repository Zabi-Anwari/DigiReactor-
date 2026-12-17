"""Step 7. Draw the figures for the report."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import matplotlib

matplotlib.use("Agg")
import matplotlib.dates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from biogas import data
from biogas import settings as cfg

RESULTS = data.ROOT / "results"
FIGURES = RESULTS / "figures"
FIGURES.mkdir(parents=True, exist_ok=True)
INK, SOFT, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
plt.rcParams.update(
    {"font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 10, "text.color": INK,
     "axes.edgecolor": AXIS, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": SOFT,
     "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
     "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8,
     "axes.axisbelow": True, "xtick.major.size": 0, "ytick.major.size": 0,
     "lines.linewidth": 2, "lines.solid_capstyle": "round", "savefig.dpi": 200}
)


def heading(fig, title, subtitle):
    fig.text(0.012, 0.985, title, fontsize=13, fontweight="semibold", va="top")
    fig.text(0.012, 0.925, subtitle, fontsize=10, color=SOFT, va="top")


def save(fig, name):
    fig.savefig(FIGURES / name, facecolor="white")
    plt.close(fig)


# ------------------------------------------------ 1. error by forecast distance
scores = pd.read_csv(RESULTS / "scores.csv")
fig, axes = plt.subplots(1, 3, figsize=(11, 4.6), sharey=True)
fig.subplots_adjust(left=0.05, right=0.985, top=0.72, bottom=0.13, wspace=0.08)
series = [("baseline", "Recent value carried forward", SOFT), ("lstm", "LSTM alone", AQUA),
          ("ridge", "Regression alone", ORANGE), ("hybrid_ridge", "Hybrid", BLUE)]
panels = [("hainan", "known", "Hainan, feed plan known"),
          ("hainan", "unknown", "Hainan, feed plan unknown"),
          ("hebei", "known", "Hebei, feed plan known")]
for ax, (plant, plan, label) in zip(axes, panels):
    part = scores[(scores["plant"] == plant) & (scores["feed_plan"] == plan)]
    table = part.pivot(index="horizon", columns="model", values="error_pct")
    x = np.arange(len(table))
    for model, name, color in series:
        ax.plot(x, table[model], color=color, marker="o", markersize=7, markeredgecolor="white",
                markeredgewidth=1.5, label=name, linestyle="--" if model == "baseline" else "-")
    ax.set_xticks(x, table.index)
    ax.set_title(label, loc="left", fontsize=11, color=INK)
    ax.set_xlabel("Days ahead")
axes[0].set_ylim(0)
axes[0].yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
handles, labels = axes[0].get_legend_handles_labels()
fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, 0.885), ncols=4, frameon=False)
heading(fig, "Forecast error grows quickly unless the feed plan is known",
        "Average error as a share of average gas, on days the models had not seen")
save(fig, "1_error_by_distance.png")

# ------------------------------------------------ 2. forecast against reality
test = pd.read_csv(RESULTS / "forecasts" / "hainan_h14_known.csv", parse_dates=["target_day"])
test = test[test["scored"]].set_index("target_day").asfreq("D")
fig, ax = plt.subplots(figsize=(10, 4.4))
fig.subplots_adjust(left=0.06, right=0.985, top=0.77, bottom=0.09)
for column, name, color, style in [("baseline", "Recent value carried forward", SOFT, "--"),
                                   ("truth", "Measured", INK, "-"),
                                   (cfg.FINAL_MODEL, "Hybrid forecast", BLUE, "-")]:
    ax.plot(test.index, test[column] / 1000, color=color, linestyle=style, label=name,
            linewidth=1.3 if column == "baseline" else 2)
ax.set_ylim(0)
ax.yaxis.set_major_locator(plt.MultipleLocator(5))
ax.yaxis.set_major_formatter("{x:.0f}")
ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b %Y"))
ax.tick_params(axis="x", pad=6)
ax.set_ylabel("Gas, thousand m³ per day")
fig.legend(loc="upper left", bbox_to_anchor=(0.005, 0.885), ncols=3, frameon=False)
heading(fig, "Weekly gas at Hainan, forecast two weeks ahead",
        "7-day average. Each forecast was made 14 days earlier, with the feed plan known")
save(fig, "2_forecast_two_weeks_ahead.png")

# ------------------------------------------------ 3 and 4. closed loop, needs step 8
if (RESULTS / "closed_loop" / "days.csv").exists():
    days = pd.read_csv(RESULTS / "closed_loop" / "days.csv")
    crashes = pd.read_csv(RESULTS / "closed_loop" / "scores.csv").groupby(["situation", "controller"])["crashed"].sum()
    plants = days["plant"].nunique()
    runs = days.groupby(["situation", "controller", "plant"])["gas"]
    days["gas_pct"] = runs.transform(lambda g: g.rolling(7, min_periods=1).mean()) / days["start_gas"] * 100
    days["target_pct"] = days["target"] / days["start_gas"] * 100
    mean = days.groupby(["situation", "controller", "day"])[["gas_pct", "target_pct", "tonnes"]].mean()
    LINES = {"constant feed": ("Constant feed", SOFT, 1.5), "simple rule": ("Simple rule, no model", ORANGE, 2),
             "controller without safety rules": ("Controller without safety rules", AQUA, 2),
             "controller": ("Project controller", BLUE, 2)}

    fig, axes = plt.subplots(1, 3, figsize=(11, 4.6), sharey=True)
    fig.subplots_adjust(left=0.055, right=0.985, top=0.72, bottom=0.13, wspace=0.08)
    for ax, (situation, label) in zip(axes, [("normal", "Target goes up, then down"),
                                             ("changing deliveries", "Feed mix changes as at Hainan"),
                                             ("strong feed", "Feed 60 % stronger from day 40")]):
        part = mean.loc[situation]
        ax.plot(part.loc["controller", "target_pct"], color=INK, linestyle="--", linewidth=1.3, label="Target")
        for name in ("constant feed", "simple rule", "controller"):
            text, color, width = LINES[name]
            ax.plot(part.loc[name, "gas_pct"], color=color, linewidth=width, label=text)
        ax.set_title(label, loc="left", fontsize=11, color=INK)
        ax.set_xlabel("Day")
    axes[0].set_ylim(0)
    axes[0].yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, 0.885), ncols=4, frameon=False)
    heading(fig, "The controller follows the target, but a simple rule follows it more closely",
            f"Simulated digesters. Weekly gas as a share of the gas at the start, average of {plants} plants")
    save(fig, "3_closed_loop_target.png")

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6))
    fig.subplots_adjust(left=0.055, right=0.985, top=0.72, bottom=0.13, wspace=0.14)
    part = mean.loc["bacteria badly hurt"]
    for ax, column, label in zip(axes, ("gas_pct", "tonnes"), ("Weekly gas, share of the start", "Feed, tonnes per day")):
        ax.axvspan(40, 70, color="#f3f3f3", zorder=0, linewidth=0)
        for name in ("constant feed", "controller without safety rules", "controller"):
            text, color, width = LINES[name]
            lost = int(crashes["bacteria badly hurt", name])
            ax.plot(part.loc[name, column], color=color, linewidth=width, label=f"{text}: {lost} of {plants} crash")
        ax.set_title(label, loc="left", fontsize=11, color=INK)
        ax.set_ylim(0)
        ax.set_xlabel("Day")
    axes[0].yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    axes[0].text(55, axes[0].get_ylim()[1] * 0.97, "bacteria hurt", color=SOFT, ha="center", va="top", fontsize=9)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, 0.885), ncols=3, frameon=False)
    heading(fig, "Without the safety rules, every digester with hurt bacteria is lost",
            f"Simulated digesters. Methane formers slowed to 20 % from day 40 to 70, average of {plants} plants")
    save(fig, "4_closed_loop_safety.png")

print("saved", *sorted(p.name for p in FIGURES.glob("*.png")))
