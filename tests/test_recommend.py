"""Recommendations besides the feed. Run with:  python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from biogas import health, recommend
from biogas.control import Reading

NORMAL = Reading(temperature_c=36.8, ph=7.4, vfa_mg_l=900, vfa_alkalinity=0.15)


def snap(**changes):
    reading = Reading(**{**NORMAL.__dict__, **changes.pop("reading", {})})
    normal = dict(temperature_day_ago=36.7, ratio_week_ago=0.14, methane_pct=56, methane_usual_pct=56,
                  gas_check=health.GasCheck(share=1.0))
    return recommend.Snapshot(reading=reading, **{**normal, **changes})


class Recommend(unittest.TestCase):
    def test_a_healthy_digester_needs_nothing(self):
        items = recommend.recommend(snap())
        self.assertEqual([i["domain"] for i in items], ["heating", "buffer", "gas", "sensors"])
        self.assertEqual({i["level"] for i in items}, {"ok"})
        self.assertFalse(any(i["automatic"] for i in items))  # only the feed is changed by the system

    def test_without_data_nothing_is_claimed(self):
        items = recommend.recommend(recommend.Snapshot(has_data=False))
        self.assertEqual({i["level"] for i in items}, {"none"})

    def test_heating(self):
        self.assertEqual(recommend.heating(snap(reading={"temperature_c": 31.0})).level, "act")
        self.assertEqual(recommend.heating(snap(reading={"temperature_c": 41.0})).level, "act")
        self.assertEqual(recommend.heating(snap(temperature_day_ago=38.5)).level, "check")  # 1.7 degrees in a day
        self.assertEqual(recommend.heating(snap(reading={"temperature_c": 34.0}, temperature_day_ago=34.2)).level, "tip")
        self.assertEqual(recommend.heating(snap(reading={"temperature_c": None})).level, "check")

    def test_buffer(self):
        self.assertEqual(recommend.buffer(snap(reading={"ph": 6.7})).level, "act")
        self.assertEqual(recommend.buffer(snap(reading={"ph": 6.9, "vfa_alkalinity": 0.55})).level, "act")
        self.assertEqual(recommend.buffer(snap(reading={"vfa_alkalinity": 0.55})).level, "check")
        self.assertEqual(recommend.buffer(snap(reading={"ph": 8.3})).level, "check")
        self.assertEqual(recommend.buffer(snap(reading={"vfa_alkalinity": 0.35})).level, "tip")
        self.assertEqual(recommend.buffer(snap(reading={"vfa_alkalinity": 0.26})).level, "tip")  # rose 0.12 in 7 days
        self.assertEqual(recommend.buffer(snap(reading={"ph": None, "vfa_alkalinity": None})).level, "check")

    def test_gas(self):
        self.assertEqual(recommend.gas(snap(methane_pct=49)).level, "check")  # 7 points below its usual
        self.assertEqual(recommend.gas(snap(methane_pct=52)).level, "ok")
        self.assertEqual(recommend.gas(snap(gas_check=health.GasCheck(low=True, share=0.65))).level, "check")
        self.assertEqual(recommend.gas(snap(gas_check=health.GasCheck(low=True, very_low=True, share=0.4))).level, "act")
        self.assertEqual(recommend.gas(snap(gas_check=health.GasCheck(unknown=True))).level, "check")

    def test_sensors(self):
        self.assertEqual(recommend.sensors(snap(stuck={"ph": 14.5})).level, "act")
        self.assertEqual(recommend.sensors(snap(gateway_silent=True)).level, "act")
        lab = recommend.sensors(snap(silent={"vfa_alkalinity": 60.0}))
        self.assertEqual(lab.level, "check")
        self.assertIn("titration", lab.action)

    def test_values_say_where_they_come_from(self):
        item = recommend.heating(snap(sources={"temperature_c": "assumed"}))
        self.assertEqual(item.based_on[0]["source"], "assumed")


if __name__ == "__main__":
    unittest.main()
