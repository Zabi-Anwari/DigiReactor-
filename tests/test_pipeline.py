"""Run with:  python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from biogas import control, data, mechanistic, methane
from biogas import evaluate as ev
from biogas import settings as cfg
from biogas.forecaster import Forecaster, feed_plan, target


def fake_plant(days=260, seed=0):
    """Small made-up plant that follows the digestion equation."""
    rng = np.random.default_rng(seed)
    index = pd.date_range("2020-01-01", periods=days, name="date")
    feeds = ["pig_manure", "bagasse"]
    table = pd.DataFrame(rng.gamma(4, 5, (days, 2)), index=index, columns=feeds)
    model = mechanistic.DigestionModel(feeds)
    model.k, model.yields, model.base = np.array([0.4, 0.15]), np.array([60.0, 120.0]), 500.0
    table["gas_m3"] = model.simulate(table) * rng.normal(1, 0.03, days)
    table["status"] = "ok"
    return table, feeds


class Cleaning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hainan, cls.hainan_log = data.clean_hainan()
        cls.hebei, cls.hebei_log = data.clean_hebei()

    def test_tonnes_typo_is_fixed(self):
        self.assertAlmostEqual(self.hainan.at["2014-04-29", "pig_manure"], 6.82)

    def test_every_day_is_present_once(self):
        self.assertEqual(len(self.hainan), 884)
        self.assertTrue((self.hainan.index.to_series().diff().dropna().dt.days == 1).all())

    def test_meter_errors_are_not_used_as_gas(self):
        bad = self.hainan["status"].isin(["bad_meter", "no_log"])
        self.assertTrue(self.hainan.loc[bad, "gas_m3"].isna().all())
        self.assertTrue(self.hainan.loc[~bad, "gas_m3"].notna().all())

    def test_copied_hebei_columns_are_dropped(self):
        self.assertEqual(set(self.hebei_log["column"]), {"temperature_c", "tac_mg_l", "vfa_mg_l"})
        self.assertFalse(set(self.hebei.columns) & set(self.hebei_log["column"]))


class Equation(unittest.TestCase):
    def test_recovers_known_values(self):
        table, feeds = fake_plant(600)
        fit = mechanistic.DigestionModel(feeds).fit(table[feeds], table["gas_m3"])
        np.testing.assert_allclose(fit.k, [0.4, 0.15])
        np.testing.assert_allclose(fit.yields, [60, 120], rtol=0.1)

    def test_projection_equals_simulation(self):
        table, feeds = fake_plant()
        model = mechanistic.DigestionModel(feeds).fit(table[feeds], table["gas_m3"])
        store = model.stores(table[feeds])[200]
        ahead = model.project(store, table[feeds].to_numpy()[201:211])
        np.testing.assert_allclose(ahead, model.simulate(table[feeds])[201:211])

    def test_temperature_and_ph_factors(self):
        self.assertAlmostEqual(float(mechanistic.temperature_factor(cfg.T_OPT)), 1.0)
        self.assertEqual(float(mechanistic.temperature_factor(cfg.T_MAX + 1)), 0.0)
        self.assertEqual(float(mechanistic.temperature_factor(cfg.T_MIN - 1)), 0.0)
        middle = (cfg.PH_LOW_HALF + cfg.PH_HIGH_HALF) / 2
        self.assertAlmostEqual(float(mechanistic.ph_factor(middle)), 1.0)
        self.assertLess(float(mechanistic.ph_factor(5.5)), 0.3)


class NoFutureData(unittest.TestCase):
    def test_forecast_ignores_everything_after_the_issue_day(self):
        table, feeds = fake_plant()
        changed = table.copy()
        changed.iloc[201:, changed.columns.get_indexer(["gas_m3", *feeds])] = 1e6
        plan = feed_plan(table, feeds, [200], 7)
        for name, (learner, mechanistic_part) in ev.MODELS.items():
            with self.subTest(model=name):
                model = Forecaster(feeds, 7, learner, mechanistic_part).fit(table.iloc[:180])
                a, b = (model.predict(t, [200], plan) for t in (table, changed))
                np.testing.assert_allclose(a, b)

    def test_target_is_the_week_ending_on_the_horizon_day(self):
        table, _ = fake_plant()
        self.assertAlmostEqual(target(table, 14)[100], table["gas_m3"].iloc[108:115].mean())
        self.assertAlmostEqual(target(table, 1)[100], table["gas_m3"].iloc[101])

    def test_training_targets_end_before_the_training_table_ends(self):
        table, feeds = fake_plant()
        rows = np.arange(cfg.BURN_IN_DAYS, 180 - 7)
        self.assertEqual(np.isfinite(target(table.iloc[:180], 7)[rows]).sum(), len(rows))
        self.assertTrue(np.isnan(target(table.iloc[:180], 7)[173:]).all())

    def test_methane_estimate_uses_the_past_only(self):
        share = pd.Series(np.arange(50.0))
        changed = share.where(share <= 30, 999)
        for window in methane.WINDOWS:
            self.assertEqual(
                methane.estimate(share, window)[30], methane.estimate(changed, window)[30]
            )


class Control(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table, feeds = fake_plant()
        cls.model = Forecaster(feeds, 7, None, True).fit(cls.table)
        cls.good = control.Reading(36.5, 7.4, 1500, 0.2)
        cls.now = control.advise(cls.model, cls.table, cls.good).gas_m3_day

    def advise(self, reading=None, **kw):
        return control.advise(self.model, self.table, reading or self.good, **kw)

    def test_more_feed_gives_more_gas(self):
        self.assertTrue((self.advise().options["gas_m3_day"].diff().dropna() > 0).all())

    def test_smallest_feed_that_meets_the_target(self):
        advice = self.advise(target_m3_day=self.now * 1.02)
        options = advice.options
        smaller = options[options["feed_change_pct"] < advice.feed_change_pct - 1e-9]
        self.assertTrue(advice.target_met)
        self.assertTrue((smaller["gas_m3_day"] < self.now * 1.02).all())

    def test_feed_never_changes_by_more_than_the_limit(self):
        advice = self.advise(target_m3_day=self.now * 5)
        self.assertFalse(advice.target_met)
        self.assertAlmostEqual(advice.feed_change_pct, 15.0)

    def test_acid_digester_is_fed_less_even_when_gas_is_wanted(self):
        for reading in [control.Reading(36.5, 8.3), control.Reading(36.5, 7.2, 5000)]:
            advice = self.advise(reading, target_m3_day=self.now * 5)
            self.assertEqual(advice.safety.level, "reduce")
            self.assertAlmostEqual(advice.feed_change_pct, -15.0)

    def test_very_low_ph_stops_the_feed_whatever_the_acids_say(self):
        advice = self.advise(control.Reading(36.5, 6.75, 1500, 0.2), target_m3_day=self.now * 5)
        self.assertEqual((advice.safety.level, advice.feed_change_pct), ("stop", -100.0))

    def test_findings_of_other_checks_count_like_readings(self):
        for level, highest in [("hold", 0), ("reduce", -15), ("stop", -100)]:
            advice = self.advise(target_m3_day=self.now * 5, findings=[control.Finding(level, "why")])
            self.assertEqual((advice.safety.level, advice.safety.reasons), (level, ["why"]))
            self.assertAlmostEqual(advice.feed_change_pct, highest)

    def test_missing_or_impossible_sensor_blocks_an_increase(self):
        for reading in [control.Reading(), control.Reading(36.5, 14.0), control.Reading(np.nan, 7.4)]:
            advice = self.advise(reading, target_m3_day=self.now * 5)
            self.assertLessEqual(advice.feed_change_pct, 1e-9)
            self.assertEqual(advice.safety.confidence, "low")

    def test_acid_ratio_decides_between_hold_reduce_and_stop(self):
        for ratio, level, highest in [(0.29, "normal", 15), (0.4, "hold", 0), (0.55, "reduce", -15), (0.61, "stop", -100)]:
            with self.subTest(ratio=ratio):
                advice = self.advise(control.Reading(36.5, 7.2, 3000, ratio), target_m3_day=self.now * 5)
                self.assertEqual(advice.safety.level, level)
                self.assertAlmostEqual(advice.feed_change_pct, highest)
        self.assertEqual(advice.feed_plan.to_numpy().sum(), 0)

    def test_without_an_acid_reading_the_feed_is_not_raised(self):
        advice = self.advise(control.Reading(36.5, 7.4), target_m3_day=self.now * 5)
        self.assertEqual((advice.safety.level, advice.safety.confidence), ("hold", "low"))
        self.assertLessEqual(advice.feed_change_pct, 1e-9)

    def test_feeding_can_start_again_after_a_long_stop(self):
        table = self.table.copy()
        feeds = self.model.feeds
        usual = table[feeds].iloc[-60:].sum(axis=1).mean()
        table.iloc[-10:, table.columns.get_indexer(feeds)] = 0.0
        def ask(reading, target):
            advice = control.advise(self.model, table, reading, target)
            return advice.restart, advice.feed_plan.sum(axis=1)
        restart, plan = ask(self.good, self.now)
        self.assertTrue(restart)
        self.assertGreater(plan.iloc[0], 0)
        self.assertLess(plan.max(), usual * cfg.RESTART_SHARE * (1 + cfg.MAX_FEED_STEP) * 1.001)
        for reading, target in [(self.good, None), (control.Reading(36.5, 7.2, 2500, 0.4), self.now),
                                (control.Reading(36.5, 7.2, 3000, 0.55), self.now)]:
            restart, plan = ask(reading, target)
            self.assertFalse(restart)
            self.assertEqual(plan.sum(), 0)

    def test_shown_limits_are_the_limits_that_are_used(self):
        good = {"temperature_c": 36.5, "ph": 7.4, "vfa_mg_l": 1000.0, "vfa_alkalinity": 0.2}
        outside = lambda v, low, high: (low is not None and v < low) or (high is not None and v > high)
        for sensor, limits in control.LIMITS.items():
            low, high = control.PLAUSIBLE[sensor]
            for value in np.linspace(low, high, 2000):
                shown = next((level for level, name in [("stop", "stop"), ("reduce", "reduce"), ("hold", "normal")]
                              if outside(value, *limits[name])), "normal")
                self.assertEqual(control.check_safety(control.Reading(**{**good, sensor: value})).level, shown, (sensor, value))

    def test_highest_load_is_respected(self):
        load = self.table[self.model.feeds].iloc[-7:].sum(axis=1).mean()
        advice = self.advise(target_m3_day=self.now * 5, max_tonnes_day=load * 1.065)
        self.assertAlmostEqual(advice.feed_change_pct, 6.0)

    def test_cold_digester_gives_less_gas(self):
        cold = self.advise(control.Reading(30.0, 7.4)).gas_m3_day
        self.assertLess(cold, self.now * 0.95)

    def test_no_gas_history_gives_low_confidence_not_a_crash(self):
        table = self.table.copy()
        table.iloc[-40:, table.columns.get_loc("gas_m3")] = np.nan
        advice = control.advise(self.model, table, self.good, target_m3_day=self.now * 5)
        self.assertEqual(advice.safety.confidence, "low")
        self.assertAlmostEqual(advice.feed_change_pct, 0.0)


if __name__ == "__main__":
    unittest.main()
