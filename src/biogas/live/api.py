"""Model service: listens to the sensors over MQTT and answers over HTTP.

The interactive description of all addresses is at /docs.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from ..control import LIMITS
from .messages import SENSORS
from .plant import LivePlant, silent_after

log = logging.getLogger("biogas.live")


class WhatIf(BaseModel):
    feed_change_pct: float = Field(ge=-100, le=100, description="Change against the last 7 days")
    horizon: int = 7


def connect(plant: LivePlant, name: str, host: str, port: int) -> mqtt.Client:
    """Start listening. Keeps trying when the broker is away."""
    # The session lasts, so the broker keeps messages while this service restarts. A new
    # database gets a new name, so it never receives messages left over from an old one.
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"model-service-{name}-{plant.store.id}",
        clean_session=False,
    )

    def on_connect(client, _data, _flags, reason, _properties):
        if reason.is_failure:
            log.warning("broker refused the connection: %s", reason)
        else:
            client.subscribe(f"biogas/{name}/+", qos=1)
            log.info("connected to the broker")

    client.on_connect = on_connect
    client.on_message = lambda _client, _data, message: plant.receive(message.topic, message.payload)
    client.reconnect_delay_set(1, 30)
    client.connect_async(host, port)
    client.loop_start()
    return client


def create_app(plant: LivePlant, name="hainan", mqtt_host="127.0.0.1", mqtt_port=1883):
    state = {}

    @asynccontextmanager
    async def lifespan(_app):
        state["mqtt"] = connect(plant, name, mqtt_host, mqtt_port)
        yield
        state["mqtt"].disconnect()
        state["mqtt"].loop_stop()

    app = FastAPI(title="Biogas model service", version="1.0", lifespan=lifespan)

    def has_days():
        # A new digester has no closed day yet, so there is nothing to base advice on.
        with plant.lock:  # the store is shared with the thread that takes the messages
            day = plant.store.last_day()
        if day is None:
            raise HTTPException(409, "No advice yet: this digester has not sent a complete day of readings.")

    def known(horizon: int) -> int:
        if horizon not in plant.bundles:
            raise HTTPException(422, f"horizon must be one of {sorted(plant.bundles)}")
        return horizon

    @app.get("/health")
    def health():
        """Is the service running, and is it connected to the sensors?"""
        bundle = plant.bundles[min(plant.bundles)]
        return {
            "status": "ok",
            "mqtt_connected": "mqtt" in state and state["mqtt"].is_connected(),
            "plant": name,
            "run_id": plant.store.id,  # changes when the service starts with a fresh database
            "model": bundle.name,
            "model_trained_until": bundle.trained_until,
        }

    @app.get("/sensors")
    def sensors():
        """Known sensors: unit, believable range and, for safety sensors, the limits."""
        known = {s: {"unit": unit, "low": low, "high": high} for s, (unit, low, high) in SENSORS.items()}
        for sensor, limits in LIMITS.items():
            known[sensor] |= {**limits, "silent_after_hours": silent_after(sensor)}
        return known

    @app.get("/status")
    def status():
        """Latest sensor values, safety level, turned-down messages and recent events."""
        return plant.status()

    @app.get("/history")
    def history(days: int = Query(60, ge=1, le=1000)):
        """Daily totals."""
        return plant.history(days)

    @app.get("/forecast")
    def forecast():
        """Forecasts made when the last day closed, one per horizon."""
        return plant.latest_forecasts()

    @app.get("/forecast/past")
    def past_forecasts(horizon: int = 7, days: int = Query(120, ge=1, le=1000)):
        """Earlier forecasts next to the gas measured later."""
        return plant.past_forecasts(known(horizon), days)

    @app.get("/advice")
    def advice(target_m3_day: float | None = Query(None, gt=0), horizon: int = 7):
        """How much to feed. Without a target the present feed is kept if that is safe."""
        has_days()
        return plant.advice(target_m3_day, known(horizon))

    @app.get("/recommendations")
    def recommendations():
        """Advice for heating, acid buffer, gas and sensors. Only the feed is changed by the system."""
        return plant.recommendations()

    @app.post("/what-if")
    def what_if(question: WhatIf):
        """What happens to the gas if the feed is changed from tomorrow on?"""
        has_days()
        return plant.what_if(known(question.horizon), question.feed_change_pct)

    @app.get("/performance")
    def performance():
        """Error of the forecasts made so far, next to carrying the recent value forward."""
        return plant.performance()

    return app
