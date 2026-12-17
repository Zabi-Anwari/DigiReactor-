"""Run with:  python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from biogas import closed_loop as loop
from biogas import control
from biogas import digester as dg
from biogas import settings as cfg
from biogas.forecaster import Forecaster
from test_pipeline import fake_plant

FEEDS = ["pig_manure", "cassava", "bagasse", "liquid_waste", "other_organic"]


def plant(**kw) -> dg.Plant:
    return dg.Plant(solids={f: 160.0 for f in FEEDS}, acids={f: 0.3 for f in FEEDS}, **kw)


class SimulatedDigester(unittest.TestCase):
    def test_gives_the_published_steady_state(self):
        # Haugen, Bakke, Lie 2013, table 12. Their model has no pH, so the buffer is made huge.
        paper = dg.Plant({"manure": 1000.0}, {"manure": dg.ACID_SHARE}, volume=250.0, flow=45.0,
                         biomass_ratio=2.9, alkalinity=50.0, methane_share=1.0)
        digester = dg.Digester(paper)
        feed = {"manure": 0.25 * 30.2 * 45.0 / 1000}
        for _ in range(1000):
            methane = digester.day(feed, 35.0)
        np.testing.assert_allclose(digester.state, [5.2155, 1.0094, 1.3128, 0.3635], rtol=0.005)
        self.assertAlmostEqual(methane, 196.156, delta=1)

    def test_normal_feeding_gives_normal_readings(self):
        digester = dg.Digester(plant())
        for _ in range(200):
            digester.day({"bagasse": 50.0})
        self.assertEqual(control.check_safety(
            control.Reading(36.5, digester.ph(), digester.acids * 1000, digester.acid_ratio())).level, "normal")

    def test_overload_turns_the_tank_acid_and_kills_the_gas(self):
        digester = dg.Digester(plant())
        normal = [digester.day({"bagasse": 50.0}) for _ in range(100)][-1]
        over = [digester.day({"bagasse": 50.0}, health=0.2) for _ in range(60)][-1]
        self.assertLess(digester.ph(), 6.5)
        self.assertLess(over, normal * 0.3)

    def test_a_day_is_the_sum_of_its_hours(self):
        whole, parts = dg.Digester(plant()), dg.Digester(plant())
        gas = sum(parts.day({"bagasse": 50.0}, hours=1) for _ in range(24))
        self.assertAlmostEqual(whole.day({"bagasse": 50.0}), gas)
        np.testing.assert_allclose(whole.state, parts.state)

    def test_cold_tank_gives_less_gas(self):
        warm, cold = dg.Digester(plant()), dg.Digester(plant())
        self.assertLess(sum(cold.day({"bagasse": 50.0}, 27.0) for _ in range(20)),
                        sum(warm.day({"bagasse": 50.0}, 36.5) for _ in range(20)))


class ControllerFixes(unittest.TestCase):
    """The weaknesses that the closed-loop test found."""

    @classmethod
    def setUpClass(cls):
        cls.table, cls.feeds = fake_plant()
        cls.model = Forecaster(cls.feeds, 7, None, True).fit(cls.table)

    def test_daily_advice_does_not_begin_the_ramp_again(self):
        table, loads = self.table.copy(), []
        table[self.feeds] = table[self.feeds].mean().to_numpy()
        for _ in range(3):
            start = control.ramp_start(table, self.feeds, "normal")
            recent = table[self.feeds].iloc[-7:].mean().to_numpy()
            plan = control.make_plans(recent, 7, np.array([0.15]), start)[0]
            table.loc[table.index[-1] + pd.Timedelta(days=1), self.feeds] = plan[0]
            loads.append(plan[0].sum())
        begin = self.table[self.feeds].mean().sum()
        again = [1.05 * begin, 1.05 * (6 + 1.05) / 7 * begin]  # what a fresh ramp would give
        self.assertAlmostEqual(loads[0], again[0])
        self.assertGreater(loads[1], again[1] * 1.005)

    def test_alarm_cuts_the_whole_step_on_the_first_day(self):
        advice = control.advise(self.model, self.table, control.Reading(36.5, 8.3))
        recent = self.table[self.feeds].iloc[-7:].mean().sum()
        self.assertAlmostEqual(advice.feed_plan.iloc[0].sum(), recent * (1 - cfg.MAX_FEED_STEP))

    def test_plan_never_rises_when_it_must_not(self):
        table = self.table.copy()
        table.iloc[-3:, :2] *= 1.4  # fed much more on the last days
        advice = control.advise(self.model, table, control.Reading(31.0, 7.4), target_m3_day=1e9)
        recent = table[self.feeds].iloc[-7:].mean().sum()
        self.assertEqual(advice.safety.level, "hold")
        self.assertLessEqual(advice.feed_plan.sum(axis=1).max(), recent + 1e-9)

    def test_constant_error_is_partly_corrected(self):
        table = self.table.copy()
        real = self.model.predict
        self.model.predict = lambda *a, **kw: real(*a, **kw) / 1.1  # always 10 % too low
        try:
            factor = control.recent_error(self.model, table, (0.5, 2.0))
            limited = control.recent_error(self.model, table, (0.95, 1.02))
        finally:
            del self.model.predict
        self.assertAlmostEqual(factor, 1 + 0.1 * cfg.ERROR_WEIGHT, delta=0.02)
        self.assertAlmostEqual(limited, 1 + 0.02 * cfg.ERROR_WEIGHT, places=6)

    def test_no_correction_without_gas_readings(self):
        table = self.table.copy()
        table.iloc[-20:, table.columns.get_loc("gas_m3")] = np.nan
        self.assertEqual(control.recent_error(self.model, table, (0.5, 2.0)), 1.0)


class Loop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.start = loop.prepare_start(plant(), seed=3)

    def test_same_luck_for_every_controller(self):
        a = loop.run(self.start, loop.SITUATIONS["normal"], loop.Constant(FEEDS), FEEDS)
        b = loop.run(self.start, loop.SITUATIONS["normal"], loop.Constant(FEEDS), FEEDS)
        pd.testing.assert_frame_equal(a, b)

    def test_controller_sees_measurements_only(self):
        seen = []

        def spy(history, reading, target):
            seen.append((history, reading))
            return history[FEEDS].iloc[-1].to_numpy(float)

        loop.run(self.start, loop.SITUATIONS["sensors fail"], spy, FEEDS)
        history, _ = seen[49]
        self.assertEqual(set(history.columns), {*FEEDS, "gas_m3", "status"})
        self.assertTrue(history["gas_m3"].iloc[-9:].isna().all())  # no gas meter since day 40
        self.assertIsNone(seen[65][1].ph)
        self.assertIsNotNone(seen[75][1].ph)

    def test_rule_moves_the_gas_to_the_target(self):
        result = loop.run(self.start, loop.Situation("20 % more", target=lambda day: 1.2),
                          loop.SimpleRule(FEEDS, 150.0), FEEDS)
        self.assertAlmostEqual(result["gas"].iloc[-30:].mean() / result["target"].iloc[-1], 1, delta=0.06)

    def test_rule_stops_and_starts_again(self):
        rule, history = loop.SimpleRule(FEEDS, 150.0), self.start.history.copy()
        usual = history[FEEDS].iloc[-60:].sum(axis=1).mean()
        self.assertEqual(rule(history, control.Reading(36.5, 7.0, 5000, 0.7), 9000).sum(), 0)
        history.iloc[-8:, history.columns.get_indexer(FEEDS)] = 0.0
        self.assertEqual(rule(history, control.Reading(36.5, 7.2, 2500, 0.4), 9000).sum(), 0)
        again = rule(history, loop.GOOD, 9000).sum()
        self.assertGreater(again, 0)
        self.assertLess(again, usual * 0.3)

    def test_delivered_mix_is_not_the_controllers_choice(self):
        result = loop.run(self.start, loop.SITUATIONS["changing deliveries"], loop.Constant(FEEDS), FEEDS)
        self.assertLess(result["tonnes"].std(), 1e-9)  # tonnes stay, only the mix changes
        self.assertGreater(result["gas"].std(), 0)


if __name__ == "__main__":
    unittest.main()
