"""What does the model service cost, and how does it slow down with more readings? (plan, problem 17 and section 6.2)

    python docs/audit/service_cost.py          about 1 minute, Windows
"""
import ctypes
import subprocess
import sys
import tempfile
import time
import types
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t), ("used", ctypes.c_size_t),
                *((name, ctypes.c_size_t) for name in "abcdef")]


def start_service(torch: str):
    """Load everything the service needs, in this fresh process."""
    if torch == "without":
        fake, nn = types.ModuleType("torch"), types.ModuleType("torch.nn")
        fake.nn, fake.Tensor, nn.Module = nn, type("Tensor", (), {}), object
        sys.modules.update({"torch": fake, "torch.nn": nn})
    began = time.perf_counter()
    from biogas import bundles
    from biogas.live import api  # noqa: F401
    bundles.load_all("replay")
    counters = Counters(cb=ctypes.sizeof(Counters))
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(kernel.GetCurrentProcess()), ctypes.byref(counters), counters.cb)
    print(f"  {torch:7s} PyTorch: {time.perf_counter() - began:.1f} s, {counters.used / 1e6:.0f} MB of memory")


def newest_values():
    from biogas.live.messages import SENSORS
    from biogas.live.store import Store
    sensors, start = [s for s in SENSORS if s != "heartbeat"][:10], datetime(2016, 1, 1)
    with tempfile.TemporaryDirectory() as folder:
        store = Store(Path(folder) / "speed.db")
        for label, minutes, count in (("every hour, 1 year", 60, 8760), ("every minute, 1 month", 1, 43200),
                                      ("every minute, 1 year", 1, 525600)):
            with store.all_or_nothing():
                store.db.execute("DELETE FROM readings")
                for sensor in sensors:
                    store.db.executemany("INSERT INTO readings VALUES (?, ?, 1.0, 'x')", (
                        (sensor, (start + timedelta(minutes=minutes * i)).isoformat()) for i in range(count)))
            tries = []
            for _ in range(3):
                began = time.perf_counter()
                store.latest()
                tries.append(time.perf_counter() - began)
            print(f"  10 sensors {label}: {min(tries) * 1000:,.0f} ms")
        store.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        start_service(sys.argv[1])
    else:
        print("Start of the model service", flush=True)
        for torch in ("with", "without"):
            subprocess.run([sys.executable, __file__, torch], check=True)
        print("Reading the newest value of every sensor, asked once a second")
        newest_values()
