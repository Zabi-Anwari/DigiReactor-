"""A simulated digester that reacts to what it is fed, for testing the controller.

It shares no equation with the controller's model. The controller thinks in stores of
undigested feed. This digester has living bacteria that can be overloaded:

    feed --> digestible solids --acid formers--> acids --methane formers--> methane

Bacteria, acids and methane: modified Hill model, fitted to a reactor fed dairy manure
    Haugen, Bakke, Lie 2013, doi:10.4173/mic.2013.2.1, equations 19-28 and table 11.
pH: carbonate balance and the pH brake on methane formers, with the constants of ADM1 as
    implemented for BSM2 (bsm2-python). The paper above has no pH, which matters for pig manure.
    When acids use up the buffer, pH falls, methane formers slow down and acids rise faster.

ASSUMPTION marks values that neither the papers nor the plant data give.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

# ---------------------------------------------------------------- Haugen et al. 2013, table 11
K1, K2, K3, K5 = 3.89, 1.76, 31.7, 26.3  # yields
KS, KSC = 15.5, 3.0  # g/L, half-speed level of solids and of acids
KD, KDC = 0.02, 0.02  # 1/day, death rates
ACID_SHARE = 0.69  # g acids per g digestible solids in stored manure
GROWTH = (0.013, -0.129)  # 1/day, highest growth rate = 0.013 * deg C - 0.129 (20 to 60 deg C)

# ---------------------------------------------------------------- ADM1 as in BSM2
PH_UPPER, PH_LOWER = 7.0, 6.0  # methane formers on acetate
_R = 0.083145  # bar L / (mol K)


def carbonate(temp_c: float) -> tuple[float, float]:
    """Acid constant of CO2 (mol/L) and its solubility (mol/L/bar)."""
    factor = (1 / 298.15 - 1 / (temp_c + 273.15)) / (100 * _R)
    return 10**-6.35 * np.exp(7646.0 * factor), 0.035 * np.exp(-19410.0 * factor)


def ph_brake(ph: float) -> float:
    """1 at normal pH, one half at pH 6.5, close to 0 at pH 6."""
    n = 3.0 / (PH_UPPER - PH_LOWER)
    middle = (PH_UPPER + PH_LOWER) / 2
    return 1 / (1 + 10 ** (n * (middle - ph)))


def growth_limit(temp_c: float) -> float:
    return max(GROWTH[0] * temp_c + GROWTH[1], 0.0)


@dataclass(frozen=True)
class Plant:
    """What makes one digester differ from another."""

    solids: dict[str, float]  # kg digestible solids per tonne of feed, fitted to Hainan gas
    acids: dict[str, float]  # g acids per g digestible solids in the feed
    volume: float = 3500.0  # m3. ASSUMPTION: about 3 kg digestible solids per m3 a day
    flow: float = 140.0  # m3/day with added water. ASSUMPTION: 25 days retention, see settings
    biomass_ratio: float = 1.0  # stirred tank: bacteria leave with the liquid
    alkalinity: float = 0.15  # mol/L. ASSUMPTION: gives the usual pH of about 7.4
    methane_share: float = 0.57  # methane in biogas, the rest is taken as CO2


@dataclass
class Digester:
    plant: Plant
    # g/L: digestible solids, acids, acid formers, methane formers
    state: np.ndarray = field(default_factory=lambda: np.array([5.0, 1.0, 1.3, 0.4]))
    steps: int = 24  # per day

    def copy(self) -> "Digester":
        return replace(self, state=self.state.copy())

    @property
    def acids(self) -> float:
        """g/L, as acetic acid"""
        return float(self.state[1])

    def ph(self, temp_c: float = 36.5, acids: float | None = None) -> float:
        acids = self.acids if acids is None else acids
        bicarbonate = self.plant.alkalinity - acids / 60.05
        ka, solubility = carbonate(temp_c)
        dissolved = solubility * (1 - self.plant.methane_share)
        # Without any buffer left the pH is simply very low.
        return float(-np.log10(ka) + np.log10(max(bicarbonate, 1e-4) / dissolved))

    def acid_ratio(self) -> float:
        """Acids to alkalinity, both in mg/L, alkalinity as CaCO3."""
        return self.acids / (self.plant.alkalinity * 50.04)

    def day(self, feed: dict[str, float], temp_c: float = 36.5, health: float = 1.0,
            strength: float = 1.0, hours: int = 24) -> float:
        """Run one day, or only some hours of it, and return the biogas in m3.

        feed      tonnes of each feed in a day, spread over the day
        health    growth of methane formers, 1 is normal, less when something poisons them
        strength  digestible solids in the delivered feed, 1 is normal
        """
        p = self.plant
        flow = max(p.flow, sum(feed.values()))  # more feed than that pushes out more liquid
        thinning = flow / p.volume
        kilos = {name: tonnes * p.solids[name] * strength for name, tonnes in feed.items()}
        solids_in = sum(kilos.values()) / p.volume  # g/L a day
        acids_in = sum(kilos[name] * p.acids[name] for name in kilos) / p.volume
        top = growth_limit(temp_c)
        loss = thinning / p.biomass_ratio

        def change(s):
            solids, acids, formers, methane_formers = s
            mu = top * solids / (KS + solids)
            mu_c = top * health * ph_brake(self.ph(temp_c, acids)) * acids / (KSC + acids)
            return np.array([
                solids_in - solids * thinning - mu * K1 * formers,
                acids_in - acids * thinning + mu * K2 * formers - mu_c * K3 * methane_formers,
                (mu - KD - loss) * formers,
                (mu_c - KDC - loss) * methane_formers,
            ]), mu_c * K5 * methane_formers

        h, s, methane = 1 / self.steps, self.state, 0.0
        for _ in range(self.steps * hours // 24):
            a, ga = change(s)
            b, gb = change(np.maximum(s + h / 2 * a, 0))
            c, gc = change(np.maximum(s + h / 2 * b, 0))
            d, gd = change(np.maximum(s + h * c, 0))
            s = np.maximum(s + h / 6 * (a + 2 * b + 2 * c + d), 0)
            methane += h / 6 * (ga + 2 * gb + 2 * gc + gd)  # L methane per L
        self.state = s
        return float(methane * p.volume / p.methane_share)
