"""Moving parts of the Sim-Lite world (spec §7.8): the drifting victim.

The victim lives on the water plane and has three honest states:

- ``STRUGGLING`` — actively fighting the water; drifts with the current and
  consumes stamina;
- ``SWIMMING`` — still afloat but out of stamina (after ``stamina_s``);
- ``HOLDING_FLOTATION`` — grabbed the dropped flotation device; drift drops
  by half because the device acts as a sea anchor.

Drift is a constant current plus a small random walk.  The random walk uses
a per-victim ``random.Random(seed)``, which is deterministic across runs and
processes, so a simulated scenario is still reproducible.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from enum import StrEnum

__all__ = ["DriftingVictim", "VictimState"]


class VictimState(StrEnum):
    """The victim states named by §7.8."""

    SWIMMING = "SWIMMING"
    STRUGGLING = "STRUGGLING"
    HOLDING_FLOTATION = "HOLDING_FLOTATION"


@dataclass(slots=True)
class DriftingVictim:
    """A person in the water, drifting with the current."""

    victim_id: str
    pos_enu: tuple[float, float]
    state: VictimState = VictimState.STRUGGLING
    current_ms: tuple[float, float] = (0.3, 0.1)
    walk_sigma_m: float = 0.15
    stamina_s: float = 60.0
    flotation_radius_m: float = 15.0
    flotation_max_prob: float = 0.95
    seed: int = 0
    _rng: random.Random = field(init=False, repr=False)
    _struggling_s: float = field(default=0.0, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.victim_id:
            raise ValueError("victim_id must be non-empty")
        if self.walk_sigma_m < 0.0:
            raise ValueError("walk_sigma_m cannot be negative")
        if self.stamina_s <= 0.0:
            raise ValueError("stamina_s must be positive")
        if self.flotation_radius_m <= 0.0:
            raise ValueError("flotation_radius_m must be positive")
        if not 0.0 <= self.flotation_max_prob <= 1.0:
            raise ValueError("flotation_max_prob must be in [0, 1]")
        self._rng = random.Random(self.seed)

    @property
    def drift_scale(self) -> float:
        """Current multiplier: a flotation device halves the drift."""
        if self.state is VictimState.HOLDING_FLOTATION:
            return 0.5
        return 1.0

    def distance_to(self, east: float, north: float) -> float:
        """Horizontal distance from the victim to an ENU point."""
        return math.dist(self.pos_enu, (east, north))

    def step(self, dt_s: float) -> None:
        """Advance drift and stamina by ``dt_s`` virtual seconds."""
        if dt_s < 0.0:
            raise ValueError("dt_s cannot be negative")
        if dt_s == 0.0:
            return

        scale = self.drift_scale
        walk_e = self._rng.gauss(0.0, self.walk_sigma_m) * math.sqrt(dt_s)
        walk_n = self._rng.gauss(0.0, self.walk_sigma_m) * math.sqrt(dt_s)
        east = self.pos_enu[0] + self.current_ms[0] * scale * dt_s + walk_e
        north = self.pos_enu[1] + self.current_ms[1] * scale * dt_s + walk_n
        self.pos_enu = (east, north)

        if self.state is VictimState.STRUGGLING:
            self._struggling_s += dt_s
            if self._struggling_s >= self.stamina_s:
                self.state = VictimState.SWIMMING

    def flotation_probability(self, distance_m: float) -> float:
        """Probability that a device dropped at ``distance_m`` is grabbed."""
        if distance_m < 0.0:
            raise ValueError("distance_m cannot be negative")
        if distance_m >= self.flotation_radius_m:
            return 0.0
        return self.flotation_max_prob * (1.0 - distance_m / self.flotation_radius_m)

    def drop_flotation(self, distance_m: float) -> bool:
        """Try to hand the victim a flotation device.

        Returns ``True`` when the victim is holding it (now or already).
        """
        if self.state is VictimState.HOLDING_FLOTATION:
            return True
        if self._rng.random() >= self.flotation_probability(distance_m):
            return False
        self.state = VictimState.HOLDING_FLOTATION
        return True
