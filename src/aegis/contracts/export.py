"""Export every contract as a standalone JSON Schema document."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from .capabilities import CameraSpec, Capabilities, EnergySpec
from .commands import Ack
from .events import Envelope
from .geometry import Vec3
from .intent import AreaRef, MissionIntent
from .payloads import (
    ApprovalDeniedPayload,
    ApprovalGrantedPayload,
    ApprovalRequestedPayload,
    CommandAckedPayload,
    CommandSentPayload,
    CoverageProgressPayload,
    DispatchGroundTeamPayload,
    DispatchProposedPayload,
    DroneStateChangedPayload,
    IncidentOpenedPayload,
    MissionStateChangedPayload,
    NoPayload,
    ReportReadyPayload,
    SafetyActionPayload,
    SafetyVetoPayload,
    TargetCandidatePayload,
)
from .perception import Detection, TargetEstimate
from .plan import (
    ConfirmPolicy,
    CoverageSpec,
    DispatchSpec,
    IncidentRule,
    MissionPlan,
    PlanArea,
    PlanConstraints,
    PlanStep,
)
from .telemetry import Telemetry

__all__ = ["CONTRACT_MODELS", "SCHEMA_DIR", "export_schemas", "main"]

CONTRACT_MODELS: tuple[type[BaseModel], ...] = (
    Vec3,
    Envelope,
    Telemetry,
    Detection,
    TargetEstimate,
    AreaRef,
    MissionIntent,
    PlanArea,
    PlanConstraints,
    CoverageSpec,
    PlanStep,
    ConfirmPolicy,
    DispatchSpec,
    IncidentRule,
    MissionPlan,
    CameraSpec,
    EnergySpec,
    Capabilities,
    Ack,
    NoPayload,
    DroneStateChangedPayload,
    TargetCandidatePayload,
    IncidentOpenedPayload,
    DispatchProposedPayload,
    ApprovalRequestedPayload,
    ApprovalGrantedPayload,
    ApprovalDeniedPayload,
    CommandSentPayload,
    CommandAckedPayload,
    SafetyVetoPayload,
    SafetyActionPayload,
    MissionStateChangedPayload,
    CoverageProgressPayload,
    ReportReadyPayload,
    DispatchGroundTeamPayload,
)
"""Every Pydantic contract that must have a JSON Schema document."""

SCHEMA_DIR = Path(__file__).resolve().parents[3] / "docs" / "schemas"
"""Default output directory: ``<project>/docs/schemas``."""


def export_schemas(output_dir: Path | None = None) -> list[Path]:
    """Write one ``<Model>.schema.json`` file per contract and return the paths."""
    target = output_dir if output_dir is not None else SCHEMA_DIR
    target.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for model in CONTRACT_MODELS:
        schema = model.model_json_schema()
        path = target / f"{model.__name__}.schema.json"
        path.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(path)
    return written


def main() -> None:
    """CLI entry point used by ``scripts/export_schemas.py``."""
    for path in export_schemas():
        print(f"wrote {path}")
