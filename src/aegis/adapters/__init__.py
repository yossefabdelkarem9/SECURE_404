"""AEGIS adapters layer (the HAL)."""

from __future__ import annotations

from .base_adapter import BaseDroneAdapter
from .faults import Fault, FaultInjector, FaultKind
from .sim_lite import (
    FAILSAFE_TIMEOUT_S,
    MOTION_STEP_S,
    SimDroneState,
    SimLiteAdapter,
    default_sim_capabilities,
    rescue_sim_capabilities,
)
from .sim_world import DriftingVictim, VictimState

__all__ = [
    "FAILSAFE_TIMEOUT_S",
    "MOTION_STEP_S",
    "BaseDroneAdapter",
    "DriftingVictim",
    "Fault",
    "FaultInjector",
    "FaultKind",
    "SimDroneState",
    "SimLiteAdapter",
    "VictimState",
    "default_sim_capabilities",
    "rescue_sim_capabilities",
]
