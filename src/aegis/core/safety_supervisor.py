"""Independent safety supervisor and command gate (spec §5.6 / §7.6).

The supervisor is a separate ``asyncio`` task with its own 5 Hz loop.  It
does not depend on the orchestrator's liveness: if the orchestrator stops
sending heartbeats, rule S-12 still fires (and each adapter is expected to
run its own local failsafe as well).

Two entry points:

- :meth:`SafetySupervisor.evaluate` runs the periodic rules and returns
  :class:`SafetyAction` objects (HOLD / RTL / LAND / KILL).  The loop
  publishes them as ``SAFETY_ACTION`` events.
- :attr:`SafetySupervisor.gate` is a :class:`CommandGate` whose
  ``check(cmd, drone_state)`` returns :class:`Allow` or :class:`Veto`.  Every
  flight command is expected to pass through it before reaching the HAL.

Implemented rules (each is its own class, §7.6):

======  ==========================================================
S-01     geofence boundary and altitude band
S-02     battery: RTL before reserve, LAND when critical
S-03     link loss: HOLD then RTL (LAND for indoor platforms)
S-04     command freshness (TTL)
S-05     inter-drone separation
S-06     HMAC-SHA256 approval token for irreversible actions
S-07     speed limits from declared capabilities
S-08     target confirmation freshness (≤ 5 s) before a drop
S-09     weather limits (wind / visibility)
S-10     capability match (declared ``supports`` only)
S-11     kill bypass (highest priority, no approval)
S-12     orchestrator watchdog
======  ==========================================================

Every rule is deterministic: no wall clock, no randomness, no I/O.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import math
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field

from aegis.contracts import (
    Capabilities,
    DroneRole,
    EventType,
    Frozen,
    PositionSource,
    Vec3,
    make_envelope,
)

from .clock import Clock
from .event_bus import EventBus
from .ids import Uuid7Factory
from .world_config import GeofenceConfig
from .yaml_io import read_yaml_mapping

__all__ = [
    "Allow",
    "ApprovalTokenService",
    "BatteryRule",
    "CapabilityRule",
    "CommandGate",
    "CommandTTLRule",
    "Decision",
    "DroneSnapshot",
    "FlightCommand",
    "GeofenceRule",
    "KillRule",
    "LinkLossRule",
    "SafetyAction",
    "SafetyLimits",
    "SafetyResponse",
    "SafetySupervisor",
    "SeparationRule",
    "SpeedRule",
    "TargetFreshnessRule",
    "Veto",
    "WatchdogRule",
    "WeatherRule",
    "WeatherView",
    "WorldView",
]

IRREVERSIBLE_ACTIONS = frozenset({"release_payload", "start_tow"})
"""Actions that require a signed approval token (S-06)."""

_EMERGENCY_ACTIONS = frozenset({"kill", "rtl", "land", "hold"})
"""Actions that are always allowed: they reduce risk."""

_NON_FLIGHT_ACTIONS = frozenset({"connect", "arm", "disconnect", "hold"})
"""Commands outside the flight-capability vocabulary."""

_REQUIRED_CAPABILITY: dict[str, str] = {
    "takeoff": "takeoff",
    "goto_local": "goto_local",
    "rtl": "rtl",
    "land": "land",
    "kill": "kill",
    "orbit": "orbit",
    "set_velocity_body": "velocity_body",
    "set_attitude_target": "attitude_target",
    "release_payload": "release_payload",
    "start_tow": "start_tow",
    "stop_tow": "stop_tow",
}

_ROLE_PRIORITY: dict[DroneRole, int] = {
    DroneRole.ROLE_RESCUE: 3,
    DroneRole.ROLE_SCOUT: 2,
    DroneRole.ROLE_SCOUT_INDOOR: 1,
}


class SafetyResponse(StrEnum):
    """What the supervisor orders a drone to do."""

    HOLD = "HOLD"
    RTL = "RTL"
    LAND = "LAND"
    KILL = "KILL"


class SafetyAction(Frozen):
    """One intervention published as ``SAFETY_ACTION``."""

    rule: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    action: SafetyResponse
    reason: str = Field(min_length=1)
    ts_mono: float = Field(ge=0.0)


class FlightCommand(Frozen):
    """A command proposed for the gate.

    It carries everything the rules need, so the gate never has to reach
    into the orchestrator: identity, age, target, speed, approval token and
    the freshness of the target confirmation for payload drops.
    """

    command_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    issued_ts_mono: float = Field(ge=0.0)
    ttl_s: float = Field(default=5.0, gt=0.0)
    mission_id: str | None = None
    target_enu: tuple[float, float, float] | None = None
    altitude_m: float | None = None
    speed_ms: float | None = None
    approval_token: str | None = None
    target_confirmed_ts_mono: float | None = None
    target_sigma_m: float | None = None


class DroneSnapshot(Frozen):
    """Everything the supervisor knows about one drone at one instant."""

    drone_id: str = Field(min_length=1)
    role: DroneRole = DroneRole.ROLE_SCOUT
    capabilities: Capabilities
    pos_enu: Vec3 | None = None
    home_enu: tuple[float, float, float] = (0.0, 0.0, 0.0)
    battery_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    last_heartbeat_mono: float = Field(default=0.0, ge=0.0)
    state: str = "IDLE"

    @property
    def is_indoor(self) -> bool:
        """Whether the platform has no position source (ESP32 testbed)."""
        return self.capabilities.position_source is PositionSource.NONE


class WeatherView(Frozen):
    """Current weather sample (only used when a source is available)."""

    wind_ms: float = Field(ge=0.0)
    visibility_m: float = Field(ge=0.0)


class WorldView(Frozen):
    """Immutable snapshot the rules evaluate against."""

    now_mono: float = Field(ge=0.0)
    geofence: GeofenceConfig
    drones: dict[str, DroneSnapshot] = Field(default_factory=dict)
    weather: WeatherView | None = None
    orchestrator_heartbeat_mono: float | None = None
    mission_id: str | None = None


@dataclass(frozen=True, slots=True)
class Allow:
    """The command may proceed."""

    rule: str = "S-00"

    @property
    def allowed(self) -> bool:
        """``True`` for allow decisions."""
        return True


@dataclass(frozen=True, slots=True)
class Veto:
    """The command must be blocked."""

    rule: str
    reason: str
    command_id: str | None = None
    drone_id: str | None = None

    @property
    def allowed(self) -> bool:
        """``False`` for veto decisions."""
        return False


Decision = Allow | Veto
"""Result of :meth:`CommandGate.check`."""


# ---------------------------------------------------------------------------
# S-06: HMAC-SHA256 approval tokens
# ---------------------------------------------------------------------------
class ApprovalTokenService:
    """Issue and verify short-lived approval tokens (§5.6 S-06).

    Token = ``base64url(payload) "." base64url(hmac_sha256(payload))`` with a
    compact JSON payload binding the token to one command, drone and action.
    The secret must come from configuration/environment in production; the
    default exists only so Sim-Lite runs without extra setup.
    """

    def __init__(self, secret: str | bytes, *, ttl_s: float = 60.0) -> None:
        if not secret:
            raise ValueError("approval secret must not be empty")
        if ttl_s <= 0:
            raise ValueError("approval ttl_s must be positive")
        self._secret = secret.encode("utf-8") if isinstance(secret, str) else secret
        self._ttl_s = ttl_s

    @property
    def ttl_s(self) -> float:
        """Default token lifetime in seconds."""
        return self._ttl_s

    def issue(
        self,
        *,
        command_id: str,
        drone_id: str,
        action: str,
        now_mono: float,
        mission_id: str | None = None,
        ttl_s: float | None = None,
    ) -> str:
        """Mint a token for one command (used by ``ApprovalGate`` later)."""
        lifetime = self._ttl_s if ttl_s is None else ttl_s
        if lifetime <= 0:
            raise ValueError("ttl_s must be positive")
        payload = {
            "action": action,
            "command_id": command_id,
            "drone_id": drone_id,
            "expires_mono": now_mono + lifetime,
            "mission_id": mission_id,
        }
        return self._encode(payload)

    def verify(
        self,
        token: str,
        command: FlightCommand,
        now_mono: float,
    ) -> str | None:
        """Return ``None`` when valid, otherwise the rejection reason."""
        try:
            payload_part, signature_part = token.split(".", 1)
            raw = _unb64(payload_part)
            signature = _unb64(signature_part)
        except (ValueError, binascii.Error):
            return "approval token is malformed"

        expected = hmac.new(self._secret, raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return "approval token signature is invalid"

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return "approval token payload is not JSON"
        if not isinstance(payload, dict):
            return "approval token payload is not an object"

        expires = payload.get("expires_mono")
        if not isinstance(expires, int | float):
            return "approval token has no expiry"
        if now_mono > float(expires):
            return "approval token has expired"

        if payload.get("command_id") != command.command_id:
            return "approval token is bound to another command"
        if payload.get("drone_id") != command.drone_id:
            return "approval token is bound to another drone"
        if payload.get("action") != command.action:
            return "approval token is bound to another action"
        if payload.get("mission_id") != command.mission_id:
            return "approval token is bound to another mission"
        return None

    def _encode(self, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(self._secret, raw, hashlib.sha256).digest()
        return f"{_b64(raw)}.{_b64(signature)}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------
class SafetyLimits(Frozen):
    """Tunable safety thresholds (defaults match §2.1 / §5.6)."""

    tick_hz: float = Field(default=5.0, gt=0.0)
    link_hold_s: float = Field(default=2.0, gt=0.0)
    link_rtl_s: float = Field(default=10.0, gt=0.0)
    batt_reserve_pct: float = Field(default=20.0, ge=0.0, lt=100.0)
    batt_rtl_pct: float = Field(default=25.0, ge=0.0, lt=100.0)
    batt_crit_pct: float = Field(default=12.0, ge=0.0, lt=100.0)
    batt_safety_factor: float = Field(default=1.2, ge=1.0)
    command_ttl_s: float = Field(default=5.0, gt=0.0)
    approval_ttl_s: float = Field(default=60.0, gt=0.0)
    geofence_hold_s: float = Field(default=2.0, ge=0.0)
    min_separation_h_m: float = Field(default=10.0, gt=0.0)
    min_separation_v_m: float = Field(default=5.0, gt=0.0)
    max_wind_ms: float = Field(default=10.0, gt=0.0)
    min_visibility_m: float = Field(default=500.0, gt=0.0)
    target_confirm_max_age_s: float = Field(default=5.0, gt=0.0)
    target_sigma_max_m: float = Field(default=3.0, gt=0.0)
    watchdog_timeout_s: float = Field(default=3.0, gt=0.0)
    failsafe_timeout_s: float = Field(default=5.0, gt=0.0)

    @classmethod
    def from_settings(cls, path: str | Path = "config/system_settings.yaml") -> SafetyLimits:
        """Read the ``safety`` block of ``system_settings.yaml``.

        Only known keys are consumed; ``geofence`` is a path handled by
        :func:`~aegis.core.world_config.load_geofence`, not a limit.
        """
        data = read_yaml_mapping(path)
        block = data.get("safety", {})
        if not isinstance(block, dict):
            raise ValueError(f"{path}: 'safety' must be a mapping")
        known = set(cls.model_fields)
        return cls.model_validate(
            {key: value for key, value in block.items() if key in known}
        )


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
def _action(
    rule: str,
    drone_id: str,
    response: SafetyResponse,
    reason: str,
    now_mono: float,
) -> SafetyAction:
    return SafetyAction(
        rule=rule,
        drone_id=drone_id,
        action=response,
        reason=reason,
        ts_mono=now_mono,
    )


class Rule:
    """Base class for one safety rule.

    ``check_command`` vetoes a single command; ``evaluate`` inspects the
    whole world and may order an intervention.  Both are optional, so each
    rule implements only what applies to it.
    """

    id: str = "S-00"

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        """Return a veto, or ``None`` when the command may proceed."""
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        """Return interventions ordered by this rule for this instant."""
        return []


class GeofenceRule(Rule):
    """S-01: stay inside the boundary and the altitude band."""

    id = "S-01"

    def __init__(self, *, hold_s: float = 2.0) -> None:
        self._hold_s = hold_s
        self._breach_since: dict[str, float] = {}
        self._last: dict[str, SafetyResponse] = {}

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action in _EMERGENCY_ACTIONS:
            return None

        geofence = world.geofence
        if command.target_enu is not None:
            east, north, up = command.target_enu
            if not geofence.contains_horizontal(east, north):
                return Veto(
                    self.id,
                    f"target ({east:.1f}, {north:.1f}) is outside the geofence",
                )
            if up > geofence.max_alt_m:
                return Veto(
                    self.id,
                    f"target altitude {up:.1f} m exceeds max_alt_m "
                    f"{geofence.max_alt_m:.1f} m",
                )
            if up < geofence.min_alt_m:
                return Veto(
                    self.id,
                    f"target altitude {up:.1f} m is below min_alt_m "
                    f"{geofence.min_alt_m:.1f} m",
                )
        if command.altitude_m is not None:
            if command.altitude_m > geofence.max_alt_m:
                return Veto(
                    self.id,
                    f"takeoff altitude {command.altitude_m:.1f} m exceeds "
                    f"max_alt_m {geofence.max_alt_m:.1f} m",
                )
            if command.altitude_m < geofence.min_alt_m:
                return Veto(
                    self.id,
                    f"takeoff altitude {command.altitude_m:.1f} m is below "
                    f"min_alt_m {geofence.min_alt_m:.1f} m",
                )
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        actions: list[SafetyAction] = []
        for drone in world.drones.values():
            if drone.pos_enu is None:
                self._breach_since.pop(drone.drone_id, None)
                self._last.pop(drone.drone_id, None)
                continue

            position = drone.pos_enu
            inside = world.geofence.contains_3d(position.e, position.n, position.u)
            if inside:
                self._breach_since.pop(drone.drone_id, None)
                self._last.pop(drone.drone_id, None)
                continue

            since = self._breach_since.setdefault(drone.drone_id, world.now_mono)
            elapsed = world.now_mono - since
            response = (
                SafetyResponse.RTL if elapsed >= self._hold_s else SafetyResponse.HOLD
            )
            if self._last.get(drone.drone_id) is response:
                continue
            self._last[drone.drone_id] = response
            actions.append(
                _action(
                    self.id,
                    drone.drone_id,
                    response,
                    f"outside geofence at "
                    f"({position.e:.1f}, {position.n:.1f}, {position.u:.1f})",
                    world.now_mono,
                )
            )
        return actions


class BatteryRule(Rule):
    """S-02: RTL before the reserve, LAND when the battery is critical."""

    id = "S-02"

    def __init__(
        self,
        *,
        reserve_pct: float = 20.0,
        rtl_pct: float = 25.0,
        crit_pct: float = 12.0,
        safety_factor: float = 1.2,
    ) -> None:
        self._reserve_pct = reserve_pct
        self._rtl_pct = rtl_pct
        self._crit_pct = crit_pct
        self._safety_factor = safety_factor
        self._last: dict[str, SafetyResponse] = {}

    def thresholds(self, drone: DroneSnapshot) -> tuple[float, float]:
        """Return ``(rtl_pct, crit_pct)`` for this drone.

        The RTL threshold is the larger of the configured floor and the
        energy actually needed to fly home, times a safety factor, plus the
        configured reserve (spec §5.6: return energy times safety factor plus
        reserve).
        """
        rtl_pct = self._rtl_pct
        energy = drone.capabilities.energy
        if energy is not None and drone.pos_enu is not None:
            horizontal = math.dist(
                (drone.pos_enu.e, drone.pos_enu.n),
                (drone.home_enu[0], drone.home_enu[1]),
            )
            vertical = abs(drone.pos_enu.u - drone.home_enu[2])
            distance_m = math.hypot(horizontal, vertical)
            hours = distance_m / energy.v_cruise_ms / 3600.0
            needed_wh = energy.p_cruise_w * hours
            capacity_wh = energy.e_cap_wh * energy.soh
            if capacity_wh > 0.0:
                needed_pct = needed_wh / capacity_wh * 100.0 * self._safety_factor
                rtl_pct = max(rtl_pct, needed_pct + self._reserve_pct)
        return rtl_pct, self._crit_pct

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action in _EMERGENCY_ACTIONS:
            return None
        rtl_pct, crit_pct = self.thresholds(drone)
        if drone.battery_pct <= crit_pct:
            return Veto(
                self.id,
                f"battery {drone.battery_pct:.1f}% is critical "
                f"(<= {crit_pct:.1f}%): land immediately",
            )
        if drone.battery_pct <= rtl_pct and command.action in {"takeoff", "goto_local"}:
            return Veto(
                self.id,
                f"battery {drone.battery_pct:.1f}% is below the RTL reserve "
                f"({rtl_pct:.1f}%): return to launch",
            )
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        actions: list[SafetyAction] = []
        for drone in world.drones.values():
            rtl_pct, crit_pct = self.thresholds(drone)
            if drone.battery_pct <= crit_pct:
                response = SafetyResponse.LAND
                reason = f"battery critical at {drone.battery_pct:.1f}%"
            elif drone.battery_pct <= rtl_pct:
                response = SafetyResponse.RTL
                reason = f"battery low at {drone.battery_pct:.1f}% (RTL reserve)"
            else:
                self._last.pop(drone.drone_id, None)
                continue

            if self._last.get(drone.drone_id) is response:
                continue
            self._last[drone.drone_id] = response
            actions.append(
                _action(self.id, drone.drone_id, response, reason, world.now_mono)
            )
        return actions


class LinkLossRule(Rule):
    """S-03: HOLD after ``link_hold_s``, RTL/LAND after ``link_rtl_s``."""

    id = "S-03"

    def __init__(self, *, hold_s: float = 2.0, rtl_s: float = 10.0) -> None:
        self._hold_s = hold_s
        self._rtl_s = rtl_s
        self._last: dict[str, SafetyResponse] = {}

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action in _EMERGENCY_ACTIONS:
            return None
        age = world.now_mono - drone.last_heartbeat_mono
        if age > self._hold_s:
            return Veto(
                self.id,
                f"link lost for {age:.1f}s: only HOLD/RTL/LAND/KILL are allowed",
            )
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        actions: list[SafetyAction] = []
        for drone in world.drones.values():
            age = world.now_mono - drone.last_heartbeat_mono
            if age > self._rtl_s:
                response = (
                    SafetyResponse.LAND if drone.is_indoor else SafetyResponse.RTL
                )
                reason = f"link lost for {age:.1f}s: emergency recovery"
            elif age > self._hold_s:
                response = SafetyResponse.HOLD
                reason = f"link lost for {age:.1f}s: holding"
            else:
                self._last.pop(drone.drone_id, None)
                continue

            if self._last.get(drone.drone_id) is response:
                continue
            self._last[drone.drone_id] = response
            actions.append(
                _action(self.id, drone.drone_id, response, reason, world.now_mono)
            )
        return actions


class CommandTTLRule(Rule):
    """S-04: reject stale (or future-dated) commands."""

    id = "S-04"

    def __init__(self, *, future_skew_s: float = 1.0) -> None:
        self._future_skew_s = future_skew_s

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.issued_ts_mono > world.now_mono + self._future_skew_s:
            return Veto(
                self.id,
                f"command timestamp {command.issued_ts_mono:.2f} is in the "
                f"future (now {world.now_mono:.2f})",
            )
        age = world.now_mono - command.issued_ts_mono
        if age > command.ttl_s:
            return Veto(
                self.id,
                f"command expired: age {age:.1f}s > ttl {command.ttl_s:.1f}s",
            )
        return None


class SeparationRule(Rule):
    """S-05: keep horizontal and vertical separation between drones."""

    id = "S-05"

    def __init__(
        self,
        *,
        min_horizontal_m: float = 10.0,
        min_vertical_m: float = 5.0,
    ) -> None:
        self._min_horizontal_m = min_horizontal_m
        self._min_vertical_m = min_vertical_m
        self._active: set[tuple[str, str]] = set()

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action not in {"takeoff", "goto_local"}:
            return None
        if command.target_enu is None:
            return None
        target_e, target_n, target_u = command.target_enu
        for other in world.drones.values():
            if other.drone_id == drone.drone_id or other.pos_enu is None:
                continue
            horizontal = math.dist(
                (target_e, target_n), (other.pos_enu.e, other.pos_enu.n)
            )
            vertical = abs(target_u - other.pos_enu.u)
            if horizontal < self._min_horizontal_m and vertical < self._min_vertical_m:
                return Veto(
                    self.id,
                    f"target is {horizontal:.1f} m from {other.drone_id} "
                    f"horizontally and {vertical:.1f} m vertically "
                    f"(min {self._min_horizontal_m:.0f}/{self._min_vertical_m:.0f} m)",
                )
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        actions: list[SafetyAction] = []
        drones = sorted(world.drones.values(), key=lambda item: item.drone_id)
        seen: set[tuple[str, str]] = set()

        for index, first in enumerate(drones):
            if first.pos_enu is None:
                continue
            for second in drones[index + 1 :]:
                if second.pos_enu is None:
                    continue
                horizontal = math.dist(
                    (first.pos_enu.e, first.pos_enu.n),
                    (second.pos_enu.e, second.pos_enu.n),
                )
                vertical = abs(first.pos_enu.u - second.pos_enu.u)
                if (
                    horizontal >= self._min_horizontal_m
                    or vertical >= self._min_vertical_m
                ):
                    continue

                victim, keeper = self._pick_victim(first, second)
                key = (victim.drone_id, keeper.drone_id)
                seen.add(key)
                if key in self._active:
                    continue
                self._active.add(key)
                actions.append(
                    _action(
                        self.id,
                        victim.drone_id,
                        SafetyResponse.HOLD,
                        f"separation conflict with {keeper.drone_id} "
                        f"({horizontal:.1f} m horizontal, {vertical:.1f} m vertical)",
                        world.now_mono,
                    )
                )

        self._active &= seen
        return actions

    @staticmethod
    def _pick_victim(
        first: DroneSnapshot,
        second: DroneSnapshot,
    ) -> tuple[DroneSnapshot, DroneSnapshot]:
        """Hold the lower-priority drone; ties break on the larger id."""
        first_priority = _ROLE_PRIORITY.get(first.role, 0)
        second_priority = _ROLE_PRIORITY.get(second.role, 0)
        if first_priority != second_priority:
            return (
                (first, second) if first_priority < second_priority else (second, first)
            )
        return (first, second) if first.drone_id > second.drone_id else (second, first)


class ApprovalRule(Rule):
    """S-06: irreversible actions need a valid HMAC approval token."""

    id = "S-06"

    def __init__(self, tokens: ApprovalTokenService) -> None:
        self._tokens = tokens

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action not in IRREVERSIBLE_ACTIONS:
            return None
        if not command.approval_token:
            return Veto(
                self.id,
                f"{command.action} is irreversible and needs an approval token",
            )
        problem = self._tokens.verify(command.approval_token, command, world.now_mono)
        if problem is not None:
            return Veto(self.id, problem)
        return None


class SpeedRule(Rule):
    """S-07: never exceed the platform's declared maximum speed."""

    id = "S-07"

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.speed_ms is None:
            return None
        if command.speed_ms <= 0.0:
            return Veto(self.id, f"speed must be positive (got {command.speed_ms})")
        maximum = drone.capabilities.max_speed_ms
        if command.speed_ms > maximum:
            return Veto(
                self.id,
                f"speed {command.speed_ms:.1f} m/s exceeds max_speed_ms "
                f"{maximum:.1f} m/s",
            )
        return None


