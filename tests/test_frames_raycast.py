"""Task 3.1 — golden frame/ray-casting tests T-G1 … T-G6 and T-F1 (§3.6).

The six golden cases pin the *exact* conventions of §3:

- **T-G1** nadir camera, level drone, centre pixel → target below the drone.
- **T-G2** nadir, yaw = 0 (nose East): image-right maps to South (N smaller).
- **T-G3** nadir, yaw = 90° (nose North): image-right maps to East (E larger).
- **T-G4** forward oblique 45°, 10 m altitude, centre pixel → 10 m East.
- **T-G5** a ray on the horizon is rejected with ``None``.
- **T-G6** 1000 random poses: pixel → ENU → pixel → ENU agrees to < 1e-6
  and every hit keeps ``Z_W = z_ground`` (Hypothesis property test).
- **T-F1** NED→ENU→NED is the identity for positions and attitudes, and a
  takeoff increases ``U`` in ENU (i.e. ``down`` decreases in NED).

A few supporting tests cover the quaternion/Euler/calibration helpers that the
golden cases rely on.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aegis.perception import (
    R_FLU_OPT,
    CameraCalibration,
    Euler,
    Quaternion,
    enu2geodetic,
    enu_to_ned,
    enu_to_pixel,
    geodetic2enu,
    load_camera_calibration,
    ned_to_enu,
    pixel_to_enu,
    quat_enu_flu_to_ned_frd,
    quat_ned_frd_to_enu_flu,
    quat_wb_from_euler,
    rot_y,
    rotation_zyx,
)

K = np.array(
    [
        [420.0, 0.0, 320.0],
        [0.0, 420.0, 240.0],
        [0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)
DIST = np.zeros(5, dtype=np.float64)
CENTER = (320.0, 240.0)
GROUND_Z = 0.0
LEVEL = rotation_zyx(0.0, 0.0, 0.0)


# ----------------------------------------------------------------------
# T-G1 — nadir, level, centre pixel
# ----------------------------------------------------------------------
def test_tg1_nadir_centre_pixel_hits_below_the_drone() -> None:
    drone = (100.0, 200.0, 15.0)
    hit = pixel_to_enu(
        *CENTER, K, DIST, LEVEL, math.radians(90.0), drone, ground_z=GROUND_Z
    )
    assert hit is not None
    assert hit.pos_enu[0] == pytest.approx(drone[0], abs=1e-9)
    assert hit.pos_enu[1] == pytest.approx(drone[1], abs=1e-9)
    assert hit.pos_enu[2] == GROUND_Z
    assert hit.t == pytest.approx(drone[2], abs=1e-9)


# ----------------------------------------------------------------------
# T-G2 — nadir, yaw 0 (East): image-right = South
# ----------------------------------------------------------------------
def test_tg2_nadir_yaw_east_right_pixel_maps_south() -> None:
    drone = (0.0, 0.0, 10.0)
    right = pixel_to_enu(
        400.0, 240.0, K, DIST, rotation_zyx(0.0, 0.0, 0.0), math.radians(90.0), drone
    )
    assert right is not None
    # Image right is body -Y, i.e. South when the nose points East.
    assert right.pos_enu[1] < drone[1] - 1.0
    assert right.pos_enu[0] == pytest.approx(drone[0], abs=1e-9)


# ----------------------------------------------------------------------
# T-G3 — nadir, yaw 90° (North): image-right = East
# ----------------------------------------------------------------------
def test_tg3_nadir_yaw_north_right_pixel_maps_east() -> None:
    drone = (0.0, 0.0, 10.0)
    right = pixel_to_enu(
        400.0,
        240.0,
        K,
        DIST,
        rotation_zyx(math.radians(90.0), 0.0, 0.0),
        math.radians(90.0),
        drone,
    )
    assert right is not None
    # Image right is body -Y, i.e. East when the nose points North.
    assert right.pos_enu[0] > drone[0] + 1.0
    assert right.pos_enu[1] == pytest.approx(drone[1], abs=1e-9)


# ----------------------------------------------------------------------
# T-G4 — forward oblique 45°, 10 m altitude, centre pixel
# ----------------------------------------------------------------------
def test_tg4_oblique_45_centre_pixel_is_ten_metres_east() -> None:
    drone = (0.0, 0.0, 10.0)
    hit = pixel_to_enu(
        *CENTER, K, DIST, LEVEL, math.radians(45.0), drone, ground_z=GROUND_Z
    )
    assert hit is not None
    assert hit.pos_enu[0] == pytest.approx(10.0, abs=1e-9)
    assert hit.pos_enu[1] == pytest.approx(0.0, abs=1e-9)
    assert hit.pos_enu[2] == GROUND_Z
    assert hit.t == pytest.approx(10.0 * math.sqrt(2.0), abs=1e-9)


# ----------------------------------------------------------------------
# T-G5 — horizon ray is rejected
# ----------------------------------------------------------------------
def test_tg5_horizon_ray_is_rejected() -> None:
    # tilt = 0: the optical axis is horizontal, so the centre pixel is sky.
    assert (
        pixel_to_enu(*CENTER, K, DIST, LEVEL, 0.0, (0.0, 0.0, 10.0), ground_z=GROUND_Z)
        is None
    )
    # A pixel above the horizon of a shallow 20° camera is rejected as well.
    assert (
        pixel_to_enu(
            320.0, 0.0, K, DIST, LEVEL, math.radians(20.0), (0.0, 0.0, 10.0)
        )
        is None
    )


# ----------------------------------------------------------------------
# T-G6 — 1000 random poses round-trip to < 1e-6
# ----------------------------------------------------------------------
@settings(max_examples=1000, deadline=None)
@given(
    e=st.floats(-500.0, 500.0),
    n=st.floats(-500.0, 500.0),
    altitude=st.floats(5.0, 120.0),
    yaw=st.floats(-math.pi, math.pi),
    pitch=st.floats(math.radians(-20.0), math.radians(20.0)),
    roll=st.floats(math.radians(-20.0), math.radians(20.0)),
    tilt=st.floats(math.radians(20.0), math.radians(89.0)),
    u=st.floats(20.0, 620.0),
    v=st.floats(20.0, 460.0),
    ground_z=st.floats(-5.0, 5.0),
)
def test_tg6_pixel_enu_pixel_round_trip(
    e: float,
    n: float,
    altitude: float,
    yaw: float,
    pitch: float,
    roll: float,
    tilt: float,
    u: float,
    v: float,
    ground_z: float,
) -> None:
    drone = (e, n, altitude + ground_z)
    rotation = rotation_zyx(yaw, pitch, roll)

    first = pixel_to_enu(u, v, K, DIST, rotation, tilt, drone, ground_z=ground_z)
    if first is None:
        return  # a pixel outside the downward cone is a legal rejection
    assert first.pos_enu[2] == pytest.approx(ground_z, abs=1e-12)

    uv = enu_to_pixel(first.pos_enu, K, DIST, rotation, tilt, drone, ground_z=ground_z)
    assert uv is not None
    assert uv[0] == pytest.approx(u, abs=1e-6)
    assert uv[1] == pytest.approx(v, abs=1e-6)

    second = pixel_to_enu(*uv, K, DIST, rotation, tilt, drone, ground_z=ground_z)
    assert second is not None
    assert second.pos_enu[2] == pytest.approx(ground_z, abs=1e-12)
    assert second.pos_enu[0] == pytest.approx(first.pos_enu[0], abs=1e-6)
    assert second.pos_enu[1] == pytest.approx(first.pos_enu[1], abs=1e-6)
    assert second.t == pytest.approx(first.t, abs=1e-6)


# ----------------------------------------------------------------------
# T-F1 — NED↔ENU identity and the Up axis
# ----------------------------------------------------------------------
def test_tf1_ned_enu_ned_is_the_identity() -> None:
    for position in [(0.0, 0.0, 0.0), (12.5, -4.25, 30.0), (-99.0, 7.0, -3.0)]:
        assert ned_to_enu(enu_to_ned(position)) == pytest.approx(position)

    # A non-trivial attitude survives the double conversion.
    quat = quat_wb_from_euler(
        math.radians(37.0), math.radians(-12.0), math.radians(8.0)
    )
    round_trip = quat_enu_flu_to_ned_frd(quat_ned_frd_to_enu_flu(quat))
    assert round_trip.to_matrix() == pytest.approx(quat.to_matrix(), abs=1e-12)


def test_tf1_takeoff_increases_u_and_decreases_ned_down() -> None:
    before_enu = (0.0, 0.0, 0.0)
    after_enu = (0.0, 0.0, 5.0)  # a takeoff of 5 m
    assert after_enu[2] > before_enu[2]

    before_ned = enu_to_ned(before_enu)
    after_ned = enu_to_ned(after_enu)
    assert after_ned[2] < before_ned[2]  # NED "down" becomes more negative
    assert ned_to_enu(after_ned) == pytest.approx(after_enu)


# ----------------------------------------------------------------------
# Supporting helpers
# ----------------------------------------------------------------------
def test_rotations_are_orthonormal_and_right_handed() -> None:
    for matrix in (
        rotation_zyx(0.3, -0.2, 0.1),
        rot_y(math.radians(45.0)),
        R_FLU_OPT,
    ):
        assert matrix @ matrix.T == pytest.approx(np.eye(3), abs=1e-12)
        assert np.linalg.det(matrix) == pytest.approx(1.0, abs=1e-12)


def test_pitch_positive_is_nose_down() -> None:
    # Body +X (forward) rotated by +pitch must acquire a negative Up part.
    forward = rotation_zyx(0.0, math.radians(15.0), 0.0) @ np.array([1.0, 0.0, 0.0])
    assert forward[2] < 0.0


def test_euler_quaternion_round_trip() -> None:
    euler = Euler(yaw_rad=0.7, pitch_rad=-0.3, roll_rad=0.2)
    quat = Quaternion.from_euler(euler)
    recovered = quat.to_euler()
    assert recovered.yaw_rad == pytest.approx(euler.yaw_rad, abs=1e-12)
    assert recovered.pitch_rad == pytest.approx(euler.pitch_rad, abs=1e-12)
    assert recovered.roll_rad == pytest.approx(euler.roll_rad, abs=1e-12)
    assert quat.to_matrix() == pytest.approx(euler.to_matrix(), abs=1e-12)


def test_quaternion_wire_format_is_xyzw() -> None:
    quat = Quaternion(w=1.0, x=0.0, y=0.0, z=0.0)
    assert quat.to_tuple() == (0.0, 0.0, 0.0, 1.0)
    assert Quaternion.from_tuple((0.0, 0.0, 0.0, 1.0)).to_matrix() == pytest.approx(
        np.eye(3)
    )


def test_quaternion_slerp_endpoints_and_midpoint() -> None:
    identity = Quaternion()
    turn = quat_wb_from_euler(math.radians(90.0), 0.0, 0.0)
    assert identity.slerp(turn, 0.0).to_matrix() == pytest.approx(np.eye(3), abs=1e-12)
    assert identity.slerp(turn, 1.0).to_matrix() == pytest.approx(
        turn.to_matrix(), abs=1e-12
    )
    halfway = identity.slerp(turn, 0.5).to_euler()
    assert halfway.yaw_rad == pytest.approx(math.radians(45.0), abs=1e-12)


def test_camera_calibration_loads_the_sim_profile() -> None:
    calibration = load_camera_calibration(Path("config/cam_sim_scout.yaml"))
    assert isinstance(calibration, CameraCalibration)
    assert (calibration.width, calibration.height) == (640, 480)
    assert calibration.center == (320.0, 240.0)
    assert calibration.focal_px == 420.0
    assert pytest.approx(K) == calibration.K
    assert calibration.dist == pytest.approx(DIST)


def test_geodetic_enu_round_trip() -> None:
    lat0, lon0, alt0 = 24.4539, 54.3773, 5.0  # Abu Dhabi
    lat, lon, alt = 24.4600, 54.3900, 42.0
    east, north, up = geodetic2enu(lat, lon, alt, lat0=lat0, lon0=lon0, alt0_m=alt0)
    back = enu2geodetic(east, north, up, lat0=lat0, lon0=lon0, alt0_m=alt0)
    assert back == pytest.approx((lat, lon, alt), abs=1e-9)


def test_sigma_grows_with_obliquity_and_range() -> None:
    drone = (0.0, 0.0, 10.0)
    nadir = pixel_to_enu(*CENTER, K, DIST, LEVEL, math.radians(90.0), drone)
    oblique = pixel_to_enu(*CENTER, K, DIST, LEVEL, math.radians(45.0), drone)
    assert nadir is not None and oblique is not None
    # Nadir: only the position and attitude terms contribute.
    assert nadir.sigma_m == pytest.approx(
        math.hypot(0.5, nadir.t * math.radians(0.5)), abs=1e-9
    )
    # Oblique rays are longer and more sensitive to altitude error.
    assert oblique.sigma_m > nadir.sigma_m
