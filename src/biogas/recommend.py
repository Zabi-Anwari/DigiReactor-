"""Recommendations for the parts of the digester besides the feed.

The feed is the only part this system can change (control.py). For heating, acid buffer, gas
quality and the sensors it gives advice that a person carries out. Every advisor is a small rule
set on the same snapshot of the plant:

    advisor(snapshot) -> Recommendation

To use a trained model for one part later, write a function with the same signature, set
`made_by` to the model's name, and put it in ADVISORS in place of the rule. The safety rules of
control.py stay above every advisor: they alone decide the feed.

Limits come from settings.py, with their sources or marked ASSUMPTION. No advisor gives a dose,
because a dose needs the digester volume and a titration on site.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from . import control, health
from . import settings as cfg

LEVELS = ("none", "ok", "tip", "check", "act")  # none: no data. Only check and act are problems.
SAFETY_SENSORS = ("temperature_c", "ph", "vfa_mg_l", "vfa_alkalinity")
NAMES = {"temperature_c": "temperature", "ph": "pH", "vfa_mg_l": "acid", "vfa_alkalinity": "acid ratio",
         "gas_m3": "gas meter", "biocng_m3": "purified gas meter"}


@dataclass
class Snapshot:
    """What the advisors may look at. None means not known."""

    reading: control.Reading = field(default_factory=control.Reading)
    temperature_day_ago: float | None = None  # same median, 24 hours earlier
    ratio_week_ago: float | None = None  # acid ratio 7 days earlier
    methane_pct: float | None = None  # methane share of the last 7 days
    methane_usual_pct: float | None = None  # its usual level before that
    gas_check: health.GasCheck | None = None
    stuck: dict[str, float] = field(default_factory=dict)
    silent: dict[str, float] = field(default_factory=dict)  # sensor -> hours without a value
    gateway_silent: bool = False
    sources: dict[str, str] = field(default_factory=dict)  # sensor -> replay, simulated, assumed, sensor
    has_data: bool = True


@dataclass
class Recommendation:
    domain: str
    title: str
    level: str
    action: str
    why: str
    controls: str  # what a person changes, or would change
    based_on: list[dict] = field(default_factory=list)
    made_by: str = "rules"
    automatic: bool = False  # only the feed can be changed by this system


def _value(snapshot: Snapshot, name: str, value, unit: str, sensor: str | None = None) -> dict:
    return {"name": name, "value": None if value is None else round(float(value), 2), "unit": unit,
            "source": snapshot.sources.get(sensor) if sensor else None}


def _no_data(domain, title, controls, what) -> Recommendation:
    return Recommendation(domain, title, "none", f"No {what} yet.", "The advice starts with the first readings.", controls)


# ---------------------------------------------------------------- heating
def heating(s: Snapshot) -> Recommendation:
    domain, title, controls = "heating", "Heating", "heater setpoint"
    temp = s.reading.temperature_c
    if not s.has_data:
        return _no_data(domain, title, controls, "temperature")
    based = [_value(s, f"Temperature, {cfg.SAFETY_HOURS} h", temp, "°C", "temperature_c")]
    if temp is None:
        return Recommendation(domain, title, "check", "Check the temperature sensor.",
                              "No temperature value, so nobody can see whether the heater works.", controls, based)
    change = None if s.temperature_day_ago is None else temp - s.temperature_day_ago
    if change is not None:
        based.append(_value(s, "Change in 24 h", change, "°C"))
    low, high = control.LIMITS["temperature_c"]["normal"]
    goal, step = cfg.TEMPERATURE_SETPOINT, cfg.TEMPERATURE_STEP_DAY
    slowly = f"Bring it back to {goal:.1f} °C by at most {step:.0f} °C a day."
    if temp < low:
        return Recommendation(domain, title, "act", "Raise the heating and check the heater.",
                              f"{temp:.1f} °C is below {low:.0f} °C, where the bacteria slow down. {slowly}",
                              controls, based)
    if temp > high:
        return Recommendation(domain, title, "act", "Lower the heating and check the heater control.",
                              f"{temp:.1f} °C is above {high:.0f} °C. {slowly}", controls, based)
    if change is not None and abs(change) > step:
        way = "fell" if change < 0 else "rose"
        return Recommendation(domain, title, "check", "Check the heater and keep the temperature steady.",
                              f"The temperature {way} {abs(change):.1f} °C in 24 hours. Methane formers"
                              f" need a steady temperature. Cold feed or a heater fault can cause this.", controls, based)
    lower, upper = cfg.TEMPERATURE_RANGE
    if not lower <= temp <= upper:
        way = "Raise" if temp < lower else "Lower"
        return Recommendation(domain, title, "tip", f"{way} the heater setpoint a little.",
                              f"{temp:.1f} °C is safe but outside the usual {lower:.0f} to {upper:.0f} °C. "
                              f"Move toward {goal:.1f} °C by at most {step:.0f} °C a day.", controls, based)
    steady = "" if change is None else f", {abs(change):.1f} °C change in 24 hours"
    return Recommendation(domain, title, "ok", "Keep the heater setting.",
                          f"{temp:.1f} °C is in the usual range{steady}.", controls, based)


# ---------------------------------------------------------------- acids and buffer
def buffer(s: Snapshot) -> Recommendation:
    domain, title, controls = "buffer", "Acids and buffer", "buffer dosing and sampling"
    r = s.reading
    if not s.has_data:
        return _no_data(domain, title, controls, "pH or acid values")
    based = [_value(s, f"pH, {cfg.SAFETY_HOURS} h", r.ph, "", "ph"),
             _value(s, f"FOS/TAC, {cfg.ACID_HOURS} h", r.vfa_alkalinity, "", "vfa_alkalinity")]
    ph, ratio = r.ph, r.vfa_alkalinity
    if ph is None and ratio is None:
        return Recommendation(domain, title, "check", "Take a sample and titrate FOS/TAC.",
                              "No pH and no acid values, so an acid build-up would not be seen.", controls, based)
    stable, reduce = cfg.VFA_ALKALINITY_STABLE, cfg.VFA_ALKALINITY_REDUCE
    low_ph = ph is not None and ph < cfg.PH_NORMAL[0]
    if (ph is not None and ph < cfg.PH_STOP) or (ratio is not None and ratio > reduce and low_ph):
        return Recommendation(domain, title, "act", "Ask about adding a buffer, and measure FOS/TAC every day.",
                              "The acids have used up much of the buffer and the pH is low. A buffer such as "
                              "sodium bicarbonate raises it; the dose follows from a titration on site. "
                              "The feed advice cuts the feed at the same time.", controls, based)
    if ratio is not None and ratio > reduce:
        return Recommendation(domain, title, "check", "Measure FOS/TAC every day and have a buffer ready.",
                              f"Acid ratio {ratio:.2f} is above {reduce}. The pH still holds, but the acids "
                              "are building up.", controls, based)
    if ph is not None and ph > cfg.PH_LIMIT[1]:
        return Recommendation(domain, title, "check", "Have ammonia measured in the lab.",
                              f"pH {ph:.2f} is above {cfg.PH_LIMIT[1]}. At a high pH more ammonia is free, "
                              "and free ammonia slows the bacteria.", controls, based)
    rise = None if ratio is None or s.ratio_week_ago is None else ratio - s.ratio_week_ago
    if rise is not None:
        based.append(_value(s, "FOS/TAC change, 7 days", rise, ""))
    if (ratio is not None and ratio > stable) or low_ph:
        what = f"acid ratio {ratio:.2f} is above {stable}" if ratio is not None and ratio > stable else f"pH {ph:.2f} is below {cfg.PH_NORMAL[0]}"
        return Recommendation(domain, title, "tip", "Take FOS/TAC samples every day for a while.",
                              f"No buffer needed yet, but the {what}.", controls, based)
    if rise is not None and rise >= cfg.ACID_RATIO_RISE:
        return Recommendation(domain, title, "tip", "Take FOS/TAC samples more often.",
                              f"The acid ratio rose by {rise:.2f} in 7 days. It is still normal.", controls, based)
    shown = " and ".join(t for t in (ratio is not None and f"acid ratio {ratio:.2f}", ph is not None and f"pH {ph:.2f}") if t)
    return Recommendation(domain, title, "ok", "No buffer needed.", f"The {shown} are normal.", controls, based)


# ---------------------------------------------------------------- gas quality
def gas(s: Snapshot) -> Recommendation:
    domain, title, controls = "gas", "Gas", "gas line and meters"
    if not s.has_data:
        return _no_data(domain, title, controls, "gas values")
    based = [_value(s, "Methane, 7 days", s.methane_pct, "%", "biocng_m3"),
             _value(s, "Usual share", s.methane_usual_pct, "%")]
    check = s.gas_check
    if check is not None and check.share is not None:
        based.append(_value(s, "Gas against expected", check.share * 100, "%", "gas_m3"))
    if check is not None and (check.low or check.very_low):
        # As in the safety rules: low gas asks for a check, very low gas for action.
        return Recommendation(domain, title, "act" if check.very_low else "check",
                              "Check the gas meter and the gas line for leaks, then take an acid sample.",
                              "The digester gives much less gas than its feed should give. A leak, a wrong meter "
                              "or sick bacteria can cause this. The feed is not raised meanwhile.", controls, based)
    if check is not None and check.unknown:
        return Recommendation(domain, title, "check", "Check the gas meter.",
                              f"No gas values for {cfg.GAS_CHECK_DAYS} days.", controls, based)
    share, usual = s.methane_pct, s.methane_usual_pct
    if share is not None and usual is not None and share < usual - cfg.METHANE_DROP_POINTS:
        return Recommendation(domain, title, "check", "Check the gas line for air leaks and watch the acids.",
                              f"Methane share {share:.0f} % is well below its usual {usual:.0f} %. Air in the gas "
                              "or an overloaded digester can cause this.", controls, based)
    if share is None:
        return Recommendation(domain, title, "ok", "Nothing to do.",
                              "The gas meter reports. There is no methane value to check yet.", controls, based)
    usual_text = f"its usual {usual:.0f} %" if usual is not None else "nothing to compare with yet"
    return Recommendation(domain, title, "ok", "Nothing to do.",
                          f"Methane share {share:.0f} %, against {usual_text}.", controls, based)


# ---------------------------------------------------------------- sensors and samples
def sensors(s: Snapshot) -> Recommendation:
    domain, title, controls = "sensors", "Sensors", "maintenance"
    if not s.has_data:
        return _no_data(domain, title, controls, "sensor messages")
    based = [_value(s, f"{NAMES.get(k, k).capitalize()} silent", v, "h") for k, v in s.silent.items()]
    based += [_value(s, f"{NAMES.get(k, k).capitalize()} repeats", v, "", k) for k, v in s.stuck.items()]
    if s.gateway_silent:
        return Recommendation(domain, title, "act", "Check the gateway and its network.",
                              f"No message from the plant for more than {cfg.GATEWAY_SILENT_MINUTES} minutes.", controls, based)
    if s.stuck:
        names = " and ".join(NAMES.get(k, k) for k in s.stuck)
        return Recommendation(domain, title, "act", f"Clean and calibrate the {names} sensor.",
                              "It repeats the same value, so it no longer measures. Its value counts as missing.",
                              controls, based)
    if s.silent:
        names = " and ".join(NAMES.get(k, k) for k in s.silent)
        lab = all(k in ("vfa_mg_l", "vfa_alkalinity") for k in s.silent)
        action = "Take an acid sample (FOS/TAC titration)." if lab else f"Check the {names} sensor and its cable."
        return Recommendation(domain, title, "check", action, f"No recent value from the {names} sensor.", controls, based)
    return Recommendation(domain, title, "ok", "Nothing to do.", "All sensors report and none is stuck.", controls, based)


ADVISORS: dict[str, Callable[[Snapshot], Recommendation]] = {
    "heating": heating, "buffer": buffer, "gas": gas, "sensors": sensors,
}

# Parts of a digester that no sensor here watches. Shown so that nobody thinks they are covered.
NOT_MEASURED = [
    {"name": "Mixing", "needs": "agitator run time or power"},
    {"name": "Foam and fill level", "needs": "a level or foam sensor"},
    {"name": "Hydrogen sulfide", "needs": "an H2S value of the gas"},
    {"name": "Ammonia", "needs": "a lab value"},
    {"name": "Loading rate", "needs": "the tank volume and the dry matter of the feed"},
]


def recommend(snapshot: Snapshot) -> list[dict]:
    return [asdict(advisor(snapshot)) for advisor in ADVISORS.values()]
