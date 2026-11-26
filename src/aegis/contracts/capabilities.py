"""Hardware capability contracts (the honest HAL description)."""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from .base import Frozen

__all__ = [
    "CameraSpec",
    "Capabilities",
    "EnergySpec",
    "PositionSource",
]


class PositionSource(StrEnum):
    """Where the platform gets its position from."""

    NONE = "none"
    GPS = "gps"
    VIO = "vio"
    SIM_TRUTH = "sim_truth"


class CameraSpec(Frozen):
    """Geometric camera description used by geolocation and coverage planning."""

    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: float = Field(gt=0.0)
    hfov_deg: float = Field(gt=0.0, lt=180.0)
    tilt_down_deg: float = Field(ge=0.0, le=90.0)
    intrinsics_file: str | None = None


class EnergySpec(Frozen):
    """Battery, power and thrust parameters for the energy model.

    Values are initial estimates until measured on the real platform; the
    fields are kept explicit so measurements can replace them without code
    changes.
    """

    e_cap_wh: float = Field(gt=0.0)
    soh: float = Field(default=1.0, ge=0.0, le=1.0)
    p_hover_w: float = Field(gt=0.0)
    p_cruise_w: float = Field(gt=0.0)
    v_cruise_ms: float = Field(gt=0.0)
    mass_empty_kg: float = Field(gt=0.0)
    mass_payload_kg: float = Field(default=0.0, ge=0.0)
    thrust_max_n: float = Field(gt=0.0)
    eta_prop: float = Field(default=0.6, gt=0.0, le=1.0)


class Capabilities(Frozen):
    """Declared capabilities of one platform.

    ``supports`` is the closed vocabulary of operations the adapter accepts;
    asking for anything else must raise ``UnsupportedCapability``.  The
    validators enforce hardware honesty (for example, a tow hook without a
    payload release is rejected).
    """

    position_source: PositionSource
    has_gps: bool
    has_baro: bool
    has_optical_flow: bool
    has_tof: bool
    has_imu: bool
    camera: CameraSpec | None
    has_payload_drop: bool = False
    has_tow_hook: bool = False
    supports: frozenset[str]
    max_speed_ms: float = Field(gt=0.0)
    energy: EnergySpec | None = None

    @model_validator(mode="after")
    def _validate_consistency(self) -> Self:
        if self.has_tow_hook and not self.has_payload_drop:
            raise ValueError("has_tow_hook requires has_payload_drop")
        if self.position_source is PositionSource.NONE and self.has_gps:
            raise ValueError("position_source='none' is incompatible with has_gps=True")
        if self.position_source is PositionSource.GPS and not self.has_gps:
            raise ValueError("position_source='gps' requires has_gps=True")
        if any(not capability.strip() for capability in self.supports):
            raise ValueError("supports cannot contain empty capability names")
        return self
