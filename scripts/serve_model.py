"""Start the model service on this computer.

--models replay   models trained until March 2016, for the simulated replay (default)
--models final    models trained on all data, for real use
--fresh           forget earlier live data and start again from the training history
--simulated-history   start from the gas of the simulated digester, for the control mode
--recorded        the messages are a recording that ends, so silence at the end is no alarm
--shift-days N    add N days to the dates of the training history, for a run that ends today
--plant NAME      MQTT name of the digester: its sensors send to biogas/NAME/<sensor>. Default hainan
--no-history      start without the Hainan history, for a new real digester (see the README)
"""
import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pandas as pd
import uvicorn

from biogas import bundles, closed_loop, data
from biogas.live.api import create_app
from biogas.live.plant import LivePlant
from biogas.live.store import Store

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
parser.add_argument("--models", choices=["replay", "final"], default="replay")
parser.add_argument("--fresh", action="store_true")
parser.add_argument("--simulated-history", action="store_true")
parser.add_argument("--recorded", action="store_true")
parser.add_argument("--shift-days", type=int, default=0)
parser.add_argument("--db", type=Path, help="database file, default data/live/<models>.db")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--mqtt-port", type=int, default=1883)
parser.add_argument("--plant", default="hainan")
parser.add_argument("--no-history", action="store_true")
args = parser.parse_args()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

path = args.db or data.ROOT / "data" / "live" / f"{args.models}.db"
path.parent.mkdir(parents=True, exist_ok=True)
if args.fresh:
    for old in path.parent.glob(f"{path.name}*"):
        old.unlink()
models = bundles.load_all(args.models)
store = Store(path)
if store.last_day() is None and not args.no_history:
    last = next(iter(models.values())).trained_until
    table = closed_loop.simulated_past(last)[0] if args.simulated_history else data.load("hainan")[0]
    table = table[:last]
    table.index += pd.Timedelta(days=args.shift_days)
    store.load_history(table)
plant = LivePlant(store, models, args.recorded)
app = create_app(plant, name=args.plant, mqtt_port=args.mqtt_port)
uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
store.close()
