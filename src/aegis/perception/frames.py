"""Coordinate frames, quaternions and the unified ray-casting equation (§3).

Everything that converts between frames lives here, so there is exactly one
implementation of each convention:

- **W (world):** local ENU — X East, Y North, Z Up.
- **B (body):** FLU — x forward, y left, z up.
- **C (camera):** OpenCV optical frame — x right, y down, z forward.

Euler angles use the ZYX order ``R_WB = Rz(yaw) · Ry(pitch) · Rx(roll)`` with
``yaw`` counter-clockwise from East (ROS REP-103), ``pitch`` positive when the
nose points **down**, and ``roll`` positive when the right side dips.  The
internal attitude representation is a unit quaternion ``W←B``; Euler is for
display only.

The NED/FRD helpers at the bottom exist *only* for the MAVLink boundary
(§3.3) and for the T-F1 acceptance test.  Domain code must never use them.

Ray casting follows §3.4 exactly::

    r_cam = K^-1 · [u, v, 1]^T                  (after undistortion)
    r_W   = R_WB · Ry(tilt_down) · R_FLU_OPT · r_cam
    reject if r_W.z > -eps
    t     = (z_ground - U_drone) / r_W.z
    P     = P_drone + t · r_W
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import cv2
import numpy as np
import numpy.typing as npt
import pymap3d

from aegis.core.yaml_io import read_yaml_mapping

__all__ = [
    "R_ENU_NED",
    "R_FLU_OPT",
    "R_FRD_FLU",
    "CameraCalibration",
    "Euler",
    "Quaternion",
    "RayHit",
    "camera_ray_world",
    "enu2geodetic",
    "enu_to_ned",
    "enu_to_pixel",
    "euler_from_quat_wb",
    "geodetic2enu",
    "horizontal_sigma_m",
    "load_camera_calibration",
    "ned_to_enu",
    "pixel_to_enu",
    "quat_enu_flu_to_ned_frd",
    "quat_ned_frd_to_enu_flu",
    "quat_wb_from_euler",
    "rot_x",
    "rot_y",
    "rot_z",
    "rotation_zyx",
]

Matrix3 = npt.NDArray[np.float64]
Vector3 = npt.NDArray[np.float64]

R_FLU_OPT: Matrix3 = np.array(
    [[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]],
    dtype=np.float64,
)
"""Camera optical frame → FLU body frame (§3.4)."""

R_ENU_NED: Matrix3 = np.array(
    [[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]],
    dtype=np.float64,
)
"""NED → ENU rotation (MAVLink boundary only, §3.3)."""

R_FRD_FLU: Matrix3 = np.diag(np.array([1.0, -1.0, -1.0], dtype=np.float64))
"""FRD → FLU rotation (MAVLink boundary only, §3.3)."""

DEFAULT_SIGMA_POS_M = 0.5
"""Placeholder position error until TB.1/TB.3 calibration (§3.5)."""

DEFAULT_SIGMA_ALT_M = 0.5
"""Placeholder altitude error until TB.1/TB.3 calibration (§3.5)."""

DEFAULT_SIGMA_ANGLE_RAD = math.radians(0.5)
"""Placeholder attitude error until TB.1/TB.3 calibration (§3.5)."""


# ----------------------------------------------------------------------
# Elementary rotations
# ----------------------------------------------------------------------
def rot_x(angle_rad: float) -> Matrix3:
    """Right-handed rotation about +X (forward in FLU)."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    return np.array(
        [[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]],
        dtype=np.float64,
    )