class TargetFreshnessRule(Rule):
    """S-08: a payload drop needs a fresh, precise target confirmation."""

    id = "S-08"

    def __init__(self, *, max_age_s: float = 5.0, max_sigma_m: float = 3.0) -> None:
        self._max_age_s = max_age_s
        self._max_sigma_m = max_sigma_m

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action not in IRREVERSIBLE_ACTIONS:
            return None
        if command.target_confirmed_ts_mono is None:
            return Veto(self.id, "no target confirmation for this drop")
        age = world.now_mono - command.target_confirmed_ts_mono
        if age < 0.0:
            return Veto(self.id, "target confirmation timestamp is in the future")
        if age > self._max_age_s:
            return Veto(
                self.id,
                f"target confirmation is {age:.1f}s old "
                f"(max {self._max_age_s:.1f}s)",
            )
        if command.target_sigma_m is None:
            return Veto(self.id, "target uncertainty is unknown")
        if command.target_sigma_m > self._max_sigma_m:
            return Veto(
                self.id,
                f"target uncertainty {command.target_sigma_m:.1f} m exceeds "
                f"{self._max_sigma_m:.1f} m",
            )
        return None


class WeatherRule(Rule):
    """S-09: no takeoff/transit/tow outside the weather envelope."""

    id = "S-09"

    def __init__(
        self,
        *,
        max_wind_ms: float = 10.0,
        min_visibility_m: float = 500.0,
    ) -> None:
        self._max_wind_ms = max_wind_ms
        self._min_visibility_m = min_visibility_m
        self._last: dict[str, SafetyResponse] = {}

    def _problem(self, weather: WeatherView) -> str | None:
        if weather.wind_ms > self._max_wind_ms:
            return (
                f"wind {weather.wind_ms:.1f} m/s exceeds "
                f"{self._max_wind_ms:.1f} m/s"
            )
        if weather.visibility_m < self._min_visibility_m:
            return (
                f"visibility {weather.visibility_m:.0f} m is below "
                f"{self._min_visibility_m:.0f} m"
            )
        return None

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if world.weather is None or command.action in _EMERGENCY_ACTIONS:
            return None
        if command.action not in {"takeoff", "goto_local", "start_tow"}:
            return None
        problem = self._problem(world.weather)
        if problem is not None:
            return Veto(self.id, f"weather unsafe: {problem}")
        return None

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        if world.weather is None:
            return []
        problem = self._problem(world.weather)
        actions: list[SafetyAction] = []
        for drone in world.drones.values():
            if drone.state != "TOWING":
                continue
            if problem is None:
                self._last.pop(drone.drone_id, None)
                continue
            if self._last.get(drone.drone_id) is SafetyResponse.HOLD:
                continue
            self._last[drone.drone_id] = SafetyResponse.HOLD
            actions.append(
                _action(
                    self.id,
                    drone.drone_id,
                    SafetyResponse.HOLD,
                    f"towing in unsafe weather: {problem}",
                    world.now_mono,
                )
            )
        return actions


