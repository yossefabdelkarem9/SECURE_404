"""Mission state machine, event-sourced (spec §5.4 / §7.5).

``MissionFSM`` is a deterministic reducer over the event stream:

- :meth:`MissionFSM.apply` consumes one :class:`~aegis.contracts.Envelope`
  and moves the mission along the graph of §5.4;
- :meth:`MissionFSM.from_events` rebuilds the exact same state (and the exact
  same transition history) from a stored event list, which is what makes
  ``EventStore.replay()`` verifiable (§7.3);
- :meth:`MissionFSM.handle` is the async adapter used to subscribe directly
  to the event bus.

The graph is data, not ``if`` statements: ``TRANSITIONS`` is the single
source of truth, and an event that is not in the table raises
:class:`InvalidTransitionError` instead of silently corrupting the state.

Pre-approval runs
-----------------
The approval gate (Task 3) is not wired into the orchestrator yet, so the
runner announces ``RUNNING`` directly.  :meth:`advance_to` therefore walks
the canonical path ``DRAFT → VALIDATING → AWAITING_APPROVAL → APPROVED →
RUNNING`` and records every intermediate step in the history.  When the real
gate exists it will fire the same events one by one; the resulting state and
history stay comparable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from aegis.contracts import Envelope, EventType

__all__ = [
    "TRANSITIONS",
    "InvalidTransitionError",
    "MissionEvent",
    "MissionFSM",
    "MissionState",
    "MissionTransition",
]


class MissionState(StrEnum):
    """Mission states from §5.4 (plus the exit paths)."""

    DRAFT = "DRAFT"
    VALIDATING = "VALIDATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    RUNNING = "RUNNING"
    INCIDENT_ACTIVE = "INCIDENT_ACTIVE"
    COMPLETING = "COMPLETING"
    REPORTING = "REPORTING"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"


class MissionEvent(StrEnum):
    """Events that move the mission state machine."""

    VALIDATE = "VALIDATE"
    REQUEST_APPROVAL = "REQUEST_APPROVAL"
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    START = "START"
    OPEN_INCIDENT = "OPEN_INCIDENT"
    CLOSE_INCIDENT = "CLOSE_INCIDENT"
    COMPLETE = "COMPLETE"
    REPORT = "REPORT"
    CLOSE = "CLOSE"
    ABORT = "ABORT"
    FAIL = "FAIL"


class InvalidTransitionError(ValueError):
    """Raised when an event is not legal in the current state."""


@dataclass(frozen=True, slots=True)
class MissionTransition:
    """One recorded transition (immutable, comparable across replays)."""

    event: MissionEvent
    from_state: MissionState
    to_state: MissionState
    ts_mono: float | None = None


_NON_TERMINAL = (
    MissionState.DRAFT,
    MissionState.VALIDATING,
    MissionState.AWAITING_APPROVAL,
    MissionState.APPROVED,
    MissionState.RUNNING,
    MissionState.INCIDENT_ACTIVE,
    MissionState.COMPLETING,
    MissionState.REPORTING,
)

TERMINAL_STATES = frozenset(
    {
        MissionState.CLOSED,
        MissionState.REJECTED,
        MissionState.ABORTED,
        MissionState.FAILED,
    }
)

TRANSITIONS: dict[tuple[MissionState, MissionEvent], MissionState] = {
    (MissionState.DRAFT, MissionEvent.VALIDATE): MissionState.VALIDATING,
    (MissionState.VALIDATING, MissionEvent.REQUEST_APPROVAL): (
        MissionState.AWAITING_APPROVAL
    ),
    (MissionState.VALIDATING, MissionEvent.REJECT): MissionState.REJECTED,
    (MissionState.AWAITING_APPROVAL, MissionEvent.APPROVE): MissionState.APPROVED,
    (MissionState.AWAITING_APPROVAL, MissionEvent.REJECT): MissionState.REJECTED,
    (MissionState.APPROVED, MissionEvent.START): MissionState.RUNNING,
    (MissionState.RUNNING, MissionEvent.OPEN_INCIDENT): MissionState.INCIDENT_ACTIVE,
    (MissionState.INCIDENT_ACTIVE, MissionEvent.CLOSE_INCIDENT): MissionState.RUNNING,
    (MissionState.RUNNING, MissionEvent.COMPLETE): MissionState.COMPLETING,
    (MissionState.INCIDENT_ACTIVE, MissionEvent.COMPLETE): MissionState.COMPLETING,
    (MissionState.COMPLETING, MissionEvent.REPORT): MissionState.REPORTING,
    (MissionState.REPORTING, MissionEvent.CLOSE): MissionState.CLOSED,
}
"""Every legal ``(state, event) → state`` edge (§5.4)."""

for _state in _NON_TERMINAL:
    TRANSITIONS.setdefault((_state, MissionEvent.ABORT), MissionState.ABORTED)
    TRANSITIONS.setdefault((_state, MissionEvent.FAIL), MissionState.FAILED)

_MAIN_CHAIN: tuple[MissionState, ...] = (
    MissionState.DRAFT,
    MissionState.VALIDATING,
    MissionState.AWAITING_APPROVAL,
    MissionState.APPROVED,
    MissionState.RUNNING,
)
_CHAIN_EVENTS: tuple[MissionEvent, ...] = (
    MissionEvent.VALIDATE,
    MissionEvent.REQUEST_APPROVAL,
    MissionEvent.APPROVE,
    MissionEvent.START,
)

_ANNOUNCED_STATES: dict[str, MissionState] = {
    "RUNNING": MissionState.RUNNING,
    "COMPLETED": MissionState.COMPLETING,
    "INCIDENT_ACTIVE": MissionState.INCIDENT_ACTIVE,
    "CLOSED": MissionState.CLOSED,
    "REJECTED": MissionState.REJECTED,
    "ABORTED": MissionState.ABORTED,
    "FAILED": MissionState.FAILED,
}
"""Runner announcements → mission state (``COMPLETED`` means work is done)."""


class MissionFSM:
    """Deterministic mission state machine (data-driven transitions)."""

    def __init__(self, mission_id: str) -> None:
        if not mission_id:
            raise ValueError("mission_id must be non-empty")
        self.mission_id = mission_id
        self._state = MissionState.DRAFT
        self._history: list[MissionTransition] = []

    @property
    def state(self) -> MissionState:
        """Current mission state."""
        return self._state

    @property
    def history(self) -> tuple[MissionTransition, ...]:
        """Every transition applied so far, in order."""
        return tuple(self._history)

    @property
    def is_terminal(self) -> bool:
        """Whether the mission reached an exit state."""
        return self._state in TERMINAL_STATES

    def can(self, event: MissionEvent) -> bool:
        """Whether ``event`` is legal in the current state."""
        return (self._state, event) in TRANSITIONS

    def fire(
        self,
        event: MissionEvent,
        *,
        ts_mono: float | None = None,
    ) -> MissionState:
        """Apply one event or raise :class:`InvalidTransitionError`."""
        target = TRANSITIONS.get((self._state, event))
        if target is None:
            raise InvalidTransitionError(
                f"{self.mission_id}: event {event} is not allowed in {self._state}"
            )
        previous = self._state
        self._state = target
        self._history.append(
            MissionTransition(
                event=event,
                from_state=previous,
                to_state=target,
                ts_mono=ts_mono,
            )
        )
        return target

    # ------------------------------------------------------------------
    # Event-sourced entry points
    # ------------------------------------------------------------------
    def apply(self, event: Envelope) -> MissionState | None:
        """Apply one bus event; return the new state when it mattered.

        Events from another mission are ignored, so one FSM can subscribe to
        the shared ``*`` topic safely.
        """
        if event.mission_id is not None and event.mission_id != self.mission_id:
            return None

        if event.type is EventType.MISSION_STATE_CHANGED:
            announced = event.payload.get("state")
            target = (
                _ANNOUNCED_STATES.get(announced) if isinstance(announced, str) else None
            )
            if target is None:
                return None
            return self.advance_to(target, ts_mono=event.ts_mono)

        if event.type is EventType.INCIDENT_OPENED:
            return self._fire_if_legal(MissionEvent.OPEN_INCIDENT, event.ts_mono)
        if event.type is EventType.REPORT_READY:
            return self._fire_if_legal(MissionEvent.REPORT, event.ts_mono)
        return None

    async def handle(self, event: Envelope) -> None:
        """Async adapter for ``EventBus.subscribe``."""
        self.apply(event)

    def advance_to(
        self,
        target: MissionState,
        *,
        ts_mono: float | None = None,
    ) -> MissionState:
        """Move to ``target`` along the canonical path, recording each step."""
        if target is self._state:
            return self._state

        if target in _MAIN_CHAIN:
            if target is MissionState.RUNNING and self._state is MissionState.INCIDENT_ACTIVE:
                return self.fire(MissionEvent.CLOSE_INCIDENT, ts_mono=ts_mono)
            index = _MAIN_CHAIN.index(self._state) if self._state in _MAIN_CHAIN else -1
            if index < 0:
                raise InvalidTransitionError(
                    f"{self.mission_id}: cannot go back to {target} from {self._state}"
                )
            destination = _MAIN_CHAIN.index(target)
            for step in range(index, destination):
                self.fire(_CHAIN_EVENTS[step], ts_mono=ts_mono)
            return self._state

        if target is MissionState.COMPLETING:
            self.advance_to(MissionState.RUNNING, ts_mono=ts_mono)
            return self.fire(MissionEvent.COMPLETE, ts_mono=ts_mono)
        if target is MissionState.REPORTING:
            self.advance_to(MissionState.COMPLETING, ts_mono=ts_mono)
            return self.fire(MissionEvent.REPORT, ts_mono=ts_mono)
        if target is MissionState.CLOSED:
            self.advance_to(MissionState.REPORTING, ts_mono=ts_mono)
            return self.fire(MissionEvent.CLOSE, ts_mono=ts_mono)
        if target is MissionState.INCIDENT_ACTIVE:
            self.advance_to(MissionState.RUNNING, ts_mono=ts_mono)
            return self.fire(MissionEvent.OPEN_INCIDENT, ts_mono=ts_mono)
        if target is MissionState.REJECTED:
            self.advance_to(MissionState.AWAITING_APPROVAL, ts_mono=ts_mono)
            return self.fire(MissionEvent.REJECT, ts_mono=ts_mono)
        if target is MissionState.ABORTED:
            return self.fire(MissionEvent.ABORT, ts_mono=ts_mono)
        if target is MissionState.FAILED:
            return self.fire(MissionEvent.FAIL, ts_mono=ts_mono)

        raise InvalidTransitionError(f"{self.mission_id}: unreachable state {target}")

    @classmethod
    def from_events(
        cls,
        mission_id: str,
        events: Iterable[Envelope],
    ) -> Self:
        """Rebuild an FSM by replaying a stored event stream."""
        fsm = cls(mission_id)
        for event in events:
            fsm.apply(event)
        return fsm

    def _fire_if_legal(
        self,
        event: MissionEvent,
        ts_mono: float | None,
    ) -> MissionState | None:
        if not self.can(event):
            return None
        return self.fire(event, ts_mono=ts_mono)
