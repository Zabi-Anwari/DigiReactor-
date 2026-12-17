"""Run the whole live system: broker, model service, backend, dashboard and simulated sensors.

Starts everything, runs the past days quickly until today, prints what the service learned and
stops it all again. The plant data is from 2014 to 2016. Its dates are moved to end today.
--control     the simulated digester is fed what you accept in the dashboard, or what automatic
              control accepts for you. Without it the real days of Hainan are replayed.
--keep-open leaves it running so you can use the dashboard at http://127.0.0.1:3000/simulated/
            (the main page http://127.0.0.1:3000 is for a real digester)
            With --control the simulated digester then follows the clock of this computer.
--data-dates keeps the dates of the data
--faults      adds sensor problems and sick bacteria
--stuck-sensors with --control and --faults: the pH and acid sensors are stuck when the bacteria get sick
--lost-orders with --control: no feed order reaches the digester for a week
--heater-fault the heater fails for the last two days of the catch-up and the day after, so the
              heating recommendation can be seen
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import httpx
import pandas as pd
import project_database
import replay_sensors


def wait_for(check, what, process, seconds=60):
    for _ in range(seconds * 4):
        if process.poll() is not None:
            sys.exit(f"{what} stopped while starting. See the messages above.")
        try:
            if check():
                return
        except httpx.TransportError:
            pass
        time.sleep(0.25)
    sys.exit(f"{what} did not start within {seconds} seconds")


def must_be_free(port, what):
    with socket.socket() as test:
        if test.connect_ex(("127.0.0.1", port)) == 0:
            sys.exit(f"Port {port} ({what}) is in use, probably by a live system that is still running.\n"
                     "Stop that one first with Ctrl+C in its window.")


def show(title, rows, columns=None):
    print(f"\n{title}")
    table = pd.DataFrame(rows)
    print(table[columns or list(table)].to_string(index=False) if len(table) else "  none")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--days", type=int)
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--seconds-per-day", type=float, help="default 0.5, or 2 with --control")
    parser.add_argument("--faults", action="store_true")
    parser.add_argument("--stuck-sensors", action="store_true")
    parser.add_argument("--lost-orders", action="store_true")
    parser.add_argument("--heater-fault", action="store_true")
    parser.add_argument("--no-plan", action="store_true")
    parser.add_argument("--keep-open", action="store_true")
    parser.add_argument("--data-dates", action="store_true")
    parser.add_argument("--no-dashboard", action="store_true", help="only broker and model service")
    parser.add_argument("--web-port", type=int, default=3000)
    parser.add_argument("--port", type=int, default=8000, help="model service")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--db", help="database file of the model service")
    args = parser.parse_args()
    if args.control and args.no_dashboard:
        parser.error("--control needs the dashboard, because orders come from there")
    if args.stuck_sensors and not (args.control and args.faults):
        parser.error("--stuck-sensors needs --control and --faults")
    if args.lost_orders and not args.control:
        parser.error("--lost-orders needs --control")
    if args.seconds_per_day is None:
        args.seconds_per_day = 2.0 if args.control else 0.5
    sys.stdout.reconfigure(line_buffering=True)  # show every line at once, also in a log file

    node = shutil.which("node") or sys.exit("Node.js is needed for the MQTT broker")
    for folder in ["broker"] + ["backend"] * (not args.no_dashboard):
        if not (ROOT / folder / "node_modules").exists():
            sys.exit(f"Run this first: npm install --prefix {folder}")
    must_be_free(args.mqtt_port, "MQTT broker")
    must_be_free(args.port, "model service")
    if not args.no_dashboard:
        must_be_free(args.web_port, "dashboard")
    url = f"http://127.0.0.1:{args.port}"
    web = f"http://127.0.0.1:{args.web_port}"
    shift = 0 if args.data_dates else replay_sensors.shift_to(pd.Timestamp.now(), args.days)
    started, own_database, plant = [], False, None
    try:
        env = {**os.environ, "MQTT_PORT": str(args.mqtt_port)}
        broker = subprocess.Popen([node, str(ROOT / "broker" / "broker.js")], env=env)
        started.append(broker)
        service = subprocess.Popen(
            [sys.executable, "-W", "ignore", str(ROOT / "scripts" / "serve_model.py"), "--fresh",
             "--port", str(args.port), "--mqtt-port", str(args.mqtt_port),
             "--shift-days", str(shift)]
            + (["--db", args.db] if args.db else [])
            + (["--simulated-history"] if args.control else [])
            # Only the simulated digester goes on after the past days, and only on today's dates.
            + (["--recorded"] if not args.control or args.data_dates else [])
        )
        started.append(service)
        wait_for(lambda: httpx.get(f"{url}/health").json()["mqtt_connected"], "The service", service)
        if not args.no_dashboard:
            own_database = project_database.start()
            env = {**os.environ, "PORT": str(args.web_port), "MODEL_URL": url,
                   "MQTT_URL": f"mqtt://127.0.0.1:{args.mqtt_port}", "CONTROL": "on" if args.control else "off"}
            backend = subprocess.Popen([node, str(ROOT / "backend" / "server.js")], env=env)
            started.append(backend)
            wait_for(lambda: all(httpx.get(f"{web}/simulated/api/overview").json()["connections"].values()),
                     "The backend", backend)
            print(f"\nDashboard of the simulated digester: {web}/simulated/\n")
            if args.control:
                print("Set a gas target there and choose Automatic control, or accept the advice yourself.\n")

        plant = replay_sensors.SimulatedPlant(None, args.days, args.faults, not args.no_plan, args.mqtt_port,
                                              controlled=args.control, shift=shift, stuck=args.stuck_sensors,
                                              lost=args.lost_orders, heater=args.heater_fault)
        days = plant.catch_up(args.seconds_per_day)
        last = str(days[-1].date())
        wait_for(lambda: httpx.get(f"{url}/status", timeout=30).json()["last_closed_day"] == last,
                 "The last day", service)

        def get(path):
            return httpx.get(url + path, timeout=30).raise_for_status().json()

        status = get("/status")
        # The backend knows the gas target, the model service does not.
        advice = get("/advice") if args.no_dashboard else httpx.get(f"{web}/simulated/api/advice", timeout=30).json()
        gas = "gas of the simulated digester" if args.control else "gas measured later"
        show(f"Forecasts scored against the {gas}", get("/performance"))
        show(f"Newest forecasts, made after {last}", get("/forecast"),
             ["horizon", "target_day", "gas_m3_day", "gas_low", "gas_high", "methane_m3_day",
              "feed_plan", "confidence"])
        print(f"\nAdvice: change the feed by {advice['feed_change_pct']} %, safety "
              f"{advice['safety_level']}, expected gas {advice['gas_m3_day'] or 'unknown'} m3 per day")
        show("Messages turned down", status["turned_down"])
        show("Recent events", status["events"])
        if args.keep_open:
            place = f"{url}/docs" if args.no_dashboard else f"{web}/simulated/"
            print(f"\nThe live system is open at {place}. Press Ctrl+C to stop.")
            while all(process.poll() is None for process in started):
                if not args.data_dates:
                    plant.follow_clock(pd.Timestamp.now())
                time.sleep(0.5)
            print("One part of the live system stopped. See the messages above.")
    except KeyboardInterrupt:
        print("stopping")
    finally:
        if plant:
            plant.close()
        for process in reversed(started):
            process.terminate()
            process.wait(timeout=15)
        if own_database:
            project_database.stop()


if __name__ == "__main__":
    main()
