"""Incident manager: confirmed target → approved rescue → hand-off (§7.15).

The manager is the only component that turns a ``TARGET_CONFIRMED`` event
into action.  For every confirmed target it:

1. matches the plan's ``incident_rules`` by target class;
2. opens an incident and pins the reporting scout in ``HOVER_AND_TRACK`` —
   the scout's unflown sector waypoints are preserved;
3. runs the Hungarian :func:`~aegis.planning.allocator.allocate` over the
   available rescue units; if nobody is feasible it publishes
   ``DISPATCH_GROUND_TEAM`` with the Arabic reason and stops;
4. asks :class:`~aegis.cognitive.approval_gate.ApprovalGate` for a signed
   token before every irreversible step (drop, tow, release);
5. flies ``DISPATCHED → ON_SCENE → DROPPING → TOWING → RELEASING → RTL``
   through the safety-gated :class:`~aegis.orchestration.fleet_gateway.FleetGateway`;
6. re-estimates the drifting victim and the shore point every two seconds
   while the incident is active;
7. resumes the scout so it continues its sector from the exact waypoint it
   paused on.

A denied approval never executes the irreversible command: the manager
publishes the denial, dispatches the ground team and resumes the scout.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aegis.cognitive.approval_gate import (
    ApprovalGate,
    ApprovalOutcome,
    ApprovalRequest,
    decision_event_payload,
    request_event_payload,
)
from aegis.contracts import (
    DispatchSpec,
    DroneRole,
    Envelope,
    EventType,
    IncidentRule,
    MissionPlan,
    TargetClass,
)
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus, Subscription
from aegis.core.fleet_registry import Fleet
from aegis.core.ids import Uuid7Factory
from aegis.core.world_config import (
    GeofenceConfig,
    ShorelineConfig,
    load_geofence,
    load_shoreline,
)
from aegis.planning.allocator import (
    Allocation,
    AllocationResult,
    AllocatorConfig,
    Incident,
    allocate,
    ground_team_event_payload,
)
from aegis.planning.feasibility import RescueUnit
from aegis.planning.shoreline import Point2, choose_shore_point

from .fleet_gateway import FleetGateway, GatewayError
from .mission_runner import ScoutController

__all__ = [
    "ApprovalDeniedError",
    "IncidentError",
    "IncidentManager",
    "IncidentRecord",
    "TargetReport",
]

_DEFAULT_TRANSIT_ALT_M = 20.0


class IncidentError(RuntimeError):
    """The incident manager was used in an illegal state."""


class ApprovalDeniedError(IncidentError):
    """The commander refused an irreversible rescue action."""

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__(f"approval {request.request_id} was denied")
        self.request = request


@dataclass(frozen=True, slots=True)
class TargetReport:
    """The fields the manager reads from a ``TARGET_CONFIRMED`` payload."""

    target_id: str
    target_class: TargetClass
    target_enu: Point2
    drift_ms: Point2
    confidence: float
    sigma_m: float
    detected_at_s: float
    scout_id: str | None
    snapshot_path: str | None
    snapshot_sha256: str | None


@dataclass(slots=True)
class IncidentRecord:
    """Live state of one incident (mutable while the rescue runs)."""

    incident_id: str
    target: TargetReport
    rule_id: str
    status: str = "OPEN"
    target_enu: Point2 = (0.0, 0.0)
    shore_enu: Point2 | None = None
    access_id: str | None = None
    rescue_id: str | None = None
    reasons: tuple[str, ...] = ()
    message_ar: str | None = None
    last_confirmed_mono: float = 0.0
    last_update_mono: float = 0.0
    done: asyncio.Event = field(default_factory=asyncio.Event)
    updates: int = 0

    @property
    def target_id(self) -> str:
        """Stable target id from perception."""
        return self.target.target_id

    @property
    def scout_id(self) -> str | None:
        """Scout that reported the target."""
        return self.target.scout_id

    @property
    def closed(self) -> bool:
        """Whether the incident reached a terminal outcome."""
        return self.done.is_set()

    def summary(self) -> dict[str, Any]:
        """JSON-friendly view for events and the reporter."""
        payload: dict[str, Any] = {
            "incident_id": self.incident_id,
            "target_id": self.target_id,
            "target_class": self.target.target_class.value,
            "target_enu": list(self.target_enu),
            "drift_ms": list(self.target.drift_ms),
            "confidence": self.target.confidence,
            "sigma_m": self.target.sigma_m,
            "detected_at_s": self.target.detected_at_s,
            "rule_id": self.rule_id,
            "status": self.status,
            "scout_id": self.scout_id,
            "rescue_id": self.rescue_id,
            "updates": self.updates,
        }
        if self.shore_enu is not None:
            payload["shore_enu"] = list(self.shore_enu)
        if self.access_id is not None:
            payload["access_id"] = self.access_id
        if self.target.snapshot_path is not None:
            payload["snapshot_path"] = self.target.snapshot_path
        if self.target.snapshot_sha256 is not None:
            payload["snapshot_sha256"] = self.target.snapshot_sha256
        if self.reasons:
            payload["reasons"] = list(self.reasons)
        if self.message_ar is not None:
            payload["message_ar"] = self.message_ar
        return payload


def _sha256_file(path: str | None) -> str | None:
    if path is None:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _point(value: Any) -> Point2 | None:
    if isinstance(value, Mapping):
        try:
            return (float(value["e"]), float(value["n"]))
        except (KeyError, TypeError, ValueError):
            return None
    if (
        isinstance(value, Sequence)
        and not isinstance(value, str | bytes)
        and len(value) >= 2
    ):
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            return None
    return None


class IncidentManager:
    """Match ``TARGET_CONFIRMED`` to rules and run the rescue lifecycle."""

    def __init__(
        self,
        *,
        bus: EventBus,
        clock: Clock,
        gateway: FleetGateway,
        fleet: Fleet,
        plan: MissionPlan,
        controllers: Mapping[str, ScoutController],
        approval_gate: ApprovalGate | None = None,
        shoreline: ShorelineConfig | None = None,
        geofence: GeofenceConfig | None = None,
        ground_team_base_enu: Point2 = (0.0, 0.0),
        wind_ms: float = 0.0,
        update_period_s: float = 2.0,
        transit_alt_m: float | None = None,
        target_provider: Callable[[], Point2 | None] | None = None,
        allocator_config: AllocatorConfig | None = None,
        source: str = "INCIDENT_MANAGER",
    ) -> None:
        if update_period_s <= 0.0:
            raise ValueError("update_period_s must be positive")
        if wind_ms < 0.0:
            raise ValueError("wind_ms cannot be negative")
        self._bus = bus
        self._clock = clock
        self._gateway = gateway
        self._fleet = fleet
        self._plan = plan
        self._controllers = dict(controllers)
        self._shoreline = load_shoreline() if shoreline is None else shoreline
        self._geofence = load_geofence() if geofence is None else geofence
        self._ground_team_base = ground_team_base_enu
        self._wind_ms = wind_ms
        self._update_period_s = update_period_s
        self._transit_alt_m = (
            max(plan.coverage.altitude_m, _DEFAULT_TRANSIT_ALT_M)
            if transit_alt_m is None
            else transit_alt_m
        )
        self._target_provider = target_provider
        self._allocator_config = (
            AllocatorConfig() if allocator_config is None else allocator_config
        )
        self._gate = (
            ApprovalGate(
                plan,
                clock=clock,
                fleet=fleet,
                geofence=self._geofence,
                shoreline=self._shoreline,
            )
            if approval_gate is None
            else approval_gate
        )
        self._source = source
        self._ids = Uuid7Factory(clock, tag=source)
        self._seq = 0

        self._incidents: dict[str, IncidentRecord] = {}
        self._by_target: dict[str, str] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._drift_tasks: dict[str, asyncio.Task[None]] = {}
        self._approval_waiters: dict[str, asyncio.Future[str]] = {}
        self._subscription: Subscription | None = None
        self._started = False
        self._counter = 0
        self._telemetry: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def approval_gate(self) -> ApprovalGate:
        """The gate that signs irreversible rescue actions."""
        return self._gate

    @property
    def pending_approvals(self) -> tuple[ApprovalRequest, ...]:
        """Requests waiting for the commander right now."""
        return self._gate.pending

    @property
    def incidents(self) -> tuple[IncidentRecord, ...]:
        """Every incident in creation order."""
        return tuple(self._incidents.values())

    @property
    def all_closed(self) -> bool:
        """Whether at least one incident exists and all are closed."""
        return bool(self._incidents) and all(
            record.closed for record in self._incidents.values()
        )

    def incident(self, incident_id: str) -> IncidentRecord:
        """Return one incident or raise :class:`IncidentError`."""
        try:
            return self._incidents[incident_id]
        except KeyError as exc:
            raise IncidentError(f"unknown incident {incident_id!r}") from exc

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Subscribe to target confirmations and telemetry."""
        if self._started:
            return
        self._started = True
        self._subscription = self._bus.subscribe(
            "*", self._on_event, qsize=100_000, lossy=False
        )

    async def stop(self) -> None:
        """Cancel every running incident and release the subscription."""
        subscription, self._subscription = self._subscription, None
        if subscription is not None:
            await subscription.close()
        for task in list(self._tasks.values()):
            task.cancel()
        for task in list(self._drift_tasks.values()):
            task.cancel()
        pending = [*self._tasks.values(), *self._drift_tasks.values()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        self._drift_tasks.clear()
        self._started = False

    async def wait_closed(self, *, timeout_s: float = 3600.0) -> None:
        """Wait until every opened incident reached a terminal outcome."""
        deadline = self._clock.now_mono() + timeout_s
        while self._clock.now_mono() <= deadline:
            if self.all_closed:
                return
            await self._clock.sleep(0.25)
        raise IncidentError("timed out waiting for the incidents to close")

    # ------------------------------------------------------------------
    # Commander decisions
    # ------------------------------------------------------------------
    async def approve(self, request_id: str, *, operator: str = "operator") -> str:
        """Approve a pending request, publish the audit event and unblock."""
        request = self._gate.get(request_id)
        if request is None:
            raise IncidentError(f"unknown approval request {request_id!r}")
        token = self._gate.approve(request_id, operator=operator)
        await self._emit(
            EventType.APPROVAL_GRANTED,
            decision_event_payload(request),
            correlation_id=request.command_id,
        )
        waiter = self._approval_waiters.pop(request_id, None)
        if waiter is not None and not waiter.done():
            waiter.set_result(token)
        return token

    async def deny(
        self,
        request_id: str,
        *,
        operator: str = "operator",
        reason: str = "رفض القائد",
    ) -> None:
        """Deny a pending request and unblock the rescue with a refusal."""
        request = self._gate.get(request_id)
        if request is None:
            raise IncidentError(f"unknown approval request {request_id!r}")
        self._gate.deny(request_id, operator=operator, reason=reason)
        await self._emit(
            EventType.APPROVAL_DENIED,
            decision_event_payload(request),
            correlation_id=request.command_id,
        )
        waiter = self._approval_waiters.pop(request_id, None)
        if waiter is not None and not waiter.done():
            waiter.set_exception(ApprovalDeniedError(request))

    # ------------------------------------------------------------------
    # Event intake
    # ------------------------------------------------------------------
    async def _on_event(self, envelope: Envelope) -> None:
        if envelope.mission_id is not None and envelope.mission_id != self._plan.mission_id:
            return
        if envelope.type is EventType.TELEMETRY:
            drone_id = envelope.payload.get("drone_id")
            if isinstance(drone_id, str):
                self._telemetry[drone_id] = dict(envelope.payload)
            return
        if envelope.type is not EventType.TARGET_CONFIRMED:
            return
        report = self._parse_target(envelope)
        if report is None:
            return
        if report.target_id in self._by_target:
            return
        rule = self._match_rule(report.target_class)
        if rule is None:
            return
        self._counter += 1
        incident_id = f"INC-{self._counter:04d}"
        record = IncidentRecord(
            incident_id=incident_id,
            target=report,
            rule_id=rule.id,
            target_enu=report.target_enu,
            last_confirmed_mono=envelope.ts_mono,
            last_update_mono=envelope.ts_mono,
        )
        self._incidents[incident_id] = record
        self._by_target[report.target_id] = incident_id
        task = asyncio.create_task(
            self._run_incident(record), name=f"aegis-incident-{incident_id}"
        )
        self._tasks[incident_id] = task

    def _parse_target(self, envelope: Envelope) -> TargetReport | None:
        payload = envelope.payload
        target_id = payload.get("target_id")
        if not isinstance(target_id, str) or not target_id:
            return None
        position = _point(payload.get("pos_enu") or payload.get("target_enu"))
        if position is None:
            return None
        raw_class = payload.get("cls") or payload.get("target_class") or "drowning_person"
        try:
            target_class = TargetClass(str(raw_class))
        except ValueError:
            return None
        drift = _point(payload.get("vel_enu") or payload.get("drift_ms")) or (0.0, 0.0)
        sigma = float(payload.get("sigma_m", 0.0) or 0.0)
        hits = payload.get("hits")
        window = payload.get("window")
        confidence = 1.0
        if isinstance(hits, int) and isinstance(window, int) and window > 0:
            confidence = min(1.0, max(0.0, hits / window))
        elif isinstance(payload.get("confidence"), int | float):
            confidence = min(1.0, max(0.0, float(payload["confidence"])))
        detected = payload.get("last_seen", envelope.ts_mono)
        detected_at = float(detected) if isinstance(detected, int | float) else envelope.ts_mono
        reporters = payload.get("reporters")
        scout_id: str | None = None
        if isinstance(reporters, Sequence) and reporters:
            first = reporters[0]
            scout_id = first if isinstance(first, str) else None
        elif isinstance(payload.get("drone_id"), str):
            scout_id = str(payload["drone_id"])
        snapshot_path = payload.get("snapshot_path")
        snapshot = snapshot_path if isinstance(snapshot_path, str) else None
        sha = payload.get("snapshot_sha256")
        snapshot_sha = sha if isinstance(sha, str) else _sha256_file(snapshot)
        return TargetReport(
            target_id=target_id,
            target_class=target_class,
            target_enu=position,
            drift_ms=drift,
            confidence=confidence,
            sigma_m=sigma,
            detected_at_s=detected_at,
            scout_id=scout_id,
            snapshot_path=snapshot,
            snapshot_sha256=snapshot_sha,
        )

    def _match_rule(self, target_class: TargetClass) -> IncidentRule | None:
        for rule in self._plan.incident_rules:
            if rule.target_class is target_class:
                return rule
        if target_class is TargetClass.DROWNING_PERSON:
            for rule in self._plan.incident_rules:
                if rule.target_class is TargetClass.PERSON:
                    return rule
        return None

    # ------------------------------------------------------------------
    # Incident lifecycle
    # ------------------------------------------------------------------
    async def _run_incident(self, record: IncidentRecord) -> None:
        rule = next(
            (item for item in self._plan.incident_rules if item.id == record.rule_id),
            None,
        )
        controller = (
            self._controllers.get(record.scout_id)
            if record.scout_id is not None
            else None
        )
        await self._emit(
            EventType.INCIDENT_OPENED,
            {
                **record.summary(),
                "plan_id": self._plan.mission_id,
                "rule_id": record.rule_id,
            },
            correlation_id=record.incident_id,
        )
        if controller is not None:
            await controller.pin(record.target_enu)
            await self._emit(
                EventType.DRONE_STATE_CHANGED,
                {
                    "drone_id": controller.drone_id,
                    "state": "HOVER_AND_TRACK",
                    "incident_id": record.incident_id,
                },
                correlation_id=record.incident_id,
            )
        drift_task = asyncio.create_task(
            self._drift_loop(record, controller),
            name=f"aegis-drift-{record.incident_id}",
        )
        self._drift_tasks[record.incident_id] = drift_task
        try:
            assert rule is not None
            await self._dispatch(record, rule)
        except ApprovalDeniedError as denied:
            record.status = "DENIED"
            record.reasons = ("approval_denied",)
            record.message_ar = (
                f"رفض القائد الفعل {denied.request.action} للحادثة "
                f"{record.incident_id}؛ تم توجيه فريق بري."
            )
            await self._emit_ground_team(
                record,
                reasons=record.reasons,
                message=record.message_ar,
            )
        except Exception as exc:  # a rescue failure must still free the scout
            record.status = "FAILED"
            record.reasons = ("rescue_failed",)
            record.message_ar = (
                f"فشل إنقاذ الحادثة {record.incident_id}: {exc}"
            )
            await self._emit_ground_team(
                record,
                reasons=record.reasons,
                message=record.message_ar,
            )
        finally:
            drift_task.cancel()
            await asyncio.gather(drift_task, return_exceptions=True)
            self._drift_tasks.pop(record.incident_id, None)
            if controller is not None:
                await controller.resume()
                await self._emit(
                    EventType.DRONE_STATE_CHANGED,
                    {
                        "drone_id": controller.drone_id,
                        "state": "SCANNING",
                        "incident_id": record.incident_id,
                    },
                    correlation_id=record.incident_id,
                )
            if record.rescue_id is not None and record.status != "CLOSED":
                # A denied or failed rescue must not leave the rescue unit
                # hovering over the victim; bring it home.
                with contextlib.suppress(GatewayError):
                    await self._gateway.execute(record.rescue_id, "rtl")
            await self._emit(
                EventType.MISSION_STATE_CHANGED,
                {
                    "mission_id": self._plan.mission_id,
                    "state": "RUNNING",
                    "incident_id": record.incident_id,
                    "incident_status": record.status,
                },
                correlation_id=record.incident_id,
            )
            record.done.set()

    async def _dispatch(self, record: IncidentRecord, rule: IncidentRule) -> None:
        dispatch = rule.dispatch
        if dispatch is None:
            record.status = "CLOSED"
            record.message_ar = "القاعدة لا تتضمن إرسال وحدة إنقاذ."
            return
        incident = Incident(
            incident_id=record.incident_id,
            target_enu=record.target_enu,
            drift_ms=record.target.drift_ms,
            confidence=record.target.confidence,
            detected_at_s=record.target.detected_at_s,
            drift_toward_depth_ms=math.hypot(*record.target.drift_ms),
        )
        units = self._rescue_units(dispatch.required_role)
        result: AllocationResult = allocate(
            [incident],
            units,
            shoreline=self._shoreline,
            ground_team_base_enu=self._ground_team_base,
            now_s=self._clock.now_mono(),
            config=self._allocator_config,
            geofence=self._geofence,
            wind_ms=self._wind_ms,
        )
        allocation = result.for_incident(record.incident_id)
        if allocation is None:
            refusal = next(
                (
                    item
                    for item in result.unassigned
                    if item.incident_id == record.incident_id
                ),
                None,
            )
            ground = next(
                (
                    item
                    for item in result.ground_team_dispatches
                    if item.incident_id == record.incident_id
                ),
                None,
            )
            record.status = "GROUND_TEAM"
            record.reasons = refusal.reasons if refusal is not None else ("unassigned",)
            record.message_ar = (
                refusal.message_ar if refusal is not None else "لا توجد وحدة إنقاذ متاحة."
            )
            if ground is not None:
                if ground.shore_point is not None:
                    record.shore_enu = ground.shore_point
                record.access_id = ground.access_id
                await self._emit(
                    EventType.DISPATCH_GROUND_TEAM,
                    ground_team_event_payload(ground),
                    correlation_id=record.incident_id,
                )
            else:
                await self._emit_ground_team(
                    record,
                    reasons=record.reasons,
                    message=record.message_ar,
                )
            return

        record.rescue_id = allocation.drone_id
        record.shore_enu = allocation.shore_enu
        access = self._shoreline.nearest_accessible(*allocation.shore_enu)
        record.access_id = access.id if access is not None else None
        record.status = "DISPATCHED"
        await self._emit(
            EventType.DISPATCH_PROPOSED,
            {
                "incident_id": record.incident_id,
                "target_id": record.target_id,
                "drone_id": allocation.drone_id,
                "eta_s": allocation.eta_s,
                "margin": allocation.margin,
                "cost": allocation.cost,
                "target_enu": list(record.target_enu),
                "shore_enu": list(allocation.shore_enu),
                "access_id": record.access_id,
                "sequence": [step.value for step in dispatch.sequence],
                "drop_alt_m": dispatch.drop_alt_m,
                "approval": dispatch.approval.value,
            },
            correlation_id=record.incident_id,
        )
        await self._execute_rescue(record, allocation, dispatch)

    async def _execute_rescue(
        self,
        record: IncidentRecord,
        allocation: Allocation,
        dispatch: DispatchSpec,
    ) -> None:
        drone_id = allocation.drone_id
        drop_alt = float(dispatch.drop_alt_m)
        await self._gateway.execute(drone_id, "connect")
        await self._gateway.execute(drone_id, "arm")
        await self._gateway.execute(
            drone_id, "takeoff", {"alt_m": self._transit_alt_m}
        )
        await self._set_drone_state(record, "DISPATCHED")

        # FLY_TO_TARGET — correct the last leg while the victim drifts.
        target = self._current_target(record)
        for _ in range(6):
            await self._gateway.execute(
                drone_id,
                "goto_local",
                {"e": target[0], "n": target[1], "u": self._transit_alt_m},
            )
            updated = self._current_target(record)
            if math.dist(updated, target) < 1.0:
                break
            target = updated
        record.status = "ON_SCENE"
        await self._set_drone_state(record, "ON_SCENE")

        # Descend to the drop altitude above the victim.
        target = self._current_target(record)
        await self._gateway.execute(
            drone_id,
            "goto_local",
            {"e": target[0], "n": target[1], "u": drop_alt},
        )
        record.status = "DROPPING"
        await self._set_drone_state(record, "DROPPING")
        drop_command_id = f"{self._plan.mission_id}-{record.incident_id}-drop"
        drop_token = await self._require_approval(
            record,
            "DROP_FLOTATION",
            drop_command_id,
            (target[0], target[1], drop_alt),
        )
        await self._gateway.execute(
            drone_id,
            "release_payload",
            command_id=drop_command_id,
            approval_token=drop_token,
            target_enu=(target[0], target[1], drop_alt),
            target_confirmed_ts_mono=record.last_confirmed_mono,
            target_sigma_m=record.target.sigma_m,
        )

        # TOWING — attach the line and pull the victim to the chosen shore.
        record.status = "TOWING"
        await self._set_drone_state(record, "TOWING")
        shore = self._current_shore(record)
        tow_command_id = f"{self._plan.mission_id}-{record.incident_id}-tow"
        tow_token = await self._require_approval(
            record,
            "TOW_TO_SHORE",
            tow_command_id,
            (shore[0], shore[1], drop_alt),
        )
        await self._gateway.execute(
            drone_id,
            "start_tow",
            command_id=tow_command_id,
            approval_token=tow_token,
            target_enu=(shore[0], shore[1], drop_alt),
            target_confirmed_ts_mono=record.last_confirmed_mono,
            target_sigma_m=record.target.sigma_m,
        )
        shore = self._current_shore(record)
        await self._gateway.execute(
            drone_id,
            "goto_local",
            {"e": shore[0], "n": shore[1], "u": drop_alt},
        )

        # RELEASING — the commander releases the tow line at the shore.
        record.status = "RELEASING"
        await self._set_drone_state(record, "RELEASING")
        release_command_id = f"{self._plan.mission_id}-{record.incident_id}-release"
        release_token = await self._require_approval(
            record,
            "RELEASE_LINE",
            release_command_id,
            (shore[0], shore[1], drop_alt),
        )
        await self._gateway.execute(
            drone_id,
            "stop_tow",
            command_id=release_command_id,
            approval_token=release_token,
            target_enu=(shore[0], shore[1], drop_alt),
            target_confirmed_ts_mono=record.last_confirmed_mono,
            target_sigma_m=record.target.sigma_m,
        )

        record.status = "RTL"
        await self._set_drone_state(record, "RTL")
        await self._gateway.execute(drone_id, "rtl")
        record.status = "CLOSED"

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------
    async def _require_approval(
        self,
        record: IncidentRecord,
        action: str,
        command_id: str,
        target_enu: tuple[float, float, float],
    ) -> str | None:
        assert record.rescue_id is not None
        outcome: ApprovalOutcome = self._gate.authorize(
            command_id=command_id,
            drone_id=record.rescue_id,
            action=action,
            target_enu=target_enu,
        )
        if outcome.granted:
            if outcome.request is not None:
                await self._emit(
                    EventType.APPROVAL_GRANTED,
                    decision_event_payload(outcome.request),
                    correlation_id=command_id,
                )
            return outcome.token
        request = outcome.request
        if request is None:  # pragma: no cover - granted would be True
            raise IncidentError(f"{action} was neither granted nor requested")
        # Register the waiter *before* announcing the request: the operator
        # may approve as soon as the event is visible, and a decision that
        # arrives early must not be lost.
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[str] = loop.create_future()
        self._approval_waiters[request.request_id] = waiter
        await self._emit(
            EventType.APPROVAL_REQUESTED,
            request_event_payload(request),
            correlation_id=command_id,
        )
        token = await waiter
        return token

    # ------------------------------------------------------------------
    # Drift and shore updates
    # ------------------------------------------------------------------
    async def _drift_loop(
        self,
        record: IncidentRecord,
        controller: ScoutController | None,
    ) -> None:
        while not record.done.is_set():
            await self._clock.sleep(self._update_period_s)
            if record.done.is_set():
                return
            now = self._clock.now_mono()
            updated: Point2 | None = None
            if self._target_provider is not None:
                updated = self._target_provider()
            if updated is None:
                elapsed = now - record.last_update_mono
                updated = (
                    record.target_enu[0] + record.target.drift_ms[0] * elapsed,
                    record.target_enu[1] + record.target.drift_ms[1] * elapsed,
                )
            record.target_enu = updated
            record.last_update_mono = now
            record.last_confirmed_mono = now
            record.updates += 1
            shore = choose_shore_point(
                updated,
                self._shoreline,
                self._ground_team_base,
                v_tow_ms=self._allocator_config.rescue.tow_speed_ms,
                beta=0.5,
                geofence=self._geofence,
            )
            if shore.feasible and shore.point is not None:
                record.shore_enu = shore.point
                record.access_id = shore.access_id
            if controller is not None:
                await controller.update_hold(updated)
            await self._emit(
                EventType.TARGET_CANDIDATE,
                {
                    "target_id": record.target_id,
                    "cls": record.target.target_class.value,
                    "pos_enu": {"e": updated[0], "n": updated[1], "u": 0.0},
                    "vel_enu": {
                        "e": record.target.drift_ms[0],
                        "n": record.target.drift_ms[1],
                        "u": 0.0,
                    },
                    "sigma_m": record.target.sigma_m,
                    "confirmed": True,
                    "last_seen": now,
                    "reporters": [record.scout_id] if record.scout_id else [],
                    "incident_id": record.incident_id,
                    "source": "INCIDENT_UPDATE",
                    "shore_enu": (
                        list(record.shore_enu) if record.shore_enu is not None else None
                    ),
                    "access_id": record.access_id,
                },
                correlation_id=record.incident_id,
            )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _rescue_units(self, role: DroneRole) -> list[RescueUnit]:
        units: list[RescueUnit] = []
        for entry in self._fleet.find(role=role):
            if entry.capabilities.energy is None:
                continue
            telemetry = self._telemetry.get(entry.drone_id, {})
            raw_battery = telemetry.get("battery_pct")
            battery = float(raw_battery) if isinstance(raw_battery, int | float) else 100.0
            raw_state = telemetry.get("state")
            state = str(raw_state) if isinstance(raw_state, str) else "ARMED"
            if state.upper() not in {"ARMED", "HOVER", "HOVERING", "EN_ROUTE"}:
                state = "ARMED"
            units.append(
                RescueUnit(
                    drone_id=entry.drone_id,
                    home_enu=(entry.home[0], entry.home[1]),
                    battery_pct=min(100.0, max(0.0, battery)),
                    capabilities=entry.capabilities,
                    state=state,
                    max_speed_ms=entry.capabilities.max_speed_ms,
                )
            )
        return units

    def _current_target(self, record: IncidentRecord) -> Point2:
        return record.target_enu

    def _current_shore(self, record: IncidentRecord) -> Point2:
        if record.shore_enu is not None:
            return record.shore_enu
        shore = choose_shore_point(
            record.target_enu,
            self._shoreline,
            self._ground_team_base,
            v_tow_ms=self._allocator_config.rescue.tow_speed_ms,
            geofence=self._geofence,
        )
        if not shore.feasible or shore.point is None:
            raise IncidentError("no accessible shore point for the rescue")
        record.shore_enu = shore.point
        record.access_id = shore.access_id
        return shore.point

    async def _set_drone_state(self, record: IncidentRecord, state: str) -> None:
        await self._emit(
            EventType.DRONE_STATE_CHANGED,
            {
                "drone_id": record.rescue_id,
                "state": state,
                "incident_id": record.incident_id,
            },
            correlation_id=record.incident_id,
        )

    async def _emit_ground_team(
        self,
        record: IncidentRecord,
        *,
        reasons: Sequence[str],
        message: str,
    ) -> None:
        payload: dict[str, Any] = {
            "incident_id": record.incident_id,
            "target_id": record.target_id,
            "reasons": list(reasons),
            "message_ar": message,
        }
        if record.shore_enu is not None:
            payload["shore_enu"] = list(record.shore_enu)
        if record.access_id is not None:
            payload["access_id"] = record.access_id
        await self._emit(
            EventType.DISPATCH_GROUND_TEAM,
            payload,
            correlation_id=record.incident_id,
        )

    async def _emit(
        self,
        event_type: EventType,
        payload: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> Envelope:
        self._seq += 1
        envelope = Envelope(
            event_id=self._ids.new(),
            seq=self._seq,
            ts_utc=self._clock.now_utc().isoformat(),
            ts_mono=self._clock.now_mono(),
            mission_id=self._plan.mission_id,
            correlation_id=correlation_id,
            source=self._source,
            type=event_type,
            payload=payload,
        )
        await self._bus.publish(envelope)
        return envelope