def rot_y(angle_rad: float) -> Matrix3:
    """Right-handed rotation about +Y (left in FLU); positive = nose down."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    return np.array(
        [[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]],
        dtype=np.float64,
    )


def rot_z(angle_rad: float) -> Matrix3:
    """Right-handed rotation about +Z (up in ENU); positive = CCW from East."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    return np.array(
        [[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def rotation_zyx(yaw_rad: float, pitch_rad: float, roll_rad: float) -> Matrix3:
    """``R_WB = Rz(yaw) · Ry(pitch) · Rx(roll)`` (§3.2)."""
    return rot_z(yaw_rad) @ rot_y(pitch_rad) @ rot_x(roll_rad)


# ----------------------------------------------------------------------
# Euler <-> matrix
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Euler:
    """Display-only ZYX Euler angles in radians."""

    yaw_rad: float = 0.0
    pitch_rad: float = 0.0
    roll_rad: float = 0.0

    def to_matrix(self) -> Matrix3:
        """Body→world rotation matrix."""
        return rotation_zyx(self.yaw_rad, self.pitch_rad, self.roll_rad)

    @classmethod
    def from_matrix(cls, matrix: Matrix3) -> Self:
        """Extract ZYX Euler angles from a rotation matrix."""
        m = np.asarray(matrix, dtype=np.float64)
        pitch = math.asin(max(-1.0, min(1.0, -float(m[2, 0]))))
        if abs(math.cos(pitch)) < 1e-12:  # gimbal lock: choose roll = 0
            yaw = math.atan2(-float(m[0, 1]), float(m[1, 1]))
            roll = 0.0
        else:
            yaw = math.atan2(float(m[1, 0]), float(m[0, 0]))
            roll = math.atan2(float(m[2, 1]), float(m[2, 2]))
        return cls(yaw_rad=yaw, pitch_rad=pitch, roll_rad=roll)


# ----------------------------------------------------------------------
# Quaternion (scalar-first internally, (x, y, z, w) on the wire)
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Quaternion:
    """Unit quaternion ``W←B`` with scalar-first storage."""

    w: float = 1.0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def __post_init__(self) -> None:
        norm = math.sqrt(self.w**2 + self.x**2 + self.y**2 + self.z**2)
        if norm < 1e-12:
            raise ValueError("quaternion must be non-zero")
        if not math.isclose(norm, 1.0, rel_tol=0.0, abs_tol=1e-9):
            object.__setattr__(self, "w", self.w / norm)
            object.__setattr__(self, "x", self.x / norm)
            object.__setattr__(self, "y", self.y / norm)
            object.__setattr__(self, "z", self.z / norm)

    # -- wire format ---------------------------------------------------
    @classmethod
    def from_tuple(cls, values: tuple[float, float, float, float]) -> Self:
        """Build from ``(x, y, z, w)`` (the ``Telemetry.quat_wb`` layout)."""
        x, y, z, w = values
        return cls(w=w, x=x, y=y, z=z)

    def to_tuple(self) -> tuple[float, float, float, float]:
        """Return ``(x, y, z, w)`` for contracts and telemetry."""
        return (self.x, self.y, self.z, self.w)

    # -- constructors --------------------------------------------------
    @classmethod
    def from_euler(cls, euler: Euler) -> Self:
        """Build from ZYX Euler angles."""
        return cls.from_matrix(euler.to_matrix())

    @classmethod
    def from_matrix(cls, matrix: Matrix3) -> Self:
        """Convert a rotation matrix to a canonical quaternion (``w >= 0``)."""
        m = np.asarray(matrix, dtype=np.float64)
        trace = float(np.trace(m))
        if trace > 0.0:
            s = math.sqrt(trace + 1.0) * 2.0
            w = 0.25 * s
            x = (float(m[2, 1]) - float(m[1, 2])) / s
            y = (float(m[0, 2]) - float(m[2, 0])) / s
            z = (float(m[1, 0]) - float(m[0, 1])) / s
        elif float(m[0, 0]) > float(m[1, 1]) and float(m[0, 0]) > float(m[2, 2]):
            s = math.sqrt(1.0 + float(m[0, 0]) - float(m[1, 1]) - float(m[2, 2])) * 2.0
            w = (float(m[2, 1]) - float(m[1, 2])) / s
            x = 0.25 * s
            y = (float(m[0, 1]) + float(m[1, 0])) / s
            z = (float(m[0, 2]) + float(m[2, 0])) / s
        elif float(m[1, 1]) > float(m[2, 2]):
            s = math.sqrt(1.0 + float(m[1, 1]) - float(m[0, 0]) - float(m[2, 2])) * 2.0
            w = (float(m[0, 2]) - float(m[2, 0])) / s
            x = (float(m[0, 1]) + float(m[1, 0])) / s
            y = 0.25 * s
            z = (float(m[1, 2]) + float(m[2, 1])) / s
        else:
            s = math.sqrt(1.0 + float(m[2, 2]) - float(m[0, 0]) - float(m[1, 1])) * 2.0
            w = (float(m[1, 0]) - float(m[0, 1])) / s
            x = (float(m[0, 2]) + float(m[2, 0])) / s
            y = (float(m[1, 2]) + float(m[2, 1])) / s
            z = 0.25 * s
        quat = cls(w=w, x=x, y=y, z=z)
        return quat.canonical()

    # -- conversions ---------------------------------------------------
    def to_matrix(self) -> Matrix3:
        """Rotation matrix ``W←B``."""
        w, x, y, z = self.w, self.x, self.y, self.z
        return np.array(
            [
                [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - w * z), 2.0 * (x * z + w * y)],
                [2.0 * (x * y + w * z), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - w * x)],
                [2.0 * (x * z - w * y), 2.0 * (y * z + w * x), 1.0 - 2.0 * (x * x + y * y)],
            ],
            dtype=np.float64,
        )

    def to_euler(self) -> Euler:
        """Extract ZYX Euler angles for display."""
        return Euler.from_matrix(self.to_matrix())

    def canonical(self) -> Self:
        """Return the equivalent quaternion with ``w >= 0``."""
        if self.w < 0.0:
            return type(self)(w=-self.w, x=-self.x, y=-self.y, z=-self.z)
        return self

    def conjugate(self) -> Self:
        """Inverse rotation (unit quaternion)."""
        return type(self)(w=self.w, x=-self.x, y=-self.y, z=-self.z)

    def normalized(self) -> Self:
        """Re-normalize (the constructor already does this)."""
        return type(self)(w=self.w, x=self.x, y=self.y, z=self.z)

    def __mul__(self, other: Quaternion) -> Quaternion:
        """Hamilton product: rotate by ``other`` then by ``self``."""
        w1, x1, y1, z1 = self.w, self.x, self.y, self.z
        w2, x2, y2, z2 = other.w, other.x, other.y, other.z
        return Quaternion(
            w=w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            x=w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            y=w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            z=w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        )

    def slerp(self, other: Quaternion, t: float) -> Quaternion:
        """Spherical linear interpolation, shortest path."""
        if not 0.0 <= t <= 1.0:
            raise ValueError("t must be in [0, 1]")
        dot = self.w * other.w + self.x * other.x + self.y * other.y + self.z * other.z
        target = other
        if dot < 0.0:
            target = Quaternion(w=-other.w, x=-other.x, y=-other.y, z=-other.z)
            dot = -dot
        if dot > 0.9995:
            return Quaternion(
                w=self.w + t * (target.w - self.w),
                x=self.x + t * (target.x - self.x),
                y=self.y + t * (target.y - self.y),
                z=self.z + t * (target.z - self.z),
            )
        theta = math.acos(max(-1.0, min(1.0, dot)))
        sin_theta = math.sin(theta)
        a = math.sin((1.0 - t) * theta) / sin_theta
        b = math.sin(t * theta) / sin_theta
        return Quaternion(
            w=a * self.w + b * target.w,
            x=a * self.x + b * target.x,
            y=a * self.y + b * target.y,
            z=a * self.z + b * target.z,
        )