class CapabilityRule(Rule):
    """S-10: reject anything the platform did not declare."""

    id = "S-10"

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action == "kill":
            return None
        if command.action in _NON_FLIGHT_ACTIONS:
            return None

        required = _REQUIRED_CAPABILITY.get(command.action)
        if required is None:
            return Veto(self.id, f"unknown command {command.action!r}")

        capabilities = drone.capabilities
        if command.action == "release_payload" and not capabilities.has_payload_drop:
            return Veto(self.id, "payload drop is not installed on this drone")
        if command.action == "start_tow" and not capabilities.has_tow_hook:
            return Veto(self.id, "no tow hook is installed on this drone")
        if required not in capabilities.supports:
            return Veto(
                self.id,
                f"{command.action} requires capability {required!r}, "
                f"not declared by {drone.drone_id}",
            )
        return None


class KillRule(Rule):
    """S-11: kill is always allowed and bypasses every other rule.

    The hardware side of S-11 (an independent physical switch) is a platform
    requirement, not something software can assert here.
    """

    id = "S-11"

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        return None


class WatchdogRule(Rule):
    """S-12: if the orchestrator stops beating, recover the fleet.

    The watchdog arms on the first heartbeat.  Before that there is no
    evidence about the orchestrator, so vetoing every command would make the
    system unusable during startup.
    """

    id = "S-12"

    def __init__(self, *, timeout_s: float = 3.0) -> None:
        self._timeout_s = timeout_s
        self._last: dict[str, SafetyResponse] = {}

    def tripped(self, world: WorldView) -> bool:
        """Whether the orchestrator heartbeat is stale."""
        heartbeat = world.orchestrator_heartbeat_mono
        if heartbeat is None:
            return False
        return world.now_mono - heartbeat > self._timeout_s

    def check_command(
        self,
        command: FlightCommand,
        drone: DroneSnapshot,
        world: WorldView,
    ) -> Veto | None:
        if command.action in _EMERGENCY_ACTIONS:
            return None
        if not self.tripped(world):
            return None
        return Veto(
            self.id,
            "orchestrator watchdog tripped: only HOLD/RTL/LAND/KILL are allowed",
        )

    def evaluate(self, world: WorldView) -> list[SafetyAction]:
        if not self.tripped(world):
            self._last.clear()
            return []
        actions: list[SafetyAction] = []
        for drone in world.drones.values():
            response = SafetyResponse.LAND if drone.is_indoor else SafetyResponse.RTL
            if self._last.get(drone.drone_id) is response:
                continue
            self._last[drone.drone_id] = response
            actions.append(
                _action(
                    self.id,
                    drone.drone_id,
                    response,
                    "orchestrator heartbeat lost: local failsafe",
                    world.now_mono,
                )
            )
        return actions


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
class CommandGate:
    """Synchronous veto point in front of every HAL command."""

    def __init__(
        self,
        rules: Sequence[Rule],
        world: Callable[[], WorldView],
        *,
        on_veto: Callable[[Veto], None] | None = None,
    ) -> None:
        self._rules = tuple(rules)
        self._world = world
        self._on_veto = on_veto

    @property
    def rules(self) -> tuple[Rule, ...]:
        """Rules evaluated for every command, in order."""
        return self._rules

    def check(self, cmd: FlightCommand, drone_state: DroneSnapshot) -> Decision:
        """Return :class:`Allow` or :class:`Veto` for one command."""
        if cmd.action == "kill":
            return Allow(rule=KillRule.id)

        world = self._world()
        for rule in self._rules:
            veto = rule.check_command(cmd, drone_state, world)
            if veto is None:
                continue
            veto = replace(veto, command_id=cmd.command_id, drone_id=cmd.drone_id)
            if self._on_veto is not None:
                self._on_veto(veto)
            return veto
        return Allow()


