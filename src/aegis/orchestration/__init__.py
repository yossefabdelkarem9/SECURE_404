"""AEGIS Swarm C2 — orchestration layer."""

from __future__ import annotations

from .fleet_gateway import (
    DEFAULT_ACK_ATTEMPTS,
    CommandFailedError,
    CommandOutcome,
    CommandTimeoutError,
    CommandVetoedError,
    FleetGateway,
    GatewayError,
    SnapshotProvider,
)
from .incident_manager import (
    ApprovalDeniedError,
    IncidentError,
    IncidentManager,
    IncidentRecord,
    TargetReport,
)
from .mission_runner import (
    MissionRunError,
    MissionRunner,
    MissionRunResult,
    ScoutAssignment,
    ScoutController,
    ScoutRunResult,
    SwarmMissionRunner,
    SwarmRunResult,
    SwarmSession,
)

__all__ = [
    "DEFAULT_ACK_ATTEMPTS",
    "ApprovalDeniedError",
    "CommandFailedError",
    "CommandOutcome",
    "CommandTimeoutError",
    "CommandVetoedError",
    "FleetGateway",
    "GatewayError",
    "IncidentError",
    "IncidentManager",
    "IncidentRecord",
    "MissionRunError",
    "MissionRunResult",
    "MissionRunner",
    "ScoutAssignment",
    "ScoutController",
    "ScoutRunResult",
    "SnapshotProvider",
    "SwarmMissionRunner",
    "SwarmRunResult",
    "SwarmSession",
    "TargetReport",
]