def quat_wb_from_euler(
    yaw_rad: float,
    pitch_rad: float,
    roll_rad: float,
) -> Quaternion:
    """Convenience wrapper for the ZYX Euler convention."""
    return Quaternion.from_euler(Euler(yaw_rad, pitch_rad, roll_rad))


def euler_from_quat_wb(quat: Quaternion) -> Euler:
    """Convenience wrapper for display Euler angles."""
    return quat.to_euler()


# ----------------------------------------------------------------------
# Geodetic <-> local ENU (the only place pymap3d is used)
# ----------------------------------------------------------------------
def geodetic2enu(
    lat: float,
    lon: float,
    alt_m: float,
    *,
    lat0: float,
    lon0: float,
    alt0_m: float,
) -> tuple[float, float, float]:
    """WGS84 geodetic → local ENU metres relative to ``(lat0, lon0, alt0)``."""
    east, north, up = pymap3d.geodetic2enu(
        lat, lon, alt_m, lat0, lon0, alt0_m, deg=True
    )
    return (float(east), float(north), float(up))


def enu2geodetic(
    east: float,
    north: float,
    up: float,
    *,
    lat0: float,
    lon0: float,
    alt0_m: float,
) -> tuple[float, float, float]:
    """Local ENU metres → WGS84 ``(lat, lon, alt)``."""
    lat, lon, alt = pymap3d.enu2geodetic(
        east, north, up, lat0, lon0, alt0_m, deg=True
    )
    return (float(lat), float(lon), float(alt))


