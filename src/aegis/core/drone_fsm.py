"""Drone state machine, guards, and command-acceptance matrix (spec §5.1-§5.3, §7.5).

``DroneFSM`` is a deterministic, data-driven state machine for a single drone:

- :data:`TRANSITIONS` is the single source of truth for every legal
  ``(DroneState, DroneEvent) -> DroneTransition`` edge;
- every guard is a pure function ``(DroneContext) -> tuple[bool, str]``;
- :func:`can_accept` implements the §5.3 command-acceptance matrix;
- :meth:`DroneFSM.from_events` rebuilds state and history from stored
  ``DRONE_STATE_CHANGED`` envelopes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from aegis.contracts import Envelope, EventType

__all__ = [
    "COMMAND_MATRIX_COMMANDS",
    "FLIGHT_STATES",
    "GROUND_STATES",
    "TRANSITIONS",
    "DroneContext",
    "DroneEvent",
    "DroneFSM",
    "DroneState",
    "DroneTransition",
    "DroneTransitionRecord",
    "InvalidDroneTransitionError",
    "can_accept",
]


class DroneState(StrEnum):
    """Canonical drone states from spec §5.1."""

    # General
    DISCONNECTED = "DISCONNECTED"
    IDLE = "IDLE"
    PREFLIGHT = "PREFLIGHT"
    ARMED = "ARMED"
    TAKEOFF = "TAKEOFF"
    HOVERING = "HOVERING"
    TRANSIT = "TRANSIT"
    SCANNING = "SCANNING"
    ORBITING = "ORBITING"
    TRACKING = "TRACKING"
    RTL = "RTL"
    LANDING = "LANDING"
    LANDED = "LANDED"

    # Rescue
    ON_SCENE = "ON_SCENE"
    DROPPING = "DROPPING"
    TOWING = "TOWING"
    RELEASING = "RELEASING"

    # Faults / failsafe
    HOLD = "HOLD"
    LINK_LOST = "LINK_LOST"
    FAULT = "FAULT"
    ABORTING = "ABORTING"


class DroneEvent(StrEnum):
    """Events that drive :class:`DroneFSM` along §5.2."""

    CONNECT = "CONNECT"
    DISCONNECT = "DISCONNECT"
    PREFLIGHT_START = "PREFLIGHT_START"
    PREFLIGHT_FAIL = "PREFLIGHT_FAIL"
    ARM = "ARM"
    TAKEOFF = "TAKEOFF"
    TAKEOFF_COMPLETE = "TAKEOFF_COMPLETE"
    GOTO = "GOTO"
    ARRIVE_SECTOR = "ARRIVE_SECTOR"
    TARGET_CONFIRMED = "TARGET_CONFIRMED"
    RESUME_SCAN = "RESUME_SCAN"
    ORBIT = "ORBIT"
    ORBIT_DONE = "ORBIT_DONE"
    ARRIVE_SCENE = "ARRIVE_SCENE"
    DROP_APPROVED = "DROP_APPROVED"
    DROP_ACK = "DROP_ACK"
    TOW_APPROVED = "TOW_APPROVED"
    ARRIVE_SHORE = "ARRIVE_SHORE"
    TOW_ABORT = "TOW_ABORT"
    RELEASE_DONE = "RELEASE_DONE"
    RTL = "RTL"
    HOLD = "HOLD"
    RECOVER_HOLD = "RECOVER_HOLD"
    LINK_LOST = "LINK_LOST"
    LAND = "LAND"
    TOUCHDOWN = "TOUCHDOWN"
    DISARM = "DISARM"
    FAULT = "FAULT"
    ABORT = "ABORT"
    ABORT_COMPLETE = "ABORT_COMPLETE"


class InvalidDroneTransitionError(ValueError):
    """Raised when an event is illegal or its guard fails."""


@dataclass(frozen=True, slots=True)
class DroneContext:
    """Pure snapshot of drone state and capabilities evaluated by guards."""

    drone_id: str
    supports: frozenset[str] = frozenset()
    has_capabilities: bool = True
    battery_pct: float = 100.0
    min_battery_pct: float = 20.0
    imu_healthy: bool = True
    link_stable: bool = True
    geofence_loaded: bool = True
    home_set: bool = True
    payload_healthy: bool = True
    requires_payload_check: bool = False
    safety_approved: bool = True
    altitude_reached: bool = True
    at_sector_entry: bool = True
    is_grid_scan: bool = True
    hover_and_track_policy: bool = True
    has_camera: bool = True
    has_visual_servoing: bool = True
    is_rescue_unit: bool = False
    within_target_sigma: bool = True
    altitude_m: float = 0.0
    max_drop_alt_m: float = 10.0
    target_confirmed_age_s: float = 0.0
    has_approval_token: bool = False
    victim_grab_confirmed: bool = False
    has_tow_hook: bool = False
    shore_point_set: bool = False
    tow_energy_feasible: bool = False
    wind_within_limit: bool = True
    within_shore_radius: bool = False
    tow_abort_triggered: bool = False
    heartbeat_age_s: float = 0.0
    link_rtl_s: float = 10.0


GuardFn = Callable[[DroneContext], tuple[bool, str]]


@dataclass(frozen=True, slots=True)
class DroneTransition:
    """One transition rule in :data:`TRANSITIONS`."""

    to_state: DroneState
    guard: GuardFn | None = None
    guard_label: str = "always"
    description: str = ""


@dataclass(frozen=True, slots=True)
class DroneTransitionRecord:
    """One recorded transition (immutable, comparable across replays)."""

    event: DroneEvent | None
    from_state: DroneState
    to_state: DroneState
    ts_mono: float | None = None


GROUND_STATES: frozenset[DroneState] = frozenset(
    {
        DroneState.DISCONNECTED,
        DroneState.IDLE,
        DroneState.PREFLIGHT,
        DroneState.ARMED,
        DroneState.LANDED,
    }
)

FLIGHT_STATES: frozenset[DroneState] = frozenset(
    {
        DroneState.TAKEOFF,
        DroneState.HOVERING,
        DroneState.TRANSIT,
        DroneState.SCANNING,
        DroneState.ORBITING,
        DroneState.TRACKING,
        DroneState.ON_SCENE,
        DroneState.DROPPING,
        DroneState.TOWING,
        DroneState.RELEASING,
    }
)

_GOTO_STATES: frozenset[DroneState] = frozenset(
    {
        DroneState.HOVERING,
        DroneState.TRANSIT,
        DroneState.SCANNING,
        DroneState.TRACKING,
        DroneState.ORBITING,
        DroneState.ON_SCENE,
    }
)

_RTL_LAND_STATES: frozenset[DroneState] = (
    FLIGHT_STATES
    | frozenset(
        {
            DroneState.HOLD,
            DroneState.LINK_LOST,
            DroneState.ABORTING,
            DroneState.FAULT,
        }
    )
)

COMMAND_MATRIX_COMMANDS: tuple[str, ...] = (
    "arm",
    "takeoff",
    "goto_local",
    "set_velocity",
    "release_payload",
    "start_tow",
    "stop_tow",
    "rtl",
    "land",
    "kill",
)


# ---------------------------------------------------------------------------
# Pure guard functions (§5.2)
# ---------------------------------------------------------------------------
def _guard_capabilities(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.has_capabilities:
        return False, "capabilities not received"
    return True, "ok"


def _guard_preflight(ctx: DroneContext) -> tuple[bool, str]:
    if ctx.battery_pct < ctx.min_battery_pct:
        return False, f"battery {ctx.battery_pct:.1f}% < {ctx.min_battery_pct:.1f}%"
    if not ctx.imu_healthy:
        return False, "IMU unhealthy"
    if not ctx.link_stable:
        return False, "link unstable"
    if not ctx.geofence_loaded:
        return False, "geofence not loaded"
    if not ctx.home_set:
        return False, "home position not set"
    if ctx.requires_payload_check and not ctx.payload_healthy:
        return False, "payload unhealthy"
    return True, "ok"


def _guard_safety_approved(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.safety_approved:
        return False, "safety approval missing"
    return True, "ok"


def _guard_altitude_reached(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.altitude_reached:
        return False, "takeoff altitude not reached"
    return True, "ok"


def _guard_goto(ctx: DroneContext) -> tuple[bool, str]:
    if "goto_local" not in ctx.supports:
        return False, "goto_local capability not supported"
    return True, "ok"


def _guard_sector_entry(ctx: DroneContext) -> tuple[bool, str]:
    if not (ctx.at_sector_entry and ctx.is_grid_scan):
        return False, "not at GRID_SCAN sector entry"
    return True, "ok"


def _guard_track_policy(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.hover_and_track_policy:
        return False, "HOVER_AND_TRACK policy not active"
    return True, "ok"


def _guard_orbit(ctx: DroneContext) -> tuple[bool, str]:
    if not (ctx.has_camera and ctx.has_visual_servoing):
        return False, "camera and visual servoing required for orbit"
    return True, "ok"


def _guard_arrive_scene(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.is_rescue_unit:
        return False, "only rescue units transition to ON_SCENE"
    if not ctx.within_target_sigma:
        return False, "not within target sigma radius"
    return True, "ok"


def _guard_drop(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.has_approval_token:
        return False, "valid approval token required for drop"
    if ctx.altitude_m > ctx.max_drop_alt_m:
        return False, f"altitude {ctx.altitude_m:.1f}m > drop_alt {ctx.max_drop_alt_m:.1f}m"
    if ctx.target_confirmed_age_s > 5.0:
        return False, f"target confirmation stale ({ctx.target_confirmed_age_s:.1f}s > 5s)"
    return True, "ok"


def _guard_tow(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.has_approval_token:
        return False, "valid approval token required for tow"
    if not ctx.victim_grab_confirmed:
        return False, "victim grab not confirmed"
    if not ctx.has_tow_hook:
        return False, "has_tow_hook is False"
    if not ctx.shore_point_set:
        return False, "shore_point not set"
    if not ctx.tow_energy_feasible:
        return False, "tow energy not feasible"
    if not ctx.wind_within_limit:
        return False, "wind exceeds limit"
    return True, "ok"


def _guard_shore_radius(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.within_shore_radius:
        return False, "not within safe shore radius"
    return True, "ok"


def _guard_tow_abort(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.tow_abort_triggered:
        return False, "no tow abort condition active"
    return True, "ok"


def _guard_link_lost(ctx: DroneContext) -> tuple[bool, str]:
    if ctx.heartbeat_age_s <= ctx.link_rtl_s:
        return False, "heartbeat timeout not exceeded"
    return True, "ok"


def _guard_recover_hold(ctx: DroneContext) -> tuple[bool, str]:
    if not ctx.link_stable:
        return False, "link not yet stable"
    return True, "ok"


# ---------------------------------------------------------------------------
# Transition table (§5.2)
# ---------------------------------------------------------------------------
TRANSITIONS: dict[tuple[DroneState, DroneEvent], DroneTransition] = {
    (DroneState.DISCONNECTED, DroneEvent.CONNECT): DroneTransition(
        DroneState.IDLE,
        guard=_guard_capabilities,
        guard_label="capabilities received",
        description="connect succeeded",
    ),
    (DroneState.IDLE, DroneEvent.DISCONNECT): DroneTransition(
        DroneState.DISCONNECTED,
        description="disconnect from idle",
    ),
    (DroneState.LANDED, DroneEvent.DISCONNECT): DroneTransition(
        DroneState.DISCONNECTED,
        description="disconnect after landing",
    ),
    (DroneState.IDLE, DroneEvent.PREFLIGHT_START): DroneTransition(
        DroneState.PREFLIGHT,
        description="mission assigned or preflight check",
    ),
    (DroneState.PREFLIGHT, DroneEvent.PREFLIGHT_FAIL): DroneTransition(
        DroneState.IDLE,
        description="preflight failed, return to idle with reason",
    ),
    (DroneState.PREFLIGHT, DroneEvent.ARM): DroneTransition(
        DroneState.ARMED,
        guard=_guard_preflight,
        guard_label="battery>=min & IMU & link & geofence & home & payload",
        description="preflight passed",
    ),
    (DroneState.ARMED, DroneEvent.DISARM): DroneTransition(
        DroneState.IDLE,
        description="disarm on ground",
    ),
    (DroneState.ARMED, DroneEvent.TAKEOFF): DroneTransition(
        DroneState.TAKEOFF,
        guard=_guard_safety_approved,
        guard_label="safety approved",
        description="takeoff command",
    ),
    (DroneState.TAKEOFF, DroneEvent.TAKEOFF_COMPLETE): DroneTransition(
        DroneState.HOVERING,
        guard=_guard_altitude_reached,
        guard_label="altitude within tolerance",
        description="reached takeoff altitude",
    ),
    (DroneState.HOVERING, DroneEvent.GOTO): DroneTransition(
        DroneState.TRANSIT,
        guard=_guard_goto,
        guard_label="supports goto_local",
        description="goto accepted",
    ),
    (DroneState.TRANSIT, DroneEvent.ARRIVE_SECTOR): DroneTransition(
        DroneState.SCANNING,
        guard=_guard_sector_entry,
        guard_label="at sector entry & GRID_SCAN",
        description="arrived at coverage sector",
    ),
    (DroneState.SCANNING, DroneEvent.TARGET_CONFIRMED): DroneTransition(
        DroneState.TRACKING,
        guard=_guard_track_policy,
        guard_label="HOVER_AND_TRACK policy",
        description="target confirmed while scanning",
    ),
    (DroneState.TRACKING, DroneEvent.RESUME_SCAN): DroneTransition(
        DroneState.SCANNING,
        description="incident handed off or closed, resume sector",
    ),
    (DroneState.HOVERING, DroneEvent.ORBIT): DroneTransition(
        DroneState.ORBITING,
        guard=_guard_orbit,
        guard_label="camera & visual_servoing",
        description="orbit command",
    ),
    (DroneState.ORBITING, DroneEvent.ORBIT_DONE): DroneTransition(
        DroneState.HOVERING,
        description="orbit completed or target lost",
    ),
    (DroneState.TRANSIT, DroneEvent.ARRIVE_SCENE): DroneTransition(
        DroneState.ON_SCENE,
        guard=_guard_arrive_scene,
        guard_label="rescue unit & within target sigma",
        description="rescue arrived at target scene",
    ),
    (DroneState.ON_SCENE, DroneEvent.DROP_APPROVED): DroneTransition(
        DroneState.DROPPING,
        guard=_guard_drop,
        guard_label="approval & alt<=drop_alt & confirm<=5s",
        description="drop approved",
    ),
    (DroneState.DROPPING, DroneEvent.DROP_ACK): DroneTransition(
        DroneState.ON_SCENE,
        description="payload release acknowledged",
    ),
    (DroneState.ON_SCENE, DroneEvent.TOW_APPROVED): DroneTransition(
        DroneState.TOWING,
        guard=_guard_tow,
        guard_label="approval & grab & hook & shore & energy & wind",
        description="tow approved",
    ),
    (DroneState.TOWING, DroneEvent.ARRIVE_SHORE): DroneTransition(
        DroneState.RELEASING,
        guard=_guard_shore_radius,
        guard_label="within safe shore radius",
        description="arrived at shore",
    ),
    (DroneState.TOWING, DroneEvent.TOW_ABORT): DroneTransition(
        DroneState.HOLD,
        guard=_guard_tow_abort,
        guard_label="tow abort condition",
        description="tow aborted -> release & ground team",
    ),
    (DroneState.RELEASING, DroneEvent.RELEASE_DONE): DroneTransition(
        DroneState.RTL,
        description="tow line released",
    ),
    (DroneState.HOLD, DroneEvent.RECOVER_HOLD): DroneTransition(
        DroneState.HOVERING,
        guard=_guard_recover_hold,
        guard_label="link stable",
        description="recovered from hold",
    ),
    (DroneState.HOLD, DroneEvent.LINK_LOST): DroneTransition(
        DroneState.LINK_LOST,
        guard=_guard_link_lost,
        guard_label="heartbeat_age > link_rtl_s",
        description="extended link loss",
    ),
    (DroneState.LINK_LOST, DroneEvent.RTL): DroneTransition(
        DroneState.RTL,
        description="link-lost failsafe RTL",
    ),
    (DroneState.LINK_LOST, DroneEvent.LAND): DroneTransition(
        DroneState.LANDING,
        description="link-lost failsafe land",
    ),
    (DroneState.RTL, DroneEvent.LAND): DroneTransition(
        DroneState.LANDING,
        description="reached home, descend",
    ),
    (DroneState.LANDING, DroneEvent.TOUCHDOWN): DroneTransition(
        DroneState.LANDED,
        description="touchdown",
    ),
    (DroneState.LANDED, DroneEvent.DISARM): DroneTransition(
        DroneState.IDLE,
        description="disarm after landing",
    ),
    (DroneState.ABORTING, DroneEvent.ABORT_COMPLETE): DroneTransition(
        DroneState.RTL,
        description="abort -> RTL",
    ),
    (DroneState.ABORTING, DroneEvent.LAND): DroneTransition(
        DroneState.LANDING,
        description="abort -> land",
    ),
    (DroneState.FAULT, DroneEvent.RTL): DroneTransition(
        DroneState.RTL,
        description="fault recovery RTL",
    ),
    (DroneState.FAULT, DroneEvent.LAND): DroneTransition(
        DroneState.LANDING,
        description="fault emergency land",
    ),
}

for _flight_state in FLIGHT_STATES:
    TRANSITIONS.setdefault(
        (_flight_state, DroneEvent.RTL),
        DroneTransition(DroneState.RTL, description="mission end / low batt / supervisor RTL"),
    )
    TRANSITIONS.setdefault(
        (_flight_state, DroneEvent.HOLD),
        DroneTransition(DroneState.HOLD, description="safety veto or short link loss"),
    )
    TRANSITIONS.setdefault(
        (_flight_state, DroneEvent.LAND),
        DroneTransition(DroneState.LANDING, description="immediate landing"),
    )
    TRANSITIONS.setdefault(
        (_flight_state, DroneEvent.ABORT),
        DroneTransition(DroneState.ABORTING, description="mission aborted"),
    )

for _state in DroneState:
    if _state not in {DroneState.DISCONNECTED, DroneState.FAULT}:
        TRANSITIONS.setdefault(
            (_state, DroneEvent.FAULT),
            DroneTransition(DroneState.FAULT, description="critical hardware/power fault"),
        )


# ---------------------------------------------------------------------------
# Command acceptance matrix (§5.3)
# ---------------------------------------------------------------------------
def can_accept(
    state: DroneState,
    command: str,
    ctx: DroneContext,
) -> tuple[bool, str]:
    """Return ``(allowed, reason)`` for ``(state, command)`` per spec §5.3."""
    cmd = command.strip().lower()
    if cmd == "kill":
        return True, "kill bypasses all state checks"

    if state is DroneState.FAULT:
        if cmd in {"rtl", "land"}:
            return True, f"{cmd} allowed in FAULT"
        return False, f"{cmd} rejected in FAULT (only rtl/land/kill allowed)"

    if cmd == "arm":
        if state is DroneState.PREFLIGHT:
            return _guard_preflight(ctx)
        return False, f"arm rejected in {state.value} (requires PREFLIGHT)"

    if cmd == "takeoff":
        if state is DroneState.ARMED:
            return True, "takeoff allowed in ARMED"
        return False, f"takeoff rejected in {state.value} (requires ARMED)"

    if cmd in {"goto", "goto_local", "set_velocity"}:
        if state not in _GOTO_STATES:
            return False, f"{cmd} rejected in {state.value}"
        cap_name = "goto_local" if cmd == "goto" else cmd
        if ctx.supports and cap_name not in ctx.supports:
            return False, f"{cap_name} not in drone supports"
        return True, f"{cmd} allowed in {state.value}"

    if cmd == "release_payload":
        if state is not DroneState.DROPPING:
            return False, f"release_payload rejected in {state.value} (requires DROPPING)"
        if ctx.supports and "release_payload" not in ctx.supports:
            return False, "release_payload not in drone supports"
        if not ctx.has_approval_token:
            return False, "release_payload requires valid approval token"
        return True, "release_payload allowed in DROPPING"

    if cmd == "start_tow":
        if state is not DroneState.ON_SCENE:
            return False, f"start_tow rejected in {state.value} (requires ON_SCENE)"
        if ctx.supports and "start_tow" not in ctx.supports:
            return False, "start_tow not in drone supports"
        if not ctx.has_approval_token:
            return False, "start_tow requires valid approval token"
        return True, "start_tow allowed in ON_SCENE"

    if cmd == "stop_tow":
        if state in {DroneState.TOWING, DroneState.RELEASING}:
            return True, f"stop_tow allowed in {state.value}"
        return False, f"stop_tow rejected in {state.value} (requires TOWING/RELEASING)"

    if cmd == "rtl":
        if state in _RTL_LAND_STATES:
            return True, f"rtl allowed in {state.value}"
        return False, f"rtl rejected in {state.value}"

    if cmd == "land":
        if state in _RTL_LAND_STATES or state is DroneState.RTL:
            return True, f"land allowed in {state.value}"
        return False, f"land rejected in {state.value}"

    return False, f"unknown command {command!r}"


# ---------------------------------------------------------------------------
# FSM
# ---------------------------------------------------------------------------
class DroneFSM:
    """Deterministic drone state machine (spec §5.1-§5.3, §7.5)."""

    def __init__(
        self,
        drone_id: str,
        *,
        initial_state: DroneState = DroneState.DISCONNECTED,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        self.drone_id = drone_id
        self._state = initial_state
        self._history: list[DroneTransitionRecord] = []

    @property
    def state(self) -> DroneState:
        """Current drone state."""
        return self._state

    @property
    def history(self) -> tuple[DroneTransitionRecord, ...]:
        """Recorded state transitions in order."""
        return tuple(self._history)

    def can(self, event: DroneEvent, ctx: DroneContext) -> bool:
        """Whether ``event`` is legal and its guard passes in the current state."""
        transition = TRANSITIONS.get((self._state, event))
        if transition is None:
            return False
        if transition.guard is None:
            return True
        ok, _ = transition.guard(ctx)
        return ok

    def fire(
        self,
        event: DroneEvent,
        ctx: DroneContext,
        *,
        ts_mono: float | None = None,
    ) -> DroneState:
        """Apply ``event`` or raise :class:`InvalidDroneTransitionError`."""
        transition = TRANSITIONS.get((self._state, event))
        if transition is None:
            raise InvalidDroneTransitionError(
                f"{self.drone_id}: event {event} is not allowed in {self._state}"
            )
        if transition.guard is not None:
            ok, reason = transition.guard(ctx)
            if not ok:
                raise InvalidDroneTransitionError(
                    f"{self.drone_id}: guard rejected {event} in {self._state}: {reason}"
                )
        previous = self._state
        self._state = transition.to_state
        self._history.append(
            DroneTransitionRecord(
                event=event,
                from_state=previous,
                to_state=transition.to_state,
                ts_mono=ts_mono,
            )
        )
        return self._state

    def can_accept(self, command: str, ctx: DroneContext) -> tuple[bool, str]:
        """Delegate to :func:`can_accept` for the current state."""
        return can_accept(self._state, command, ctx)

    def apply(self, envelope: Envelope) -> DroneState | None:
        """Apply one ``DRONE_STATE_CHANGED`` bus envelope for this drone."""
        if envelope.type is not EventType.DRONE_STATE_CHANGED:
            return None
        if envelope.payload.get("drone_id") != self.drone_id:
            return None
        raw_to = envelope.payload.get("to")
        if not isinstance(raw_to, str):
            return None
        try:
            target = DroneState(raw_to)
        except ValueError:
            return None
        previous = self._state
        self._state = target
        self._history.append(
            DroneTransitionRecord(
                event=None,
                from_state=previous,
                to_state=target,
                ts_mono=envelope.ts_mono,
            )
        )
        return target

    @classmethod
    def from_events(cls, drone_id: str, events: Iterable[Envelope]) -> Self:
        """Rebuild a :class:`DroneFSM` from stored ``DRONE_STATE_CHANGED`` events."""
        fsm = cls(drone_id)
        for event in events:
            fsm.apply(event)
        return fsm
