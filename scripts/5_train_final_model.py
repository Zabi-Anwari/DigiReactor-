"""Step 5. Train the chosen model and save it.

final    trained on all Hainan data, for real use
replay   trained until REPLAY_UNTIL only, so the live replay shows days it has never seen
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from biogas import bundles
from biogas import settings as cfg

for kind, until in [("final", None), ("replay", cfg.REPLAY_UNTIL)]:
    for horizon in cfg.HORIZONS:
        bundle = bundles.train(horizon, until)
        bundles.save(bundle, kind)
        ranges = ", ".join(f"{p} plan x{a:.2f} to x{b:.2f}" for p, (a, b) in bundle.error_range.items())
        print(f"{kind}, {horizon} days ahead, data until {bundle.trained_until}: {ranges}")
    model = bundle.models["known"].digestion
    print("  yield, m3 per tonne:", dict(zip(model.feeds, model.yields.round().tolist())))
