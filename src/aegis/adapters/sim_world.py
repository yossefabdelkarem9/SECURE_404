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

import asyncio
import contextlib
import math
import random
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

from pydantic import Field, model_validator

from aegis.contracts import Frozen
from aegis.core.clock import Clock
from aegis.core.world_config import load_world_config
from aegis.core.yaml_io import read_yaml_mapping

from .faults import Fault, FaultInjector, FaultKind

__all__ = [
    "DriftingVictim",
    "ScenarioFault",
    "ScenarioSpec",
    "ScenarioVictim",
    "SimWorld",
    "VictimState",
]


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


class ScenarioVictim(Frozen):
    """One seeded victim in a replayable Sim-Lite scenario."""

    victim_id: str = Field(min_length=1)
    pos_enu: tuple[float, float]
    state: VictimState = VictimState.STRUGGLING
    current_ms: tuple[float, float] = (0.3, 0.1)
    walk_sigma_m: float = Field(default=0.15, ge=0.0)
    stamina_s: float = Field(default=60.0, gt=0.0)
    flotation_radius_m: float = Field(default=15.0, gt=0.0)
    flotation_max_prob: float = Field(default=0.95, ge=0.0, le=1.0)
    seed: int = 0

    @model_validator(mode="after")
    def _validate_position(self) -> Self:
        east, north = self.pos_enu
        if east < 0.0 or north < 0.0:
            raise ValueError("scenario victim position must be in the water quadrant")
        return self


class ScenarioFault(Frozen):
    """One scheduled fault attached to a drone in a scenario."""

    drone_id: str = Field(min_length=1)
    kind: FaultKind
    start_s: float = Field(default=0.0, ge=0.0)
    duration_s: float | None = Field(default=None, gt=0.0)
    magnitude: float = Field(default=1.0, ge=0.0)
    direction_deg: float = Field(default=0.0, ge=0.0, lt=360.0)


class ScenarioSpec(Frozen):
    """Strict replayable scenario definition."""

    name: str = Field(min_length=1)
    seed: int = 0
    zone: str = Field(default="EAST_COAST_A", min_length=1)
    wind: tuple[float, float] = (0.0, 0.0)
    victims: tuple[ScenarioVictim, ...] = ()
    faults: tuple[ScenarioFault, ...] = ()
    acceptance: dict[str, float | bool] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> Self:
        data = read_yaml_mapping(path)
        try:
            return cls.model_validate(data)
        except ValueError as exc:
            raise ValueError(f"{path}: invalid scenario: {exc}") from exc


class SimWorld:
    """Shared deterministic Sim-Lite world owning victims and faults."""

    def __init__(
        self,
        *,
        clock: Clock,
        scenario: ScenarioSpec,
        world_config: Any | None = None,
    ) -> None:
        self.clock = clock
        self.scenario = scenario
        self.world_config = (
            load_world_config() if world_config is None else world_config
        )
        self.victims: dict[str, DriftingVictim] = {}
        for spec in scenario.victims:
            victim = DriftingVictim(
                victim_id=spec.victim_id,
                pos_enu=spec.pos_enu,
                state=spec.state,
                current_ms=spec.current_ms,
                walk_sigma_m=spec.walk_sigma_m,
                stamina_s=spec.stamina_s,
                flotation_radius_m=spec.flotation_radius_m,
                flotation_max_prob=spec.flotation_max_prob,
                seed=spec.seed,
            )
            self.victims[victim.victim_id] = victim

        grouped: dict[str, list[Fault]] = {}
        for fault_spec in scenario.faults:
            grouped.setdefault(fault_spec.drone_id, []).append(
                Fault(
                    kind=fault_spec.kind,
                    start_s=fault_spec.start_s,
                    duration_s=fault_spec.duration_s,
                    magnitude=fault_spec.magnitude,
                    direction_deg=fault_spec.direction_deg,
                )
            )
        self._faults = {
            drone_id: FaultInjector(faults)
            for drone_id, faults in grouped.items()
        }
        self._task: asyncio.Task[None] | None = None

    def fault_injector(self, drone_id: str) -> FaultInjector:
        """Return a scenario injector, or a quiet injector for an unknown drone."""
        return self._faults.get(drone_id, FaultInjector())

    def snapshot(self) -> dict[str, Any]:
        """Return a deterministic public snapshot for demos and tests."""
        return {
            "name": self.scenario.name,
            "seed": self.scenario.seed,
            "zone": self.scenario.zone,
            "wind": self.scenario.wind,
            "victims": tuple(
                {
                    "victim_id": victim.victim_id,
                    "pos_enu": victim.pos_enu,
                    "state": victim.state.value,
                    "stamina_s": victim._struggling_s,
                }
                for victim in self.victims.values()
            ),
        }

    def step_once(self, dt_s: float) -> None:
        """Advance every victim and wind state once."""
        if dt_s < 0.0:
            raise ValueError("dt_s cannot be negative")
        for victim in self.victims.values():
            victim.step(dt_s)

    async def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(
            self._advance_loop(), name=f"aegis-sim-world-{self.scenario.name}"
        )

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _advance_loop(self) -> None:
        dt_s = 0.05
        while True:
            await self.clock.sleep(dt_s)
            self.step_once(dt_s)