# ----------------------------------------------------------------------
# MAVLink boundary helpers (NED/FRD); domain code must not call these
# ----------------------------------------------------------------------
def ned_to_enu(position: Sequence[float]) -> tuple[float, float, float]:
    """NED → ENU position (§3.3).  MAVLink boundary only."""
    north, east, down = position
    return (float(east), float(north), -float(down))


def enu_to_ned(position: Sequence[float]) -> tuple[float, float, float]:
    """ENU → NED position (§3.3).  MAVLink boundary only."""
    east, north, up = position
    return (float(north), float(east), -float(up))


def quat_ned_frd_to_enu_flu(quat: Quaternion) -> Quaternion:
    """Convert a ``NED←FRD`` attitude to ``ENU←FLU``.  MAVLink boundary only."""
    matrix = R_ENU_NED @ quat.to_matrix() @ R_FRD_FLU
    return Quaternion.from_matrix(matrix)


def quat_enu_flu_to_ned_frd(quat: Quaternion) -> Quaternion:
    """Convert an ``ENU←FLU`` attitude to ``NED←FRD``.  MAVLink boundary only."""
    matrix = R_ENU_NED.T @ quat.to_matrix() @ R_FRD_FLU.T
    return Quaternion.from_matrix(matrix)


# ----------------------------------------------------------------------
# Camera calibration
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True, eq=False)
class CameraCalibration:
    """Pinhole intrinsics and distortion for one camera."""

    width: int
    height: int
    K: Matrix3
    dist: Vector3

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("camera width/height must be positive")
        if self.K.shape != (3, 3):
            raise ValueError("K must be 3x3")

    @property
    def center(self) -> tuple[float, float]:
        """Principal point ``(u0, v0)``."""
        return (float(self.K[0, 2]), float(self.K[1, 2]))

    @property
    def focal_px(self) -> float:
        """Horizontal focal length ``fx`` in pixels."""
        return float(self.K[0, 0])

    @classmethod
    def from_yaml(cls, path: str | Path) -> Self:
        """Load ``config/cam_*.yaml`` (a ``camera:`` mapping)."""
        root = read_yaml_mapping(path)
        camera = root.get("camera")
        if not isinstance(camera, dict):
            raise ValueError(f"{path}: missing 'camera' mapping")
        width = int(camera.get("width", 0))
        height = int(camera.get("height", 0))
        raw_k = camera.get("K")
        if not isinstance(raw_k, list) or len(raw_k) != 3:
            raise ValueError(f"{path}: K must be a 3x3 list")
        matrix = np.array(raw_k, dtype=np.float64)
        raw_dist = camera.get("distortion", [0.0, 0.0, 0.0, 0.0, 0.0])
        if not isinstance(raw_dist, list):
            raise ValueError(f"{path}: distortion must be a list")
        return cls(
            width=width,
            height=height,
            K=matrix,
            dist=np.array(raw_dist, dtype=np.float64),
        )


def load_camera_calibration(path: str | Path) -> CameraCalibration:
    """Functional wrapper around :meth:`CameraCalibration.from_yaml`."""
    return CameraCalibration.from_yaml(path)


# ----------------------------------------------------------------------
# Ray casting (§3.4) and uncertainty (§3.5)
# ----------------------------------------------------------------------
def camera_ray_world(
    u: float,
    v: float,
    K: Matrix3,  # noqa: N803 - spec §3.4 name
    dist: npt.ArrayLike,
    R_wb: Matrix3,  # noqa: N803 - spec §3.4 name
    tilt_down_rad: float,
) -> Vector3:
    """Unproject a pixel to a **unit** world ray (downward when valid)."""
    normalized = cv2.undistortPoints(
        np.array([[[u, v]]], dtype=np.float64), K, np.asarray(dist, dtype=np.float64)
    )
    x = float(normalized[0, 0, 0])
    y = float(normalized[0, 0, 1])
    ray_cam = np.array([x, y, 1.0], dtype=np.float64)
    ray_cam /= np.linalg.norm(ray_cam)
    ray_world: Vector3 = R_wb @ rot_y(tilt_down_rad) @ R_FLU_OPT @ ray_cam
    return ray_world / np.linalg.norm(ray_world)


