"""Live system without a broker. Run with:  python -m unittest discover tests"""
import copy
import json
import sys
import time
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from fastapi.testclient import TestClient

import replay_sensors
from biogas import bundles, closed_loop, data
from biogas import settings as cfg
from biogas.forecaster import feed_plan
from biogas.live.api import create_app
from biogas.live.messages import FEEDS, topic
from biogas.live.plant import LivePlant
from biogas.live.store import Store

START = pd.Timestamp("2016-04-01")


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = bundles.load_all("replay")
        cls.table, cls.feeds = data.load("hainan")
        cls.tank = replay_sensors.Tank(cls.table, cls.feeds, START)

    def setUp(self):
        self.store = Store(":memory:")
        self.store.load_history(self.table[: cfg.REPLAY_UNTIL])
        self.plant = LivePlant(self.store, self.models)
        self.addCleanup(self.store.close)
        self.rng, self.tank = np.random.default_rng(0), copy.deepcopy(type(self).tank)

    def send(self, sensor, payload):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return self.plant.receive(topic("hainan", sensor), raw)

    def messages(self, number, plans=True):
        day = START + pd.Timedelta(days=number)
        return replay_sensors.day_messages(
            self.table, self.feeds, day, number, self.rng, self.tank, False, plans)[0]

    def play(self, first, count, keep=lambda sensor, payload: True, plans=True):
        for number in range(first, first + count):
            for sensor, payload in self.messages(number, plans):
                if keep(sensor, payload):
                    self.send(sensor, payload)
        self.beat(START + pd.Timedelta(days=first + count))

    def beat(self, when):
        return self.send("heartbeat", {"time": pd.Timestamp(when).isoformat(), "value": 1})

    # ---------------------------------------------------------------- agreement
    def test_replay_models_never_saw_the_replayed_days(self):
        for bundle in self.models.values():
            self.assertLess(pd.Timestamp(bundle.trained_until), START)

    def test_live_path_equals_the_offline_model(self):
        self.play(0, 20)
        live = self.store.days(20)
        offline = self.table.loc[live.index]
        np.testing.assert_allclose(live["gas_m3"], offline["gas_m3"], rtol=1e-9)
        np.testing.assert_allclose(live[FEEDS], offline[FEEDS], atol=1e-9)
        self.assertEqual(list(live["status"]), list(offline["status"]))
        row = self.table.index.get_loc(live.index[-1])
        for forecast in self.plant.latest_forecasts():
            h = forecast["horizon"]
            model = self.models[h].models["known"]
            plan = feed_plan(self.table, self.feeds, [row], h)
            expected = model.predict(self.table, [row], plan)[0]
            self.assertAlmostEqual(forecast["gas_m3_day"] / expected, 1, delta=1e-3)

    # ---------------------------------------------------------------- bad input
    def test_bad_messages_are_turned_down_and_counted(self):
        self.play(0, 1)
        before = self.store.days(1)["gas_m3"].iloc[0]
        good_time = "2016-04-02T01:00:00"
        bad = [b"garbage", b"\xff\xfe", b"[1]", {"value": 3}, {"time": "soon", "value": 3},
               {"time": good_time, "value": "error"}, {"time": good_time, "value": True},
               {"time": good_time, "value": None}, {"time": good_time, "value": -50},
               {"time": good_time, "value": 1e9}, {"time": "2099-01-01T00:00:00", "value": 3},
               b'{"time": "2016-04-02T01:00:00", "value": NaN}']
        for payload in bad:
            with self.subTest(payload=payload):
                self.assertFalse(self.send("gas_m3", payload))
        self.assertFalse(self.send("humidity", {"time": good_time, "value": 55}))
        self.assertFalse(self.send("feed_plan", {"time": good_time, "days": {"2016-04-03": {"plastic": 1}}}))
        self.assertEqual(sum(r["count"] for r in self.store.rejected()), len(bad) + 2)
        self.assertEqual(self.store.days(1)["gas_m3"].iloc[0], before)

    def test_one_sensor_with_a_wrong_clock_cannot_close_a_day(self):
        self.play(0, 2)
        closed = self.store.last_day()
        self.send("ph", {"time": "2016-04-03T23:00:00", "value": 7.4})  # some hours fast
        self.assertFalse(self.send("ph", {"time": "2016-04-20T00:00:00", "value": 7.4}))
        self.assertEqual(self.store.last_day(), closed)

    def test_repeated_messages_change_nothing(self):
        for sensor, payload in self.messages(0) * 1:
            self.send(sensor, payload)
            self.send(sensor, payload)
        self.beat(START + pd.Timedelta(days=1))
        self.assertAlmostEqual(self.store.days(1)["gas_m3"].iloc[0], self.table.at[START, "gas_m3"])

    # ---------------------------------------------------------------- missing data
    def test_some_missing_hours_are_filled_but_not_most_of_a_day(self):
        def without(hours):
            return lambda s, p: s != "gas_m3" or pd.Timestamp(p["time"]).hour >= hours
        self.play(0, 1, without(5))
        true = self.table.at[START, "gas_m3"]
        self.assertAlmostEqual(self.store.days(1)["gas_m3"].iloc[0] / true, 1, delta=0.05)
        self.play(1, 1, without(10))
        day = self.store.days(1).iloc[0]
        self.assertTrue(np.isnan(day["gas_m3"]))
        self.assertEqual(day["status"], "no_log")

    def test_late_message_corrects_a_closed_day(self):
        lost = []
        self.play(0, 1, lambda s, p: s != "gas_m3" or lost.append((s, p)))
        self.assertTrue(np.isnan(self.store.days(1)["gas_m3"].iloc[0]))
        for message in lost:
            self.send(*message)
        self.assertAlmostEqual(self.store.days(1)["gas_m3"].iloc[0], self.table.at[START, "gas_m3"])

    def test_a_new_digester_without_history_starts_with_its_first_whole_day(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.plant = LivePlant(self.store, self.models)
        client = TestClient(create_app(self.plant, mqtt_port=1))
        self.assertEqual(client.get("/advice").status_code, 409)  # nothing to base it on yet
        # It starts at 05:00, so its first day is not whole and is not closed.
        self.play(0, 3, lambda s, p: pd.Timestamp(p["time"]) >= START + pd.Timedelta(hours=5))
        self.assertEqual(self.store.last_day(), (START + pd.Timedelta(days=2)).date())
        self.assertEqual(len(self.store.days(10)), 2)
        self.assertEqual(client.get("/advice").status_code, 200)

    def test_recommendations_follow_the_same_safety_check_as_the_feed(self):
        client = TestClient(create_app(self.plant, mqtt_port=1))
        self.play(0, 3)
        answer = client.get("/recommendations").json()
        self.assertEqual([i["domain"] for i in answer["items"]], ["heating", "buffer", "gas", "sensors"])
        self.assertEqual(answer["safety_level"], client.get("/advice").json()["safety_level"])
        heating = answer["items"][0]
        self.assertEqual(heating["level"], "ok")
        self.assertEqual(heating["based_on"][0]["source"], "assumed")  # the replay has no real temperature
        self.assertTrue(answer["not_measured"])

    def test_total_silence_for_days_is_survived(self):
        self.play(0, 3)
        self.beat(START + pd.Timedelta(days=8))
        self.beat(START + pd.Timedelta(days=8, minutes=1))
        self.assertEqual(self.store.last_day(), date(2016, 4, 8))
        self.assertEqual(list(self.store.days(5)["status"]), ["no_log"] * 5)
        for forecast in self.plant.latest_forecasts():
            self.assertEqual(forecast["confidence"], "low")
            self.assertGreater(forecast["gas_m3_day"], 0)

    def test_long_gas_outage_falls_back_to_the_equation(self):
        self.play(0, 12, lambda s, p: s != "gas_m3")
        for forecast in self.plant.latest_forecasts():
            self.assertEqual(forecast["method"], "equation_only")
            self.assertIsNone(forecast["gas_low"])
            self.assertEqual(forecast["confidence"], "low")
            self.assertGreater(forecast["gas_m3_day"], 0)

    def test_without_a_feed_plan_the_other_model_and_range_are_used(self):
        self.play(0, 2, plans=False)
        for forecast in self.plant.latest_forecasts():
            self.assertEqual((forecast["feed_plan"], forecast["confidence"]), ("unknown", "low"))
            wide = forecast["gas_high"] / forecast["gas_m3_day"]
            self.assertAlmostEqual(wide, self.models[forecast["horizon"]].error_range["unknown"][1], places=2)

    # ---------------------------------------------------------------- safety
    def test_acid_digester_raises_an_alarm_and_cuts_the_feed(self):
        self.play(0, 2)
        for hour in range(1, 8):
            when = f"2016-04-03T{hour:02d}:00:00"
            self.send("ph", {"time": when, "value": 6.2})
            self.beat(when)
        advice = self.plant.advice(target_m3_day=20000)
        self.assertEqual((advice["safety_level"], advice["feed_change_pct"]), ("stop", -100))
        self.assertEqual(self.store.events(1)[0]["level"], "alarm")

    def test_forecasts_in_an_alarm_say_that_they_are_uncertain(self):
        self.play(0, 1)
        self.assertEqual(self.plant.latest_forecasts()[0]["confidence"], "normal")
        day = START + pd.Timedelta(days=1)
        self.beat(day + pd.Timedelta(hours=23))
        for hour in (20, 21, 22):  # the median of two days counts, not one value
            self.send("vfa_alkalinity", {"time": (day + pd.Timedelta(hours=hour)).isoformat(), "value": 0.7})
        self.beat(day + pd.Timedelta(days=1))
        for forecast in self.plant.latest_forecasts():
            self.assertEqual(forecast["confidence"], "low")
            self.assertTrue(any("sick bacteria" in r for r in forecast["reasons"]))

    def test_without_gas_there_is_no_error_in_percent(self):
        self.play(0, 5)
        self.assertGreater(self.plant.performance()[0]["error_pct"], 0)
        self.store.db.execute("UPDATE daily SET gas_m3 = 0.001 WHERE date > '2016-04-01'")
        self.assertIsNone(self.plant.performance()[0]["error_pct"])

    def test_silent_ph_sensor_blocks_more_feed(self):
        self.play(0, 2, lambda s, p: s != "ph")
        advice = self.plant.advice(target_m3_day=20000)
        self.assertEqual((advice["safety_level"], advice["feed_change_pct"]), ("hold", 0))

    def test_very_acid_digester_is_not_fed_at_all(self):
        self.play(0, 2)
        self.send("vfa_alkalinity", {"time": "2016-04-03T10:00:00", "value": 1.5})
        self.assertTrue(self.beat("2016-04-03T11:00:00"))
        advice = self.plant.advice(target_m3_day=20000)
        self.assertEqual((advice["safety_level"], advice["feed_change_pct"]), ("stop", -100))
        self.assertEqual(sum(sum(day.values()) for day in advice["feed_plan"].values()), 0)
        self.assertEqual(self.store.events(1)[0]["level"], "alarm")

    def test_an_alarm_does_not_end_because_the_sensor_goes_silent(self):
        self.play(0, 2, lambda s, p: s != "vfa_alkalinity")
        self.assertEqual(self.plant.advice()["safety_level"], "hold")  # never measured
        self.send("vfa_alkalinity", {"time": "2016-04-03T10:00:00", "value": 0.8})
        self.play(2, 5, lambda s, p: s != "vfa_alkalinity")
        self.assertEqual(self.plant.advice()["safety_level"], "stop")
        self.send("vfa_alkalinity", {"time": "2016-04-08T01:00:00", "value": 0.1})
        self.beat("2016-04-08T02:00:00")
        self.assertEqual(self.plant.advice()["safety_level"], "normal")

    # ---------------------------------------------------------------- can the data be believed?
    def reasons(self):
        status = self.plant.status()
        return status["safety_level"], "; ".join(status["reasons"])

    def constant_ph(self, value, hours):
        """Two normal days, then hours in which only the pH never changes."""
        self.play(0, 2)
        self.assertEqual(self.reasons()[0], "normal")
        end = START + pd.Timedelta(days=2, hours=hours)
        for number in (2, 3):
            for sensor, payload in self.messages(number):
                if pd.Timestamp(payload["time"]) < end:
                    self.send(sensor, {**payload, "value": value} if sensor == "ph" else payload)

    def test_a_stuck_sensor_counts_as_missing(self):
        self.constant_ph(7.4, 25)
        level, text = self.reasons()
        self.assertEqual(level, "hold")
        self.assertIn("probably stuck: pH sensor (always 7.4)", text)
        sensors = self.plant.status()["sensors"]
        self.assertEqual([s for s, seen in sensors.items() if seen["stuck"]], ["ph"])
        self.assertIn("stuck", self.store.events(1)[0]["message"])
        self.send("ph", {"time": "2016-04-04T01:00:00", "value": 7.41})
        self.beat("2016-04-04T01:00:00")
        self.assertEqual(self.reasons()[0], "normal")

    def test_a_sensor_stuck_at_an_alarm_keeps_the_alarm(self):
        self.constant_ph(6.7, 30)
        self.assertEqual(self.reasons()[0], "stop")

    def test_equal_values_for_half_a_day_are_normal(self):
        self.constant_ph(7.4, 12)
        self.assertEqual(self.reasons()[0], "normal")

    def low_gas(self, first, count, share, keep=lambda sensor, payload: True):
        for number in range(first, first + count):
            for sensor, payload in self.messages(number):
                if sensor in ("gas_m3", "biocng_m3"):
                    payload = {**payload, "value": payload["value"] * share}
                if keep(sensor, payload):
                    self.send(sensor, payload)
        self.beat(START + pd.Timedelta(days=first + count))

    def test_much_less_gas_than_the_feed_should_give_is_an_alarm(self):
        self.play(0, 5)
        self.assertEqual(self.reasons()[0], "normal")
        self.low_gas(5, 3, 0.4)
        level, text = self.reasons()
        self.assertEqual(level, "reduce")
        self.assertIn("less gas than expected", text)
        again = LivePlant(self.store, self.models)  # nothing is forgotten by a restart
        self.assertEqual(again.status()["safety_level"], level)
        self.play(8, 5)
        self.assertNotIn("less gas", self.reasons()[1])

    def test_low_gas_counts_more_when_the_safety_sensors_are_missing(self):
        none, acids = set(), {"vfa_mg_l", "vfa_alkalinity"}
        for silent, level in [(none, "hold"), ({"ph"}, "reduce"), (acids, "reduce"), (acids | {"ph"}, "stop")]:
            with self.subTest(silent=silent):
                self.setUp()
                self.play(0, 5)
                self.low_gas(5, 3, 0.62, lambda s, p: s not in silent)
                self.assertEqual(self.reasons()[0], level)

    def test_days_without_gas_values_block_more_feed(self):
        self.play(0, 3)
        self.play(3, 2, lambda s, p: s != "gas_m3")
        level, text = self.reasons()
        self.assertEqual(level, "hold")
        self.assertIn("no gas values", text)

    def test_a_silent_gateway_is_not_normal(self):
        self.play(0, 2)
        self.assertEqual(self.reasons()[0], "normal")
        self.plant.heard -= cfg.GATEWAY_SILENT_MINUTES * 60 + 1
        level, text = self.reasons()
        self.assertEqual(level, "hold")
        self.assertIn("no message from the plant", text)
        self.assertIn("no message", self.store.events(1)[0]["message"])
        self.assertLessEqual(self.plant.advice(20000)["feed_change_pct"], 0)
        self.beat("2016-04-03T01:00:00")
        self.assertEqual(self.reasons()[0], "normal")
        self.plant.heard -= 1e6
        self.plant.recorded = True  # a recording just ends
        self.assertEqual(self.reasons()[0], "normal")

    def test_one_wrong_clock_does_not_block_the_control(self):
        self.play(0, 2)
        self.assertFalse(self.beat("2016-05-01T00:00:00"))
        self.assertEqual(self.store.last_day(), date(2016, 4, 2))
        self.assertTrue(self.beat("2016-04-03T01:00:00"))
        self.assertFalse(self.beat("2016-05-01T00:00:00"))  # the first one is forgotten
        self.assertTrue(self.beat("2016-05-01T00:01:00"))  # two in a row: it was an outage
        self.assertEqual(self.store.last_day(), date(2016, 4, 30))

    def test_replayed_acids_react_to_sick_bacteria(self):
        healthy, sick = copy.deepcopy(self.tank), copy.deepcopy(self.tank)
        for day in pd.date_range(START, periods=6):
            for _ in range(24):
                healthy.hour(day, np.random.default_rng(0), False)
                sick.hour(day, np.random.default_rng(0), True)
        self.assertGreater(sick.digester.acids, 2 * healthy.digester.acids)
        self.assertLess(sick.digester.ph(), healthy.digester.ph())

    # ---------------------------------------------------------------- service
    def test_restart_continues_where_it_stopped(self):
        self.play(0, 3)
        again = LivePlant(self.store, self.models)
        self.assertEqual(again.now, self.plant.now)
        self.plant = again
        self.play(3, 1)
        self.assertEqual(self.store.last_day(), date(2016, 4, 4))

    def test_failure_while_closing_a_day_leaves_nothing_half_done(self):
        self.play(0, 2)
        for sensor, payload in self.messages(2):
            self.send(sensor, payload)
        normal, calls = self.store.put_forecast, []

        def fail_on_third(row):
            calls.append(row)
            if len(calls) == 3:
                raise RuntimeError("crash")
            normal(row)

        self.store.put_forecast = fail_on_third
        with self.assertLogs("biogas.live", "ERROR"):
            self.assertFalse(self.beat("2016-04-04"))
        self.assertEqual(self.store.last_day(), date(2016, 4, 2))
        self.store.put_forecast = normal
        self.assertTrue(self.beat("2016-04-04"))  # the broker sends it again
        self.assertEqual(self.store.last_day(), date(2016, 4, 3))
        self.assertEqual(len(self.plant.latest_forecasts()), 4)

    def test_every_address_answers(self):
        client = TestClient(create_app(self.plant))  # not started, so no MQTT
        for moment in ("before any message", "after some days"):
            for path in ("/health", "/status", "/history?days=30", "/forecast", "/advice",
                         "/advice?target_m3_day=9000&horizon=14", "/performance", "/sensors",
                         "/forecast/past?horizon=7"):
                with self.subTest(moment=moment, path=path):
                    self.assertEqual(client.get(path).status_code, 200)
            answer = client.post("/what-if", json={"feed_change_pct": 30}).json()
            self.assertGreater(answer["gas_m3_day"], answer["gas_now_m3_day"])
            self.play(0, 10) if moment.startswith("before") else None
        self.assertEqual(client.get("/advice?horizon=3").status_code, 422)
        self.assertEqual(client.get("/advice?target_m3_day=-5").status_code, 422)
        self.assertEqual(client.post("/what-if", json={"feed_change_pct": 900}).status_code, 422)
        self.assertGreaterEqual(len(client.get("/performance").json()), 2)
        self.assertEqual(client.get("/sensors").json()["ph"]["stop"], [6.8, None])
        self.assertEqual(client.get("/sensors").json()["vfa_alkalinity"]["stop"], [None, 0.6])
        past = client.get("/forecast/past?horizon=1").json()
        self.assertEqual(len(past), 10)
        self.assertIsNone(past[-1]["truth"])  # tomorrow is not measured yet
        self.assertAlmostEqual(past[0]["truth"], self.table.at[pd.Timestamp(past[0]["target_day"]), "gas_m3"], places=0)



class Control(unittest.TestCase):
    """The simulated digester follows feed orders instead of history."""

    @classmethod
    def setUpClass(cls):
        cls.models = bundles.load_all("replay")
        cls.table, cls.feeds = data.load("hainan")
        cls.tank = replay_sensors.Tank(cls.table, cls.feeds, START, controlled=True)

    def setUp(self):
        self.tank = copy.deepcopy(type(self).tank)
        self.rng = np.random.default_rng(0)

    def order(self, number, days, **more):
        body = {"id": number, "time": "2016-04-01T00:00:00", "days": days, **more}
        return self.tank.take(json.dumps(body).encode())

    def fed(self, day):
        return sum(self.tank.feed_on(pd.Timestamp(day)).values())

    def messages(self, number, faults=False):
        day = START + pd.Timedelta(days=number)
        return replay_sensors.day_messages(
            self.table, self.feeds, day, number, self.rng, self.tank, faults, True)[0]

    def test_orders_count_from_their_day_and_the_last_one_stays(self):
        usual = self.fed("2016-04-01")
        self.assertGreater(usual, 10)
        self.assertTrue(self.order("a", {"2016-04-02": {"cassava": 5}, "2016-04-03": {"cassava": 6}})["accepted"])
        self.assertEqual([self.fed(f"2016-04-0{d}") for d in (1, 2, 3, 9)], [usual, 5, 6, 6])
        self.assertTrue(self.order("b", {"2016-04-03": {"cassava": 0}})["accepted"])
        self.assertEqual([self.fed(f"2016-04-0{d}") for d in (2, 3, 9)], [5, 0, 0])

    def test_impossible_and_older_orders_change_nothing(self):
        self.order("a", {"2016-04-05": {"cassava": 5}})
        for days in ({}, None, {"2016-04-06": {"gold": 1}}, {"2016-04-06": {"cassava": -1}},
                     {"soon": {"cassava": 1}}, {"2016-04-06": {"cassava": 240}}, {"2016-04-04": {"cassava": 1}}):
            with self.subTest(days=days):
                self.assertFalse(self.order("b", days)["accepted"])
        for raw in (b"garbage", b"5", b"null", b"{}"):
            self.assertFalse(self.tank.take(raw)["accepted"])
        self.assertEqual(self.fed("2016-04-09"), 5)

    def test_the_sensors_show_what_was_ordered(self):
        self.order("a", {"2016-04-01": {"cassava": 5}})
        sent = self.messages(0)
        feed = {s: p for s, p in sent if s.startswith("feed_") and s != "feed_plan"}
        self.assertEqual(feed["feed_cassava"]["value"], 5)
        self.assertEqual(sum(p["value"] for p in feed.values()), 5)
        sources = {p["source"] for s, p in sent if s not in ("feed_plan", "temperature_c")}
        self.assertEqual(sources, {"simulated"})  # nothing may look like a real measurement
        plan = next(p for s, p in sent if s == "feed_plan")["days"]
        self.assertTrue(all(sum(day.values()) == 5 for day in plan.values()))

    def test_the_run_ends_today_and_then_follows_the_clock(self):
        today = pd.Timestamp("2026-12-14")
        shift = replay_sensors.shift_to(today + pd.Timedelta(hours=15), days=3)
        sent = []
        with mock.patch.object(replay_sensors.mqtt, "Client"), \
                mock.patch.object(replay_sensors.SimulatedPlant, "publish",
                                  lambda _self, *message: sent.append(message) or mock.Mock()):
            plant = replay_sensors.SimulatedPlant(days=3, controlled=True, report=lambda _: None, shift=shift)
            plant.tank.patient = False  # no backend here, so do not wait for it
            days = plant.catch_up(0)
            self.assertEqual([str(d.date()) for d in days], ["2026-12-11", "2026-12-12", "2026-12-13"])
            self.assertEqual(sent[-1][1]["time"], "2026-12-14T00:00:00")

            def gas_hours(now):
                sent.clear()
                plant.follow_clock(pd.Timestamp(now))
                self.assertTrue(all(p["time"] <= now for _, p in sent))
                return [p["time"][8:13] for s, p in sent if s == "gas_m3"]

            self.assertEqual(gas_hours("2026-12-14T02:30:20"), ["14T00", "14T01", "14T02"])
            self.assertEqual(sent[-1], ("heartbeat", {"time": "2026-12-14T02:30:00", "value": 1, "source": "gateway"}))
            self.assertEqual(gas_hours("2026-12-14T02:30:40"), [])
            self.assertEqual(sent, [])  # nothing twice
            self.assertEqual(gas_hours("2026-12-15T01:00:00")[-3:], ["14T23", "15T00", "15T01"])

    def alive(self, when, automatic=False):
        self.tank.sign_of_life(json.dumps({"time": when, "automatic": automatic}).encode())

    def begin(self, day, seconds=0.05):
        self.tank.begin_day(pd.Timestamp(day), seconds)
        return self.tank.alone

    def test_without_contact_the_digester_gets_half_until_the_next_order(self):
        self.order("a", {"2016-04-01": {"cassava": 8}})
        self.alive("2016-04-02T00:00:00")
        self.assertFalse(self.begin("2016-04-03"))
        self.assertEqual(self.fed("2016-04-03"), 8)  # the last order counts for one day
        self.assertTrue(self.begin("2016-04-04"))
        self.assertEqual(self.fed("2016-04-04"), 4)
        self.alive("2016-04-04T01:00:00")  # contact is back, but the full feed would be a big step
        self.assertTrue(self.begin("2016-04-05"))
        self.assertTrue(self.order("b", {"2016-04-06": {"cassava": 5}})["accepted"])
        self.alive("2016-04-06T00:00:00")
        self.assertFalse(self.begin("2016-04-06"))
        self.assertEqual(self.fed("2016-04-06"), 5)

    def test_by_hand_days_without_an_order_are_normal(self):
        self.order("a", {"2016-04-01": {"cassava": 8}})
        self.alive("2016-04-19T23:00:00")
        self.assertFalse(self.begin("2016-04-20"))
        self.assertEqual(self.fed("2016-04-20"), 8)

    def test_automatic_control_that_sends_nothing_is_a_lost_contact(self):
        self.order("a", {"2016-04-02": {"cassava": 8}}, automatic=True)
        self.alive("2016-04-03T00:00:00", automatic=True)
        self.assertFalse(self.begin("2016-04-03"))
        self.alive("2016-04-04T00:00:00", automatic=True)
        self.assertTrue(self.begin("2016-04-04"))

    def test_a_stop_order_stays_a_stop_without_contact(self):
        self.order("a", {"2016-04-01": {"cassava": 0}})
        self.begin("2016-04-09")
        self.assertEqual(self.fed("2016-04-09"), 0)

    def test_signs_of_life_that_cannot_be_read_do_not_count(self):
        for raw in (b"garbage", b"null", b"{}", b'{"time": "soon"}', b'{"time": null}', b"[]"):
            with self.subTest(raw=raw):
                self.tank.sign_of_life(raw)
        self.assertEqual(self.tank.heard, START)

    def test_waiting_for_an_order_ends(self):
        self.order("a", {"2016-04-02": {"cassava": 5}}, automatic=True)
        began = time.monotonic()
        self.begin("2016-04-03", seconds=0.3)
        self.assertGreater(time.monotonic() - began, 0.25)
        self.begin("2016-04-04", seconds=0.3)  # nobody sends any more: no waiting every day
        self.assertLess(time.monotonic() - began, 0.5)

    def test_stuck_sensors_repeat_a_healthy_value(self):
        day = START + pd.Timedelta(days=80)
        self.tank.shown["ph"] = 7.31
        sent = replay_sensors.day_messages(
            self.table, self.feeds, day, 80, self.rng, self.tank, True, True, stuck=True)[0]
        self.assertEqual({p["value"] for s, p in sent if s == "ph"}, {7.31})

    def test_automatic_control_brings_a_sick_digester_back(self):
        """The whole loop without network: sensors, service, advice, order, digester."""
        past, _ = closed_loop.simulated_past()
        ph = {}
        for controlled in (True, False):
            self.setUp()
            store = Store(":memory:")
            self.addCleanup(store.close)
            store.load_history(past)
            plant = LivePlant(store, self.models)

            def say(sensor, payload):
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                plant.receive(topic("hainan", sensor), raw)

            for number in range(65):  # day 0 here is day 65 of the fault list, sick from 75 to 104
                day = START + pd.Timedelta(days=number)
                say("heartbeat", {"time": day.isoformat(), "value": 1})  # closes the day before
                if controlled:
                    order = self.order(str(number), plant.advice(9000)["feed_plan"])
                    self.assertTrue(order["accepted"])
                for sensor, payload in replay_sensors.day_messages(
                        self.table, self.feeds, day, number + 65, self.rng, self.tank, True, True)[0]:
                    say(sensor, payload)
            ph[controlled] = self.tank.digester.ph()
        self.assertGreater(ph[True], 7.0)
        self.assertLess(ph[False], 6.0)


if __name__ == "__main__":
    unittest.main()
