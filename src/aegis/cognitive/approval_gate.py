"""Approval gate: L0/L1/L2 and short-lived HMAC tokens (spec §5.6 S-06).

Irreversible rescue actions — dropping the flotation device, starting the tow
and releasing the line — never execute on the strength of a plan alone.  The
gate enforces three autonomy levels:

- **L0** forbids irreversible actions entirely;
- **L1** puts the action in front of the commander and waits;
- **L2** auto-issues the token only for actions that are already listed in
  the approved plan's rescue sequences.

Every granted token is an HMAC-SHA256 signature over
``(mission_id, command_id, drone_id, action, expiry)`` with a 60-second TTL.
Verification rejects a missing token, a token minted by another gate, a
tampered signature, an expired token and any attempt to reuse the token for
another command, drone, action or mission.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from aegis.contracts import ApprovalLevel, DroneRole, MissionPlan, MissionType
from aegis.core import (
    ApprovalTokenService,
    Clock,
    Fleet,
    FlightCommand,
    GeofenceConfig,
    RealClock,
    ShorelineConfig,
    ZonesConfig,
    load_fleet_registry,
)

from .plan_compiler import PlanningSettings
from .plan_validator import PlanValidationResult, validate_plan

__all__ = [
    "IRREVERSIBLE_ACTIONS",
    "ApprovalAudit",
    "ApprovalError",
    "ApprovalGate",
    "ApprovalOutcome",
    "ApprovalRequest",
    "ApprovalStatus",
    "ApprovalSummary",
    "decision_event_payload",
    "request_event_payload",
]

IRREVERSIBLE_ACTIONS: frozenset[str] = frozenset(
    {"DROP_FLOTATION", "TOW_TO_SHORE", "RELEASE_LINE"}
)
"""Rescue steps that cannot be undone and therefore need a signed token."""

_PLAN_TO_HAL: dict[str, str] = {
    "DROP_FLOTATION": "release_payload",
    "TOW_TO_SHORE": "start_tow",
    "RELEASE_LINE": "stop_tow",
}
"""Plan rescue steps → HAL command names used by the safety gate (S-06)."""

_HAL_TO_PLAN: dict[str, str] = {hal: plan for plan, hal in _PLAN_TO_HAL.items()}


def _plan_action(action: str) -> str:
    """Return the plan-step spelling of ``action`` (idempotent)."""
    normalized = action.strip().upper()
    return _HAL_TO_PLAN.get(normalized, normalized)


def _hal_action(action: str) -> str:
    """Return the HAL command spelling of ``action`` (idempotent)."""
    return _PLAN_TO_HAL.get(_plan_action(action), action.strip().lower())


DEFAULT_SECRET = "aegis-dev-secret-change-in-production"


class ApprovalError(RuntimeError):
    """An approval request was used in an illegal way."""


class ApprovalStatus(StrEnum):
    """Lifecycle of one approval request."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    AUTO_APPROVED = "AUTO_APPROVED"
    DENIED = "DENIED"


@dataclass(slots=True)
class ApprovalRequest:
    """One request to perform an irreversible action."""

    request_id: str
    mission_id: str
    command_id: str
    drone_id: str
    action: str
    target_enu: tuple[float, float, float] | None
    status: ApprovalStatus
    created_mono: float
    decided_mono: float | None = None
    operator: str | None = None
    reason: str | None = None
    token: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalOutcome:
    """Result of asking the gate whether an action may run."""

    granted: bool
    requires_approval: bool
    request: ApprovalRequest | None
    token: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ApprovalSummary:
    """Everything the commander sees before approving a plan."""

    mission_id: str
    level: ApprovalLevel
    validation_ok: bool
    drone_count: int
    estimated_duration_s: float | None
    battery_margin: float | None
    risks: tuple[str, ...]
    irreversible_actions: tuple[str, ...]
    issues: tuple[str, ...]
    text_ar: str


def _format_duration(duration_s: float | None) -> str:
    if duration_s is None:
        return "غير متاح"
    return f"{duration_s / 60.0:.1f} دقيقة"


def _format_margin(margin: float | None) -> str:
    if margin is None:
        return "غير متاح"
    return f"{margin * 100.0:.1f}%"