# ---------------------------------------------------------------------------
# Supervisor
# ---------------------------------------------------------------------------
class SafetySupervisor:
    """Independent 5 Hz safety process (§5.6, §7.6)."""

    def __init__(
        self,
        *,
        clock: Clock,
        bus: EventBus,
        geofence: GeofenceConfig,
        limits: SafetyLimits | None = None,
        approval_secret: str | bytes = "aegis-dev-secret-change-me",
        mission_id: str | None = None,
        source: str = "SAFETY_SUPERVISOR",
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._geofence = geofence
        self._limits = SafetyLimits() if limits is None else limits
        self._mission_id = mission_id
        self._source = source
        self._ids = Uuid7Factory(clock, tag=source)
        self._seq = 0

        self._drones: dict[str, DroneSnapshot] = {}
        self._weather: WeatherView | None = None
        self._orchestrator_heartbeat_mono: float | None = None
        self._vetoes: deque[Veto] = deque(maxlen=1000)
        self._task: asyncio.Task[None] | None = None

        self._tokens = ApprovalTokenService(
            approval_secret, ttl_s=self._limits.approval_ttl_s
        )
        self._rules: tuple[Rule, ...] = (
            CommandTTLRule(),
            ApprovalRule(self._tokens),
            CapabilityRule(),
            GeofenceRule(hold_s=self._limits.geofence_hold_s),
            BatteryRule(
                reserve_pct=self._limits.batt_reserve_pct,
                rtl_pct=self._limits.batt_rtl_pct,
                crit_pct=self._limits.batt_crit_pct,
                safety_factor=self._limits.batt_safety_factor,
            ),
            LinkLossRule(
                hold_s=self._limits.link_hold_s,
                rtl_s=self._limits.link_rtl_s,
            ),
            SeparationRule(
                min_horizontal_m=self._limits.min_separation_h_m,
                min_vertical_m=self._limits.min_separation_v_m,
            ),
            SpeedRule(),
            TargetFreshnessRule(
                max_age_s=self._limits.target_confirm_max_age_s,
                max_sigma_m=self._limits.target_sigma_max_m,
            ),
            WeatherRule(
                max_wind_ms=self._limits.max_wind_ms,
                min_visibility_m=self._limits.min_visibility_m,
            ),
            WatchdogRule(timeout_s=self._limits.watchdog_timeout_s),
        )
        self._gate = CommandGate(self._rules, self.world_view, on_veto=self.record_veto)

    # -- introspection ---------------------------------------------------
    @property
    def gate(self) -> CommandGate:
        """The command gate every flight command must pass."""
        return self._gate

    @property
    def tokens(self) -> ApprovalTokenService:
        """Approval token service (used by the approval gate later)."""
        return self._tokens

    @property
    def limits(self) -> SafetyLimits:
        """Active thresholds."""
        return self._limits

    @property
    def rules(self) -> tuple[Rule, ...]:
        """All registered rules."""
        return self._rules

    # -- state -----------------------------------------------------------
    def register_drone(self, snapshot: DroneSnapshot) -> None:
        """Add or replace the supervisor's view of one drone."""
        self._drones[snapshot.drone_id] = snapshot

    def update_drone(self, snapshot: DroneSnapshot) -> None:
        """Alias for :meth:`register_drone`."""
        self.register_drone(snapshot)

    def remove_drone(self, drone_id: str) -> None:
        """Forget a drone that left the fleet."""
        self._drones.pop(drone_id, None)

    def update_weather(self, weather: WeatherView | None) -> None:
        """Publish the latest weather sample (``None`` disables S-09)."""
        self._weather = weather

    def heartbeat(self, at_mono: float | None = None) -> None:
        """Record an orchestrator heartbeat (arms S-12)."""
        self._orchestrator_heartbeat_mono = (
            self._clock.now_mono() if at_mono is None else at_mono
        )

    def world_view(self) -> WorldView:
        """Snapshot the current world for rule evaluation."""
        return WorldView(
            now_mono=self._clock.now_mono(),
            geofence=self._geofence,
            drones=dict(self._drones),
            weather=self._weather,
            orchestrator_heartbeat_mono=self._orchestrator_heartbeat_mono,
            mission_id=self._mission_id,
        )

    # -- veto bookkeeping ------------------------------------------------
    def record_veto(self, veto: Veto) -> None:
        """Remember a veto so the loop can publish it as ``SAFETY_VETO``."""
        self._vetoes.append(veto)

    def drain_vetoes(self) -> list[Veto]:
        """Return and clear the pending vetoes."""
        pending = list(self._vetoes)
        self._vetoes.clear()
        return pending

    # -- evaluation ------------------------------------------------------
    def evaluate(self) -> list[SafetyAction]:
        """Run every periodic rule once and return the interventions."""
        world = self.world_view()
        actions: list[SafetyAction] = []
        for rule in self._rules:
            actions.extend(rule.evaluate(world))
        return actions

    async def tick(self) -> list[SafetyAction]:
        """Evaluate once and publish the resulting actions and vetoes."""
        actions = self.evaluate()
        for action in actions:
            await self._publish(
                EventType.SAFETY_ACTION,
                action.model_dump(mode="json"),
            )
        for veto in self.drain_vetoes():
            await self._publish(
                EventType.SAFETY_VETO,
                {
                    "rule": veto.rule,
                    "reason": veto.reason,
                    "command_id": veto.command_id,
                    "drone_id": veto.drone_id,
                },
            )
        return actions

    # -- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        """Start the independent 5 Hz task (idempotent)."""
        if self._task is None:
            self._task = asyncio.create_task(
                self._loop(), name="aegis-safety-supervisor"
            )

    async def stop(self) -> None:
        """Stop the task and flush nothing (idempotent)."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _loop(self) -> None:
        period = 1.0 / self._limits.tick_hz
        while True:
            await self._clock.sleep(period)
            await self.tick()

    async def _publish(self, event_type: EventType, payload: dict[str, Any]) -> None:
        self._seq += 1
        envelope = make_envelope(
            event_id=self._ids.new(),
            seq=self._seq,
            ts_utc=self._clock.now_utc().isoformat(),
            ts_mono=self._clock.now_mono(),
            mission_id=self._mission_id,
            source=self._source,
            event_type=event_type,
            payload=payload,
        )
        await self._bus.publish(envelope)
