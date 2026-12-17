"""The live plant: turns sensor messages into daily totals, forecasts and advice.

Time is plant time, so a replay can run faster than real time. Only the heartbeat of the
gateway moves it forward. A single sensor with a wrong clock therefore cannot close a day.
The first heartbeat of a new day closes the day before: its totals are computed, and a
forecast is made for every horizon.

What happens when data is missing
    a few hours of gas missing   the day's total is scaled up from the hours received
    most of a day missing        the day's gas is unknown and the model skips it
    no feed plan                 the model tested without a plan is used, with its wider range
    gas missing for many days    the digestion equation alone is used, without a range

What happens when something cannot be believed (health.py has the checks)
    a sensor repeats its value   it counts as missing, so the feed is not raised
    much less gas than expected  alarm: less feed, or none when pH or acids are missing too
    no heartbeat for minutes     the feed is not raised. This is the only check in real time
    the clock jumps              more than a day ahead only counts when a second heartbeat agrees
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from threading import RLock

import numpy as np
import pandas as pd

from .. import control, health, methane, recommend
from .. import settings as cfg
from ..bundles import Bundle
from ..forecaster import prepare
from .messages import FEEDS, BadMessage, FeedPlan, parse, sensor_of
from .store import Store

log = logging.getLogger("biogas.live")
HISTORY_DAYS = 200  # long enough for the simulated tank to forget its start
RATIO_LIMITS = (0.4, 0.75)  # same limits as in the cleaning step
SAFETY_SENSORS = ["temperature_c", "ph", "vfa_mg_l", "vfa_alkalinity"]
CHECKED_FOR_REPEATS = [*SAFETY_SENSORS, "gas_m3"]
DAILY_SENSORS = {"gas_m3", "biocng_m3", *(f"feed_{f}" for f in FEEDS)}


def clean_number(value, digits=1):
    """Plain rounded number for JSON, None when unknown."""
    return None if value is None or not np.isfinite(value) else round(float(value), digits)


def silent_after(sensor: str) -> int:
    """Hours without a value after which a safety sensor counts as silent."""
    return cfg.ACID_HOURS if sensor.startswith("vfa") else cfg.SAFETY_HOURS


class LivePlant:
    """recorded: the messages are a recording that ends some day, so silence is no alarm."""

    def __init__(self, store: Store, bundles: dict[int, Bundle], recorded=False):
        self.store, self.bundles, self.recorded = store, bundles, recorded
        self.heard = time.monotonic()  # real time of the last heartbeat
        self.jump = None  # time of a heartbeat far ahead that waits for a second one
        self.checked_gas = None  # last result of the gas check and the day it is for
        self.lock = RLock()
        self.now = store.last_heartbeat()
        self.level = None  # last safety level, to report changes only once

    # ================================================================ messages in
    def receive(self, topic: str, payload: bytes) -> bool:
        """Handle one message. Returns False if it was turned down. Never raises."""
        with self.lock:
            try:
                message = parse(topic, payload)
                self._check_clock(message)
            except BadMessage as reason:
                when = self.now.isoformat() if self.now else ""
                self.store.add_rejected(sensor_of(topic), str(reason), when)
                return False
            # After a crash the broker sends the unfinished message again, so nothing of
            # it may be left behind.
            before = self.now, self.level
            try:
                with self.store.all_or_nothing():
                    self._accept(message)
            except Exception:
                self.now, self.level = before
                log.exception("could not process a message on %s", topic)
                return False
            return True

    def _check_clock(self, message):
        heartbeat = getattr(message, "sensor", None) == "heartbeat"
        known, last_day = self.now, self.store.last_day()
        if known is None and last_day:
            known = datetime.combine(last_day + timedelta(days=1), datetime.min.time())
        limit = timedelta(days=cfg.MAX_CLOCK_JUMP_DAYS if heartbeat else 1)
        if known and message.time > known + limit:
            raise BadMessage("time is too far ahead")
        if not heartbeat:
            return
        # One wrong clock must not block the control for weeks. After a real outage the next
        # heartbeat says the same.
        before, self.jump = self.jump, None
        if known and message.time > known + timedelta(days=1):
            if before is None or not timedelta(0) <= message.time - before <= timedelta(days=1):
                self.jump = message.time
                raise BadMessage("the clock jumps more than a day, waiting for a second heartbeat")

    def _accept(self, message):
        if isinstance(message, FeedPlan):
            self.store.add_plan(message)
            return
        self.store.add_reading(message)
        if message.sensor == "heartbeat":
            if self.now is None or message.time.date() > self.now.date():
                self._close_until(message.time.date() - timedelta(days=1))
            self.now = message.time if self.now is None else max(self.now, message.time)
            self.heard = time.monotonic()
            self._watch_safety()
        elif message.sensor in DAILY_SENSORS:
            last_day = self.store.last_day()
            if last_day is not None and message.time.date() <= last_day:
                self._late(message.time.date())

    def _late(self, day: date):
        """Data for a closed day: correct its totals. Old forecasts stay as they were."""
        if self.store.recent_values("heartbeat", *self._span(day)):  # the day was received live
            self.store.put_day(day, self._day_row(day))
            self.checked_gas = None

    @staticmethod
    def _span(day: date):
        start = datetime.combine(day, datetime.min.time())
        return start - timedelta(seconds=1), start + timedelta(days=1, seconds=-1)

    # ================================================================ closing a day
    def _close_until(self, last: date):
        previous = self.store.last_day()
        if previous is None:
            # A new digester without history: its first whole day is the first one to close.
            first = self.store.first_time("heartbeat")
            if first is None:
                return
            previous = first.date() - timedelta(days=first.time() == datetime.min.time())
        day = previous + timedelta(days=1)
        while day <= last:
            row = self._day_row(day)
            self.store.put_day(day, row)
            if row["status"] in ("no_log", "bad_meter"):
                self._event(day, "warning", f"gas of {day} is unknown ({row['gas_hours']} of 24 hours received)")
            self._make_forecasts(day)
            day += timedelta(days=1)

    def _event(self, day: date, level: str, text: str):
        self.store.add_event(datetime.combine(day, datetime.max.time()).replace(microsecond=0), level, text)

    def _total(self, sensor: str, day: date) -> tuple[float | None, int]:
        values = self.store.day_values(sensor, day)
        hours = len(values)
        return (sum(values) * 24 / hours if hours >= cfg.MIN_GAS_HOURS else None), hours

    def _day_row(self, day: date) -> dict:
        gas, hours = self._total("gas_m3", day)
        purified, _ = self._total("biocng_m3", day)
        row = {"gas_m3": gas, "biocng_m3": purified}
        for feed in FEEDS:
            values = self.store.day_values(f"feed_{feed}", day)
            row[feed] = sum(values) if values else None
        # Same meaning as in the cleaning step (data.py).
        if gas is None:
            status = "no_log"
        elif purified is not None and purified > gas:
            status, row["gas_m3"] = "bad_meter", None
        else:
            status = "stopped" if gas < 100 else "ok"
        ratio = purified / gas if status == "ok" and purified is not None else None
        good = ratio is not None and RATIO_LIMITS[0] <= ratio <= RATIO_LIMITS[1]
        return {**row, "status": status, "biocng_ratio": ratio if good else None, "gas_hours": hours}

    # ================================================================ forecasts
    def _history(self) -> pd.DataFrame:
        return self.store.days(HISTORY_DAYS)

    def _alarm(self) -> bool:
        return self._safety()[1].level in ("reduce", "stop")

    def _make_forecasts(self, day: date):
        history, alarm = self._history(), self._alarm()
        for horizon in self.bundles:
            plan = self.store.plan(day + timedelta(days=1), horizon)
            result = self._forecast(history, horizon, plan, alarm)
            result["reasons"] = "; ".join(result["reasons"])
            self.store.put_forecast(result)

    def _forecast(self, history: pd.DataFrame, horizon: int, plan: pd.DataFrame | None, alarm: bool) -> dict:
        bundle, day = self.bundles[horizon], history.index[-1]
        reasons = []
        kind = "unknown" if plan is None else "known"
        model = bundle.models[kind]
        table = prepare(history, model.feeds)
        if plan is None:
            tonnes = np.repeat(table[model.feeds].iloc[-7:].mean().to_numpy(float)[None], horizon, 0)
            reasons.append("no feed plan, recent feeding assumed to continue")
        else:
            tonnes = plan[model.feeds].to_numpy(float)

        if alarm:
            reasons.append("safety alarm, and the model cannot see sick bacteria: expect less gas")
        week = history.iloc[-7:]
        gas_days = int(week["gas_m3"].notna().sum())
        feed_gaps = int(week[model.feeds].isna().any(axis=1).sum())
        if gas_days < 5:
            reasons.append(f"gas known on only {gas_days} of the last 7 days")
        if feed_gaps:
            reasons.append(f"feed unknown on {feed_gaps} of the last 7 days")

        gas, method = float(model.predict_plans(history, tonnes[None])[0]), bundle.name
        low, high = (gas * r for r in bundle.error_range[kind])
        if not np.isfinite(gas):
            gas, method = self._equation_only(model, table, tonnes), "equation_only"
            low = high = np.nan
            reasons.append("not enough recent gas data, digestion equation used alone, range unknown")

        recent = history["gas_m3"]
        baseline = recent.ffill(limit=7).iloc[-1] if horizon == 1 else week["gas_m3"].mean()
        share = methane.estimate(methane.share_pct(history), cfg.METHANE_WINDOW).iloc[-1]
        return {
            "issue_day": str(day.date()),
            "horizon": horizon,
            "target_day": str((day + pd.Timedelta(days=horizon)).date()),
            "gas_m3_day": clean_number(gas),
            "gas_low": clean_number(low),
            "gas_high": clean_number(high),
            "methane_m3_day": clean_number(gas * share / 100),
            "baseline": clean_number(baseline),
            "feed_plan": kind,
            "method": method,
            "confidence": "low" if reasons else "normal",
            "reasons": reasons,
        }

    @staticmethod
    def _equation_only(model, table: pd.DataFrame, tonnes: np.ndarray) -> float:
        digestion = model.digestion
        store = digestion.stores(table[model.feeds])[-1]
        return float(digestion.project(store, tonnes)[-7:].mean())

    # ================================================================ safety and advice
    def reading(self) -> control.Reading:
        """Median of the last hours per sensor. None if a sensor has been silent.

        An alarm only ends with a new measurement. If the sensor that raised it goes silent or
        gets stuck, its last value still counts.
        """
        if self.now is None:
            return control.Reading()
        stuck = self._stuck()
        values = {}
        for sensor in SAFETY_SENSORS:
            since = self.now - timedelta(hours=silent_after(sensor))
            recent = self.store.recent_values(sensor, since, self.now)
            if not recent or sensor in stuck:
                last = self.store.last_value(sensor)
                recent = [last] if last is not None and control.is_alarm(sensor, last) else []
            values[sensor] = float(np.median(recent)) if recent else None
        return control.Reading(**values)

    def _stuck(self) -> dict[str, float]:
        """Sensors that repeat the same value, with that value."""
        found = {}
        for sensor in CHECKED_FOR_REPEATS:
            run = self.store.newest_run(sensor, self.now)
            # A gas flow of exactly nothing is normal while the plant stands still.
            if run and health.is_stuck(*run[:3]) and not (sensor == "gas_m3" and run[3] == 0):
                found[sensor] = run[3]
        return found

    def _gas_check(self) -> health.GasCheck:
        day = self.store.last_day()
        if self.checked_gas is None or self.checked_gas[0] != day:
            # Every bundle holds the same digestion equation, fitted on the same days.
            model = self.bundles[min(self.bundles)].models["known"]
            self.checked_gas = day, health.gas_check(self._history(), model)
        return self.checked_gas[1]

    def _safety(self) -> tuple[control.Reading, control.Safety, list[control.Finding]]:
        """The readings, the safety level, and what the checks found besides the readings."""
        reading, findings = self.reading(), []
        if not self.recorded and time.monotonic() - self.heard > cfg.GATEWAY_SILENT_MINUTES * 60:
            findings.append(control.Finding(
                "hold", f"no message from the plant for more than {cfg.GATEWAY_SILENT_MINUTES} minutes"))
        if self.now is not None:
            findings += health.stuck_findings(self._stuck())
            findings += health.gas_findings(self._gas_check(), reading)
        return reading, control.check_safety(reading, findings), findings

    def _watch_safety(self):
        reading, safety, _ = self._safety()
        if self.level is None and reading == control.Reading():
            return  # just started, no readings yet
        if safety.level != self.level:
            if self.level is not None or safety.level != "normal":
                text = "; ".join(safety.reasons) or "all readings are normal again"
                self.store.add_event(self.now, {"normal": "info", "hold": "warning",
                                                "reduce": "alarm", "stop": "alarm"}[safety.level], text)
            self.level = safety.level

    def advice(self, target_m3_day: float | None = None, horizon: int = 7) -> dict:
        with self.lock:
            bundle, history = self.bundles[horizon], self._history()
            reading, _, findings = self._safety()
            result = control.advise(
                bundle.models["known"], history, reading, target_m3_day,
                bundle.max_tonnes_day, bundle.error_range["known"], findings,
            )
        plan = result.feed_plan.round(2)
        return {
            "issue_day": str(history.index[-1].date()),
            "horizon": horizon,
            "safety_level": result.safety.level,
            "confidence": result.safety.confidence,
            "reasons": result.safety.reasons,
            "feed_change_pct": round(result.feed_change_pct),
            "restart": result.restart,
            "gas_m3_day": clean_number(result.gas_m3_day),
            "gas_low": clean_number(result.gas_low),
            "gas_high": clean_number(result.gas_high),
            "target_m3_day": target_m3_day,
            "target_met": result.target_met,
            "feed_plan": {str(d.date()): row.to_dict() for d, row in plan.iterrows()},
        }

    def recommendations(self) -> dict:
        """Advice for heating, acid buffer, gas and sensors, next to the feed advice.

        Made from the same safety check as the feed advice, so the two never disagree.
        """
        with self.lock:
            if self.now is None:
                snapshot = recommend.Snapshot(has_data=False)
                level = self._safety()[1].level
            else:
                snapshot, level = self._snapshot()
        return {
            "plant_time": self.now.isoformat() if self.now else None,
            "safety_level": level,
            "items": recommend.recommend(snapshot),
            "not_measured": recommend.NOT_MEASURED,
        }

    def _snapshot(self) -> tuple[recommend.Snapshot, str]:
        reading, safety, _ = self._safety()
        now, store = self.now, self.store

        def median(sensor, end, hours):
            values = store.recent_values(sensor, end - timedelta(hours=hours), end)
            return float(np.median(values)) if values else None

        latest = {row["sensor"]: row for row in store.latest()}
        silent = {}
        for sensor in [*SAFETY_SENSORS, "gas_m3"]:
            row = latest.get(sensor)
            age = (now - datetime.fromisoformat(row["time"])).total_seconds() / 3600 if row else None
            if age is None or age > silent_after(sensor):
                silent[sensor] = None if age is None else round(age, 1)
        days = store.days(cfg.USUAL_DAYS + 7)
        share = days["biocng_ratio"] * cfg.BIOCNG_PURITY * 100 if len(days) else pd.Series(dtype=float)
        recent, before = share.iloc[-7:], share.iloc[:-7]
        snapshot = recommend.Snapshot(
            reading=reading,
            temperature_day_ago=median("temperature_c", now - timedelta(days=1), cfg.SAFETY_HOURS),
            ratio_week_ago=median("vfa_alkalinity", now - timedelta(days=7), cfg.ACID_HOURS),
            methane_pct=float(recent.mean()) if recent.notna().sum() >= 4 else None,
            methane_usual_pct=float(before.median()) if before.notna().sum() >= 20 else None,
            gas_check=self._gas_check(),
            stuck=self._stuck(),
            silent=silent,
            gateway_silent=not self.recorded
            and time.monotonic() - self.heard > cfg.GATEWAY_SILENT_MINUTES * 60,
            sources={sensor: row["source"] for sensor, row in latest.items()},
        )
        return snapshot, safety.level

    def what_if(self, horizon: int, feed_change_pct: float) -> dict:
        """Forecast for recent feeding changed by a percentage from tomorrow on."""
        with self.lock:
            history, bundle, alarm = self._history(), self.bundles[horizon], self._alarm()
        feeds = bundle.models["known"].feeds
        usual = prepare(history, feeds)[feeds].iloc[-7:].mean()
        answers = {}
        for name, factor in (("now", 1.0), ("changed", 1 + feed_change_pct / 100)):
            plan = pd.DataFrame([usual * factor] * horizon)
            answers[name] = self._forecast(history, horizon, plan, alarm)
        tonnes = float(usual.sum() * (1 + feed_change_pct / 100))
        changed = answers["changed"]
        if tonnes > bundle.max_tonnes_day:
            changed["confidence"] = "low"
            changed["reasons"].append("more feed than the plant has shown it can run on")
        return {
            "horizon": horizon,
            "feed_change_pct": feed_change_pct,
            "tonnes_day": clean_number(tonnes),
            "gas_now_m3_day": answers["now"]["gas_m3_day"],
            **{k: changed[k] for k in ("gas_m3_day", "gas_low", "gas_high", "confidence", "reasons")},
        }

    # ================================================================ reading out
    def status(self) -> dict:
        with self.lock:
            if self.now is not None:
                self._watch_safety()  # silence is only noticed when somebody asks
            safety, latest = self._safety()[1], self.store.latest()
            stuck = self._stuck() if self.now is not None else {}
            rejected, last_day = self.store.rejected(), self.store.last_day()
            events = self.store.events(10)
        sensors = {}
        for row in latest:
            time = datetime.fromisoformat(row["time"])
            age = max((self.now - time).total_seconds() / 3600, 0) if self.now else 0
            sensors[row["sensor"]] = {
                "value": clean_number(row["value"], 3), "time": row["time"],
                "age_hours": round(age, 1), "source": row["source"], "stuck": row["sensor"] in stuck,
            }
        return {
            "plant_time": self.now.isoformat() if self.now else None,
            "last_closed_day": last_day.isoformat() if last_day else None,
            "safety_level": safety.level,
            "reasons": safety.reasons,
            "sensors": sensors,
            "turned_down": rejected,
            "events": events,
        }

    def latest_forecasts(self) -> list[dict]:
        with self.lock:
            table = self.store.forecasts(self.store.last_day())
        table = table.astype(object).where(table.notna(), None)
        return [{**row, "reasons": [r for r in row["reasons"].split("; ") if r]}
                for row in table.to_dict("records")]

    def history(self, days: int) -> list[dict]:
        with self.lock:
            table = self.store.days(days)
        table.insert(0, "date", table.index.strftime("%Y-%m-%d"))
        return table.astype(object).where(table.notna(), None).to_dict("records")

    def _with_truth(self) -> pd.DataFrame:
        """All forecasts made so far, next to the gas that was measured later."""
        with self.lock:
            made, days = self.store.forecasts(), self.store.days(100000)
        if made.empty:
            return made.assign(truth=[])
        gas = days["gas_m3"]
        truth = {1: gas, 0: gas.rolling(7, min_periods=5).mean()}
        target = pd.to_datetime(made["target_day"])
        made["truth"] = [truth[int(h == 1)].get(d, np.nan) for h, d in zip(made["horizon"], target)]
        return made

    def past_forecasts(self, horizon: int, days: int) -> list[dict]:
        """Forecasts by the day they were made for, with the measured gas if it is known."""
        made = self._with_truth()
        made = made[made["horizon"] == horizon].tail(days)
        made = made[["target_day", "gas_m3_day", "gas_low", "gas_high", "truth"]].round(1)
        return made.astype(object).where(made.notna(), None).to_dict("records")

    def performance(self) -> list[dict]:
        """Score the forecasts made so far."""
        made = self._with_truth().dropna(subset=["truth", "gas_m3_day", "baseline"])
        out = []
        for (horizon, plan), part in made.groupby(["horizon", "feed_plan"]):
            mean = part["truth"].mean()
            if mean < 0.01 * part["gas_m3_day"].mean():  # no gas left, a share of nothing means nothing
                mean = np.nan
            ranged = part.dropna(subset=["gas_low", "gas_high"])
            inside = ranged["truth"].between(ranged["gas_low"], ranged["gas_high"])
            out.append({
                "horizon": int(horizon), "feed_plan": plan, "forecasts": len(part),
                "error_pct": clean_number((part["gas_m3_day"] - part["truth"]).abs().mean() / mean * 100),
                "baseline_error_pct": clean_number((part["baseline"] - part["truth"]).abs().mean() / mean * 100),
                "inside_80pct_range_pct": clean_number(inside.mean() * 100),
            })
        return out
