"""Visual servoing: centre a target or orbit a building (§7.13).

Two modes are supported, both as pure control laws over one image measurement:

- :attr:`ServoMode.ORBITING` — the building is ahead; the drone flies a
  counter-clockwise circle around it with ``vy = -v_orbit`` in FLU (body
  right), ``yaw_rate = v_orbit / R_est`` plus a centring correction and a
  radial ``vx`` correction from the *filtered* bounding-box height.
- :attr:`ServoMode.VISUAL_CENTERING` — yaw only.  This is the only mode the
  indoor ESP32 testbed can execute, because it has no ``velocity_body``
  capability; asking for :attr:`ServoMode.ORBITING` on such a platform raises
  :class:`~aegis.contracts.errors.UnsupportedCapability`.

Range comes from the box **height**, never its width
(``R_est = fx · H_building / h_bbox``): width changes with the aspect ratio of
the visible facade, height is proportional to range for a known building.

The module is deterministic and clock-free: callers pass ``ts`` explicitly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

from aegis.contracts import UnsupportedCapability
from aegis.perception.frames import CameraCalibration

__all__ = [
    "ServoCommand",
    "ServoConfig",
    "ServoMode",
    "VisualServo",
]


class ServoMode(StrEnum):
    """What the servo is trying to do right now."""

    ORBITING = "ORBITING"
    VISUAL_CENTERING = "VISUAL_CENTERING"
    HOVER = "HOVER"
    SEARCH = "SEARCH"


@dataclass(frozen=True, slots=True)
class ServoConfig:
    """Gains, limits and geometry for one visual-servo loop.

    ``fx_px``/``u0_px`` come from the camera intrinsics; ``h_ref_px`` is the
    desired box height for the orbit radius; ``building_height_m`` converts a
    box height back into a range.
    """

    fx_px: float
    u0_px: float
    h_ref_px: float
    kp_u: float = 0.8
    kp_r: float = 1.0
    v_orbit_ms: float = 1.5
    building_height_m: float = 20.0
    nominal_radius_m: float = 25.0
    max_vx_ms: float = 2.0
    max_vy_ms: float = 2.0
    max_yaw_rate_rps: float = 0.8
    filter_alpha: float = 0.3
    loss_timeout_s: float = 1.0
    search_yaw_rate_rps: float = 0.25
    centered_tolerance_px: float = 24.0

    def __post_init__(self) -> None:
        if self.fx_px <= 0.0:
            raise ValueError("fx_px must be positive")
        if self.h_ref_px <= 0.0:
            raise ValueError("h_ref_px must be positive")
        if self.kp_u < 0.0:
            raise ValueError("kp_u cannot be negative")
        if self.kp_r < 0.0:
            raise ValueError("kp_r cannot be negative")
        if self.v_orbit_ms <= 0.0:
            raise ValueError("v_orbit_ms must be positive")
        if self.building_height_m <= 0.0:
            raise ValueError("building_height_m must be positive")
        if self.nominal_radius_m <= 0.0:
            raise ValueError("nominal_radius_m must be positive")
        if self.max_vx_ms <= 0.0 or self.max_vy_ms <= 0.0:
            raise ValueError("velocity limits must be positive")
        if self.max_yaw_rate_rps <= 0.0:
            raise ValueError("max_yaw_rate_rps must be positive")
        if not 0.0 < self.filter_alpha <= 1.0:
            raise ValueError("filter_alpha must be in (0, 1]")
        if self.loss_timeout_s <= 0.0:
            raise ValueError("loss_timeout_s must be positive")
        if self.search_yaw_rate_rps <= 0.0:
            raise ValueError("search_yaw_rate_rps must be positive")
        if self.centered_tolerance_px <= 0.0:
            raise ValueError("centered_tolerance_px must be positive")

    @classmethod
    def from_camera(
        cls,
        camera: CameraCalibration,
        *,
        h_ref_px: float,
        kp_u: float = 0.8,
        kp_r: float = 1.0,
        v_orbit_ms: float = 1.5,
        building_height_m: float = 20.0,
        nominal_radius_m: float = 25.0,
        max_vx_ms: float = 2.0,
        max_vy_ms: float = 2.0,
        max_yaw_rate_rps: float = 0.8,
        filter_alpha: float = 0.3,
        loss_timeout_s: float = 1.0,
        search_yaw_rate_rps: float = 0.25,
        centered_tolerance_px: float = 24.0,
    ) -> ServoConfig:
        """Build a config from a loaded camera profile (``fx``/``cx``)."""
        return cls(
            fx_px=camera.focal_px,
            u0_px=camera.center[0],
            h_ref_px=h_ref_px,
            kp_u=kp_u,
            kp_r=kp_r,
            v_orbit_ms=v_orbit_ms,
            building_height_m=building_height_m,
            nominal_radius_m=nominal_radius_m,
            max_vx_ms=max_vx_ms,
            max_vy_ms=max_vy_ms,
            max_yaw_rate_rps=max_yaw_rate_rps,
            filter_alpha=filter_alpha,
            loss_timeout_s=loss_timeout_s,
            search_yaw_rate_rps=search_yaw_rate_rps,
            centered_tolerance_px=centered_tolerance_px,
        )

    @property
    def orbit_period_s(self) -> float:
        """Ideal period of a full circle at ``nominal_radius_m``."""
        return 2.0 * math.pi * self.nominal_radius_m / self.v_orbit_ms


@dataclass(frozen=True, slots=True)
class ServoCommand:
    """One servo output in FLU body axes plus a yaw rate in ENU/CCW."""

    mode: ServoMode
    ts: float
    vx_ms: float
    vy_ms: float
    vz_ms: float
    yaw_rate_rps: float
    visible: bool
    centered: bool
    e_u_rad: float
    e_r: float
    range_est_m: float
    h_bbox_px: float | None


class VisualServo:
    """A filtered proportional controller for orbit and centring modes."""

    def __init__(
        self,
        config: ServoConfig,
        *,
        drone_id: str,
        mode: ServoMode = ServoMode.ORBITING,
        supports_velocity_body: bool = True,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        if mode not in (ServoMode.ORBITING, ServoMode.VISUAL_CENTERING):
            raise ValueError("mode must be ORBITING or VISUAL_CENTERING")
        if mode is ServoMode.ORBITING and not supports_velocity_body:
            raise UnsupportedCapability(drone_id, "velocity_body")
        self.config = config
        self.drone_id = drone_id
        self.mode = mode
        self.supports_velocity_body = supports_velocity_body
        self._filtered_h: float | None = None
        self._last_seen_ts: float | None = None

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    @property
    def filtered_h_px(self) -> float | None:
        """The filtered bounding-box height, or ``None`` before the first hit."""
        return self._filtered_h

    @property
    def lost(self) -> bool:
        """True when the target has not been seen for longer than the timeout."""
        return self._last_seen_ts is None and self._filtered_h is None

    def reset(self) -> None:
        """Forget the filter and the last-seen time."""
        self._filtered_h = None
        self._last_seen_ts = None

    def range_estimate_m(self, h_bbox_px: float) -> float:
        """``R = fx · H / h`` with a nominal fallback for a degenerate box."""
        if h_bbox_px <= 0.0:
            return self.config.nominal_radius_m
        return self.config.fx_px * self.config.building_height_m / h_bbox_px

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------
    def update(
        self,
        *,
        u_px: float | None,
        h_bbox_px: float | None,
        ts: float,
        visible: bool = True,
    ) -> ServoCommand:
        """Compute one command from the current image measurement.

        ``u_px`` is the box centre column and ``h_bbox_px`` its height.  When
        the target is not visible the servo first hovers for
        ``loss_timeout_s`` and then yaw-searches; it never keeps orbiting
        blindly.
        """
        if ts < 0.0:
            raise ValueError("ts cannot be negative")
        if not visible or u_px is None or h_bbox_px is None or h_bbox_px <= 0.0:
            return self._lost_command(ts)

        self._last_seen_ts = ts
        alpha = self.config.filter_alpha
        self._filtered_h = (
            h_bbox_px
            if self._filtered_h is None
            else (1.0 - alpha) * self._filtered_h + alpha * h_bbox_px
        )
        height = self._filtered_h

        # e_u > 0 means the target is right of centre.  Positive yaw is CCW
        # (left), so the centring term carries a minus sign; §7.13 prints a
        # '+' because its e_u is defined with the opposite sign.
        e_u = (u_px - self.config.u0_px) / self.config.fx_px
        e_r = (self.config.h_ref_px - height) / self.config.h_ref_px
        range_est = self.range_estimate_m(height)
        centered = abs(u_px - self.config.u0_px) <= self.config.centered_tolerance_px

        if self.mode is ServoMode.VISUAL_CENTERING:
            vx = 0.0
            vy = 0.0
            yaw_rate = -self.config.kp_u * e_u
            mode = ServoMode.VISUAL_CENTERING
        else:
            vx = _clamp(
                self.config.kp_r * e_r,
                -self.config.max_vx_ms,
                self.config.max_vx_ms,
            )
            vy = -min(self.config.v_orbit_ms, self.config.max_vy_ms)
            yaw_rate = (
                self.config.v_orbit_ms / range_est - self.config.kp_u * e_u
            )
            mode = ServoMode.ORBITING

        return ServoCommand(
            mode=mode,
            ts=ts,
            vx_ms=vx,
            vy_ms=vy,
            vz_ms=0.0,
            yaw_rate_rps=_clamp(
                yaw_rate,
                -self.config.max_yaw_rate_rps,
                self.config.max_yaw_rate_rps,
            ),
            visible=True,
            centered=centered,
            e_u_rad=e_u,
            e_r=e_r,
            range_est_m=range_est,
            h_bbox_px=height,
        )

    def _lost_command(self, ts: float) -> ServoCommand:
        elapsed = (
            ts - self._last_seen_ts if self._last_seen_ts is not None else math.inf
        )
        searching = elapsed >= self.config.loss_timeout_s
        return ServoCommand(
            mode=ServoMode.SEARCH if searching else ServoMode.HOVER,
            ts=ts,
            vx_ms=0.0,
            vy_ms=0.0,
            vz_ms=0.0,
            yaw_rate_rps=self.config.search_yaw_rate_rps if searching else 0.0,
            visible=False,
            centered=False,
            e_u_rad=0.0,
            e_r=0.0,
            range_est_m=0.0,
            h_bbox_px=self._filtered_h,
        )


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
