"""Perception contracts: raw pixel detections and fused target estimates."""

from __future__ import annotations

from typing import Self

from pydantic import Field, model_validator

from .base import Frozen
from .geometry import Vec3

__all__ = ["Detection", "TargetEstimate"]


class Detection(Frozen):
    """A raw detector output in image pixels (decision D-11).

    The simulator and every detector emit pixels, never world coordinates;
    geolocation is the exclusive responsibility of the perception layer.
    """

    drone_id: str = Field(min_length=1)
    frame_ts: float = Field(ge=0.0)
    cls: str = Field(min_length=1)
    conf: float = Field(ge=0.0, le=1.0)
    bbox_xyxy: tuple[float, float, float, float]
    track_id: int | None = Field(default=None, ge=0)
    uv: tuple[float, float]

    @model_validator(mode="after")
    def _validate_bbox(self) -> Self:
        x1, y1, x2, y2 = self.bbox_xyxy
        if x2 < x1 or y2 < y1:
            raise ValueError("bbox_xyxy must satisfy x1 <= x2 and y1 <= y2")
        return self


class TargetEstimate(Frozen):
    """A geolocated, tracked target after fusion across frames/drones.

    ``sigma_m`` is the 95% horizontal uncertainty radius and ``vel_enu``
    carries the swimmer drift estimate used by the rescue feasibility
    calculations.
    """

    target_id: str = Field(min_length=1)
    cls: str = Field(min_length=1)
    pos_enu: Vec3
    vel_enu: Vec3 | None
    sigma_m: float = Field(ge=0.0)
    hits: int = Field(ge=0)
    window: int = Field(ge=1)
    confirmed: bool
    last_seen: float = Field(ge=0.0)
    reporters: list[str] = Field(min_length=1)
    snapshot_path: str | None = None

    @model_validator(mode="after")
    def _validate_hits(self) -> Self:
        if self.hits > self.window:
            raise ValueError("hits cannot exceed window")
        return self
