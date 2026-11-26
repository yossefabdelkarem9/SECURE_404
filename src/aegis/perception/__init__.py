"""AEGIS Swarm C2 — perception layer.

The pipeline is ``Source → Detector → Geolocator → TrackManager``: sources
emit pixels with the pose at ``frame_ts``, detectors stay in pixel space, and
only :mod:`aegis.perception.frames` turns pixels into ENU.  ``TrackManager``
fuses geolocated measurements in the world frame and publishes ``TARGET_*``.
"""

from __future__ import annotations

from .detector import (
    Detector,
    UltralyticsNotInstalledError,
    YoloDetector,
    derive_drowning_person,
)
from .frames import (
    R_ENU_NED,
    R_FLU_OPT,
    R_FRD_FLU,
    CameraCalibration,
    Euler,
    Quaternion,
    RayHit,
    camera_ray_world,
    enu2geodetic,
    enu_to_ned,
    enu_to_pixel,
    euler_from_quat_wb,
    geodetic2enu,
    horizontal_sigma_m,
    load_camera_calibration,
    ned_to_enu,
    pixel_to_enu,
    quat_enu_flu_to_ned_frd,
    quat_ned_frd_to_enu_flu,
    quat_wb_from_euler,
    rot_x,
    rot_y,
    rot_z,
    rotation_zyx,
)
from .sources import (
    Frame,
    GroundTruthFovSource,
    LiveCameraSource,
    PerceptionSource,
    PoseSample,
    TelemetryWindow,
    VideoReplaySource,
    WorldTarget,
)
from .tracker import Geolocator, KalmanTrack, TrackManager, WorldMeasurement

__all__ = [
    "R_ENU_NED",
    "R_FLU_OPT",
    "R_FRD_FLU",
    "CameraCalibration",
    "Detector",
    "Euler",
    "Frame",
    "Geolocator",
    "GroundTruthFovSource",
    "KalmanTrack",
    "LiveCameraSource",
    "PerceptionSource",
    "PoseSample",
    "Quaternion",
    "RayHit",
    "TelemetryWindow",
    "TrackManager",
    "UltralyticsNotInstalledError",
    "VideoReplaySource",
    "WorldMeasurement",
    "WorldTarget",
    "YoloDetector",
    "camera_ray_world",
    "derive_drowning_person",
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