def request_event_payload(request: ApprovalRequest) -> dict[str, Any]:
    """Payload for ``APPROVAL_REQUESTED`` (the token is never included)."""
    payload: dict[str, Any] = {
        "request_id": request.request_id,
        "mission_id": request.mission_id,
        "command_id": request.command_id,
        "drone_id": request.drone_id,
        "action": request.action,
        "created_mono": request.created_mono,
    }
    if request.target_enu is not None:
        payload["target_enu"] = list(request.target_enu)
    return payload


def decision_event_payload(request: ApprovalRequest) -> dict[str, Any]:
    """Payload for ``APPROVAL_GRANTED`` / ``APPROVAL_DENIED``."""
    payload: dict[str, Any] = {
        "request_id": request.request_id,
        "mission_id": request.mission_id,
        "command_id": request.command_id,
        "drone_id": request.drone_id,
        "action": request.action,
        "status": request.status.value,
        "operator": request.operator,
        "reason": request.reason,
        "decided_mono": request.decided_mono,
    }
    if request.target_enu is not None:
        payload["target_enu"] = list(request.target_enu)
    return payload


class ApprovalGate:
    """Issue and verify approval tokens for one plan."""

    def __init__(
        self,
        plan: MissionPlan,
        *,
        tokens: ApprovalTokenService | None = None,
        clock: Clock | None = None,
        level: ApprovalLevel | None = None,
        validation: PlanValidationResult | None = None,
        fleet: Fleet | None = None,
        zones: ZonesConfig | None = None,
        geofence: GeofenceConfig | None = None,
        shoreline: ShorelineConfig | None = None,
        settings: PlanningSettings | None = None,
        secret: str = DEFAULT_SECRET,
    ) -> None:
        self.plan = plan
        self.level = plan.constraints.approval_level if level is None else level
        self._clock: Clock = RealClock() if clock is None else clock
        self._tokens = (
            ApprovalTokenService(secret, ttl_s=60.0) if tokens is None else tokens
        )
        self._fleet = load_fleet_registry() if fleet is None else fleet
        self._validation = (
            validate_plan(
                plan,
                fleet=self._fleet,
                zones=zones,
                geofence=geofence,
                shoreline=shoreline,
                settings=settings,
            )
            if validation is None
            else validation
        )
        self._requests: dict[str, ApprovalRequest] = {}
        self._by_command: dict[str, ApprovalRequest] = {}
        self._issued: set[str] = set()
        self._counter = 0
        self._summary = self._build_summary()

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    @property
    def validation(self) -> PlanValidationResult:
        """The validation result the summary was built from."""
        return self._validation

    @property
    def summary(self) -> ApprovalSummary:
        """The commander-facing summary (fixed for this plan)."""
        return self._summary

    def _build_summary(self) -> ApprovalSummary:
        plan = self.plan
        dispatches = [
            rule.dispatch for rule in plan.incident_rules if rule.dispatch is not None
        ]
        irreversible = sorted(
            {
                step.value
                for dispatch in dispatches
                for step in dispatch.sequence
                if step.value in IRREVERSIBLE_ACTIONS
            }
        )
        scouts = (
            self._fleet.find(role=DroneRole.ROLE_SCOUT)
            if plan.mission_type
            not in {MissionType.STATUS_QUERY, MissionType.ABORT}
            else []
        )
        rescue_units = (
            self._fleet.find(role=dispatches[0].required_role) if dispatches else []
        )
        drone_count = len(scouts) + len(rescue_units)
        duration = self._validation.metrics.get("duration_s")
        margin = self._validation.metrics.get("battery_margin")

        risks: list[str] = []
        if not self._validation.ok:
            risks.append("الخطة لم تجتز مدقق الخطط")
        if dispatches:
            risks.append("سحب غريق في مياه مفتوحة")
        if duration is not None and duration > 900.0:
            risks.append("مدة المهمة تتجاوز 15 دقيقة")
        if margin is not None and margin < 0.2:
            risks.append("هامش بطارية منخفض")
        if self.level is ApprovalLevel.L0 and dispatches:
            risks.append("المستوى L0 لا يسمح بأفعال غير رجعية")
        if not risks:
            risks.append("لا مخاطر إضافية مسجلة")

        issues = tuple(
            f"{issue.code}: {issue.message}" for issue in self._validation.issues
        )
        actions_text = "، ".join(irreversible) if irreversible else "لا يوجد"
        text_ar = "\n".join(
            [
                f"ملخص الخطة {plan.mission_id} — مستوى {self.level.value}",
                f"الدرونات المشاركة: {drone_count}",
                f"المدة المتوقعة: {_format_duration(duration)}",
                f"هامش البطارية: {_format_margin(margin)}",
                f"الأفعال غير الرجعية: {actions_text}",
                f"المخاطر: {'؛ '.join(risks)}",
            ]
        )
        return ApprovalSummary(
            mission_id=plan.mission_id,
            level=self.level,
            validation_ok=self._validation.ok,
            drone_count=drone_count,
            estimated_duration_s=duration,
            battery_margin=margin,
            risks=tuple(risks),
            irreversible_actions=tuple(irreversible),
            issues=issues,
            text_ar=text_ar,
        )

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------
    @staticmethod
    def is_irreversible(action: str) -> bool:
        """Whether ``action`` needs a signed token."""
        return _plan_action(action) in IRREVERSIBLE_ACTIONS

    def plan_allows(self, action: str) -> bool:
        """Whether the approved plan already lists ``action`` in a dispatch."""
        wanted = _plan_action(action)
        return any(
            step.value == wanted
            for rule in self.plan.incident_rules
            if rule.dispatch is not None
            for step in rule.dispatch.sequence
        )

    @property
    def requests(self) -> tuple[ApprovalRequest, ...]:
        """Every request in creation order."""
        return tuple(
            self._requests[key] for key in sorted(self._requests)
        )

    @property
    def pending(self) -> tuple[ApprovalRequest, ...]:
        """Requests still waiting for the commander."""
        return tuple(
            request
            for request in self.requests
            if request.status is ApprovalStatus.PENDING
        )

    def get(self, request_id: str) -> ApprovalRequest | None:
        """Return one request or ``None``."""
        return self._requests.get(request_id)

    def authorize(
        self,
        *,
        command_id: str,
        drone_id: str,
        action: str,
        target_enu: tuple[float, float, float] | None = None,
    ) -> ApprovalOutcome:
        """Decide whether ``action`` may run now.

        Reversible actions are granted without a token.  Irreversible actions
        follow the plan's autonomy level.  The same ``command_id`` always
        maps to the same request, which makes retries idempotent.
        """
        if not command_id or not drone_id:
            raise ApprovalError("command_id and drone_id must be non-empty")
        plan_action = _plan_action(action)
        if not plan_action:
            raise ApprovalError("action must be non-empty")

        existing = self._by_command.get(command_id)
        if existing is not None:
            if existing.status in {ApprovalStatus.APPROVED, ApprovalStatus.AUTO_APPROVED}:
                return ApprovalOutcome(
                    granted=True,
                    requires_approval=True,
                    request=existing,
                    token=existing.token,
                    reason="already approved",
                )
            if existing.status is ApprovalStatus.DENIED:
                return ApprovalOutcome(
                    granted=False,
                    requires_approval=True,
                    request=existing,
                    token=None,
                    reason=existing.reason or "denied",
                )
            return ApprovalOutcome(
                granted=False,
                requires_approval=True,
                request=existing,
                token=None,
                reason="awaiting commander approval",
            )

        if plan_action not in IRREVERSIBLE_ACTIONS:
            return ApprovalOutcome(
                granted=True,
                requires_approval=False,
                request=None,
                token=None,
                reason="reversible action",
            )

        request = self._new_request(
            command_id=command_id,
            drone_id=drone_id,
            action=plan_action,
            target_enu=target_enu,
        )
        if self.level is ApprovalLevel.L0:
            request.status = ApprovalStatus.DENIED
            request.reason = "L0 forbids irreversible actions"
            request.decided_mono = self._clock.now_mono()
            request.operator = "AUTONOMY_L0"
            return ApprovalOutcome(
                granted=False,
                requires_approval=True,
                request=request,
                token=None,
                reason=request.reason,
            )
        if self.level is ApprovalLevel.L2 and self.plan_allows(plan_action):
            self._grant(request, operator="AUTONOMY_L2", status=ApprovalStatus.AUTO_APPROVED)
            return ApprovalOutcome(
                granted=True,
                requires_approval=True,
                request=request,
                token=request.token,
                reason="L2 auto-approved a plan action",
            )
        return ApprovalOutcome(
            granted=False,
            requires_approval=True,
            request=request,
            token=None,
            reason="awaiting commander approval",
        )

    def approve(self, request_id: str, *, operator: str = "operator") -> str:
        """Commander approves a pending request; returns the signed token."""
        request = self._requests.get(request_id)
        if request is None:
            raise ApprovalError(f"unknown approval request {request_id!r}")
        if request.status in {ApprovalStatus.APPROVED, ApprovalStatus.AUTO_APPROVED}:
            assert request.token is not None
            return request.token
        if request.status is ApprovalStatus.DENIED:
            raise ApprovalError(f"request {request_id!r} was already denied")
        self._grant(request, operator=operator, status=ApprovalStatus.APPROVED)
        assert request.token is not None
        return request.token

    def deny(
        self,
        request_id: str,
        *,
        operator: str = "operator",
        reason: str = "رفض القائد",
    ) -> None:
        """Commander refuses a pending request."""
        request = self._requests.get(request_id)
        if request is None:
            raise ApprovalError(f"unknown approval request {request_id!r}")
        if request.status is not ApprovalStatus.PENDING:
            raise ApprovalError(
                f"request {request_id!r} is already {request.status.value}"
            )
        request.status = ApprovalStatus.DENIED
        request.operator = operator
        request.reason = reason
        request.decided_mono = self._clock.now_mono()

    # ------------------------------------------------------------------
    # Tokens
    # ------------------------------------------------------------------
    def verify(
        self,
        token: str | None,
        command: FlightCommand,
        *,
        now_mono: float | None = None,
    ) -> str | None:
        """Return ``None`` for a valid token, otherwise the rejection reason."""
        if token is None:
            return "approval token is missing"
        if token not in self._issued:
            return "approval token was not issued by this gate"
        now = self._clock.now_mono() if now_mono is None else now_mono
        return self._tokens.verify(token, command, now)

    def verify_for(
        self,
        token: str | None,
        *,
        command_id: str,
        drone_id: str,
        action: str,
        mission_id: str | None = None,
        now_mono: float | None = None,
    ) -> str | None:
        """Convenience wrapper building the bound ``FlightCommand``."""
        command = FlightCommand(
            command_id=command_id,
            drone_id=drone_id,
            action=_hal_action(action),
            issued_ts_mono=0.0,
            ttl_s=3600.0,
            mission_id=self.plan.mission_id if mission_id is None else mission_id,
        )
        return self.verify(token, command, now_mono=now_mono)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _new_request(
        self,
        *,
        command_id: str,
        drone_id: str,
        action: str,
        target_enu: tuple[float, float, float] | None,
    ) -> ApprovalRequest:
        self._counter += 1
        request = ApprovalRequest(
            request_id=f"APR-{self._counter:04d}",
            mission_id=self.plan.mission_id,
            command_id=command_id,
            drone_id=drone_id,
            action=action,
            target_enu=target_enu,
            status=ApprovalStatus.PENDING,
            created_mono=self._clock.now_mono(),
        )
        self._requests[request.request_id] = request
        self._by_command[command_id] = request
        return request

    def _grant(
        self,
        request: ApprovalRequest,
        *,
        operator: str,
        status: ApprovalStatus,
    ) -> None:
        now = self._clock.now_mono()
        request.token = self._tokens.issue(
            command_id=request.command_id,
            drone_id=request.drone_id,
            action=_hal_action(request.action),
            mission_id=self.plan.mission_id,
            now_mono=now,
        )
        self._issued.add(request.token)
        request.status = status
        request.operator = operator
        request.decided_mono = now


@dataclass(frozen=True, slots=True)
class ApprovalAudit:
    """Compact audit view used by tests and the report writer."""

    request_id: str
    command_id: str
    drone_id: str
    action: str
    status: ApprovalStatus
    operator: str | None
    reason: str | None
    decided_mono: float | None
    extra: tuple[tuple[str, Any], ...] = field(default_factory=tuple)

    @classmethod
    def from_request(cls, request: ApprovalRequest) -> ApprovalAudit:
        """Build an audit record without exposing the token."""
        return cls(
            request_id=request.request_id,
            command_id=request.command_id,
            drone_id=request.drone_id,
            action=request.action,
            status=request.status,
            operator=request.operator,
            reason=request.reason,
            decided_mono=request.decided_mono,
        )