def horizontal_sigma_m(
    *,
    t: float,
    ray_world: Vector3,
    sigma_p_m: float = DEFAULT_SIGMA_POS_M,
    sigma_h_m: float = DEFAULT_SIGMA_ALT_M,
    sigma_ang_rad: float = DEFAULT_SIGMA_ANGLE_RAD,
) -> float:
    """Horizontal 1-sigma radius from §3.5.

    ``sigma = sqrt(s_p^2 + (s_h·tan(rho))^2 + (t·s_ang)^2)`` where ``rho`` is
    the angle between the ray and the vertical (nadir).
    """
    down = float(-ray_world[2])
    if down <= 0.0:
        return math.inf
    rho = math.acos(max(-1.0, min(1.0, down)))
    return math.sqrt(
        sigma_p_m**2
        + (sigma_h_m * math.tan(rho)) ** 2
        + (t * sigma_ang_rad) ** 2
    )


@dataclass(frozen=True, slots=True)
class RayHit:
    """Ground intersection of one pixel ray."""

    pos_enu: tuple[float, float, float]
    t: float
    sigma_m: float


def pixel_to_enu(
    u: float,
    v: float,
    K: Matrix3,  # noqa: N803 - spec §3.4 name
    dist: npt.ArrayLike,
    R_wb: Matrix3,  # noqa: N803 - spec §3.4 name
    tilt_down_rad: float,
    p_drone_enu: Sequence[float],
    ground_z: float = 0.0,
    eps: float = 0.05,
    *,
    sigma_p_m: float = DEFAULT_SIGMA_POS_M,
    sigma_h_m: float = DEFAULT_SIGMA_ALT_M,
    sigma_ang_rad: float = DEFAULT_SIGMA_ANGLE_RAD,
) -> RayHit | None:
    """Intersect a pixel ray with the horizontal plane ``ground_z`` (§3.4).

    Returns ``None`` when the ray does not point downward (horizon or sky).
    """
    ray_world = camera_ray_world(u, v, K, dist, R_wb, tilt_down_rad)
    if float(ray_world[2]) > -eps:
        return None
    drone = np.asarray(p_drone_enu, dtype=np.float64)
    t = (ground_z - float(drone[2])) / float(ray_world[2])
    if t <= 0.0:
        return None
    hit = drone + t * ray_world
    return RayHit(
        pos_enu=(float(hit[0]), float(hit[1]), float(ground_z)),
        t=float(t),
        sigma_m=horizontal_sigma_m(
            t=float(t),
            ray_world=ray_world,
            sigma_p_m=sigma_p_m,
            sigma_h_m=sigma_h_m,
            sigma_ang_rad=sigma_ang_rad,
        ),
    )


def enu_to_pixel(
    point_enu: Sequence[float],
    K: Matrix3,  # noqa: N803 - spec §3.4 name
    dist: npt.ArrayLike,
    R_wb: Matrix3,  # noqa: N803 - spec §3.4 name
    tilt_down_rad: float,
    p_drone_enu: Sequence[float],
    ground_z: float = 0.0,
    eps: float = 0.05,
) -> tuple[float, float] | None:
    """Project a ground point back to a pixel (inverse of §3.4).

    This is the exact inverse for the pinhole model; distortion is applied by
    ``cv2.projectPoints`` so the forward/inverse pair stays consistent for the
    calibrated cameras.  Returns ``None`` when the point is not below the
    camera plane.
    """
    point = np.asarray(point_enu, dtype=np.float64)
    drone = np.asarray(p_drone_enu, dtype=np.float64)
    ray_world = point - drone
    norm = float(np.linalg.norm(ray_world))
    if norm < 1e-12:
        return None
    ray_world = ray_world / norm
    if float(ray_world[2]) > -eps:
        return None
    if abs(float(point[2]) - ground_z) > 1e-6:
        return None
    rotation = R_wb @ rot_y(tilt_down_rad) @ R_FLU_OPT
    ray_cam = rotation.T @ ray_world
    if float(ray_cam[2]) <= 0.0:
        return None
    object_point = np.array([[ray_cam]], dtype=np.float64)
    projected, _ = cv2.projectPoints(
        object_point,
        np.zeros((3, 1), dtype=np.float64),
        np.zeros((3, 1), dtype=np.float64),
        K,
        np.asarray(dist, dtype=np.float64),
    )
    return (float(projected[0, 0, 0]), float(projected[0, 0, 1]))
