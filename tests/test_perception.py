"""Task 3.2 — perception sources, detector and tracker (§2.4, §7.11).

The three required behaviours are the headline tests:

- a drifting swimmer is tracked with a final error **< 3 m**;
- **1000 frames of false alarms never produce a confirmation**;
- **two drones** observing the same swimmer produce **one** fused track with a
  smaller uncertainty than either drone alone.

Supporting tests cover the pinhole ground-truth source, pose interpolation,
video/image replay, the MJPEG source, the YOLO wrapper's frame stride and the
behavioural ``drowning_person`` derivation, N-of-M confirmation, the SHA-256
confirmation snapshot and the ``TARGET_*`` event sequence.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, ClassVar

import cv2
import numpy as np
import pytest

from aegis.adapters import DriftingVictim
from aegis.contracts import Detection, EventType, Telemetry, Vec3
from aegis.core import InProcBus, SimClock
from aegis.perception import (
    CameraCalibration,
    Frame,
    Geolocator,
    GroundTruthFovSource,
    KalmanTrack,
    LiveCameraSource,
    PoseSample,
    Quaternion,
    TelemetryWindow,
    TrackManager,
    UltralyticsNotInstalledError,
    VideoReplaySource,
    WorldMeasurement,
    WorldTarget,
    YoloDetector,
    derive_drowning_person,
    quat_wb_from_euler,
)

K = np.array(
    [
        [420.0, 0.0, 320.0],
        [0.0, 420.0, 240.0],
        [0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)
CAMERA = CameraCalibration(width=640, height=480, K=K, dist=np.zeros(5, dtype=np.float64))
NADIR = math.radians(90.0)


def _telemetry(
    drone_id: str,
    ts: float,
    e: float,
    n: float,
    u: float = 30.0,
    yaw_rad: float = 0.0,
) -> Telemetry:
    return Telemetry(
        drone_id=drone_id,
        ts_mono=ts,
        pos_enu=Vec3(e=e, n=n, u=u),
        vel_enu=Vec3(e=0.0, n=0.0, u=0.0),
        quat_wb=quat_wb_from_euler(yaw_rad, 0.0, 0.0).to_tuple(),
        state="HOVER",
        health={},
    )


def _pose(
    e: float,
    n: float,
    u: float = 30.0,
    *,
    ts: float = 0.0,
    yaw_rad: float = 0.0,
) -> PoseSample:
    return PoseSample(
        ts_mono=ts,
        pos_enu=(e, n, u),
        quat_wb=quat_wb_from_euler(yaw_rad, 0.0, 0.0).to_tuple(),
    )


def _provider(drone_id: str, clock: SimClock, e: float, n: float, u: float = 30.0):
    def provide() -> Telemetry:
        return _telemetry(drone_id, clock.now_mono(), e, n, u)

    return provide


async def _take(source: Any, count: int) -> list[Frame]:
    frames: list[Frame] = []
    iterator = source.frames()
    try:
        async for frame in iterator:
            frames.append(frame)
            if len(frames) >= count:
                break
    finally:
        await iterator.aclose()
    return frames


# ======================================================================
# Telemetry window and pose interpolation (§3.5)
# ======================================================================
def test_telemetry_window_interpolates_position_and_attitude() -> None:
    window = TelemetryWindow()
    window.add(_telemetry("D1", 0.0, 0.0, 0.0, 10.0, 0.0))
    window.add(_telemetry("D1", 2.0, 10.0, 0.0, 10.0, math.radians(90.0)))

    midpoint = window.at(1.0)
    assert midpoint is not None
    assert midpoint.pos_enu == pytest.approx((5.0, 0.0, 10.0))
    assert midpoint.ts_mono == 1.0
    assert Quaternion.from_tuple(midpoint.quat_wb).to_euler().yaw_rad == pytest.approx(
        math.radians(45.0), abs=1e-9
    )


def test_telemetry_window_clamps_and_ignores_positionless_samples() -> None:
    window = TelemetryWindow()
    assert window.at(0.0) is None
    window.add(_telemetry("D1", 5.0, 3.0, 4.0, 10.0))
    before = window.at(0.0)
    after = window.at(99.0)
    assert before is not None and before.pos_enu == (3.0, 4.0, 10.0)
    assert after is not None and after.pos_enu == (3.0, 4.0, 10.0)

    no_position = Telemetry(
        drone_id="ESP32_01",
        ts_mono=6.0,
        pos_enu=None,
        vel_enu=None,
        quat_wb=(0.0, 0.0, 0.0, 1.0),
        state="HOVER",
        health={},
    )
    window.add(no_position)
    assert len(window) == 1


def test_telemetry_window_replaces_duplicate_timestamps() -> None:
    window = TelemetryWindow()
    window.add(_telemetry("D1", 1.0, 0.0, 0.0))
    window.add(_telemetry("D1", 1.0, 7.0, 8.0))
    assert len(window) == 1
    pose = window.at(1.0)
    assert pose is not None
    assert pose.pos_enu == (7.0, 8.0, 30.0)


# ======================================================================
# GroundTruthFovSource
# ======================================================================
def test_ground_truth_projects_a_target_below_the_drone_to_the_centre() -> None:
    clock = SimClock()
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[WorldTarget("V1", (0.0, 0.0), "swimmer")],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        sigma_px=0.0,
        seed=1,
    )
    frame = source.frame_at(0.0)
    assert frame.pose is not None
    assert frame.detections is not None
    assert len(frame.detections) == 1
    detection = frame.detections[0]
    assert detection.drone_id == "SCOUT_01"
    assert detection.frame_ts == 0.0
    assert detection.cls == "swimmer"
    assert detection.uv == pytest.approx((320.0, 240.0), abs=1e-9)
    x1, y1, x2, y2 = detection.bbox_xyxy
    assert x1 <= detection.uv[0] <= x2
    assert y1 <= detection.uv[1] <= y2


def test_ground_truth_respects_miss_probability() -> None:
    clock = SimClock()
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[WorldTarget("V1", (0.0, 0.0), "swimmer")],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        p_miss=1.0,
        seed=1,
    )
    frame = source.frame_at(0.0)
    assert frame.detections == []


def test_ground_truth_false_alarms_are_low_confidence() -> None:
    clock = SimClock()
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        lambda_fp=2.0,
        seed=4,
    )
    detections = [
        detection
        for step in range(100)
        for detection in (source.frame_at(step * 0.1).detections or [])
    ]
    assert detections
    assert all(0.3 <= detection.conf <= 0.6 for detection in detections)
    assert all(detection.cls in {"person", "swimmer", "boat"} for detection in detections)


async def test_ground_truth_can_publish_raw_detections() -> None:
    clock = SimClock()
    bus = InProcBus()
    received: list[Any] = []

    async def handler(event: Any) -> None:
        received.append(event)

    subscription = bus.subscribe("*", handler)
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[WorldTarget("V1", (0.0, 0.0), "swimmer")],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        bus=bus,
        mission_id="M1",
        publish_raw=True,
        sigma_px=0.0,
        seed=1,
    )
    try:
        frame = await anext(source.frames())
        await subscription.queue.join()
        raw = [event for event in received if event.type is EventType.DETECTION_RAW]
        assert len(raw) == 1
        assert raw[0].payload["drone_id"] == "SCOUT_01"
        assert raw[0].payload["uv"] == pytest.approx([320.0, 240.0])
        assert frame.detections is not None
    finally:
        await subscription.close()
        await bus.close()


def test_ground_truth_validates_its_inputs() -> None:
    clock = SimClock()
    with pytest.raises(ValueError):
        GroundTruthFovSource(
            "D1", clock=clock, camera=CAMERA, tilt_down_rad=NADIR, targets=[]
        )
    with pytest.raises(ValueError):
        GroundTruthFovSource(
            "D1",
            clock=clock,
            camera=CAMERA,
            tilt_down_rad=NADIR,
            targets=[],
            pose_provider=_provider("D1", clock, 0.0, 0.0),
            p_miss=1.5,
        )
    with pytest.raises(ValueError):
        WorldTarget("", (0.0, 0.0))


# ======================================================================
# VideoReplaySource
# ======================================================================
def _write_images(directory: Path, count: int) -> None:
    for index in range(count):
        image = np.full((48, 64, 3), 40 + index * 10, dtype=np.uint8)
        assert cv2.imwrite(str(directory / f"frame_{index:03d}.png"), image)


async def test_video_replay_reads_images_and_attaches_timed_poses(tmp_path: Path) -> None:
    _write_images(tmp_path, 3)
    clock = SimClock()
    window = TelemetryWindow()
    window.add(_telemetry("D1", 0.0, 0.0, 0.0, 10.0))
    window.add(_telemetry("D1", 10.0, 10.0, 0.0, 10.0))
    source = VideoReplaySource("D1", tmp_path, clock=clock, telemetry_window=window, fps=10.0)

    frames = await _take(source, 3)
    assert len(frames) == 3
    assert all(frame.image is not None for frame in frames)
    assert all(frame.pose is not None for frame in frames)
    assert frames[0].ts == pytest.approx(0.0)
    assert frames[1].ts == pytest.approx(0.1)
    assert frames[2].ts == pytest.approx(0.2)
    assert frames[2].pose is not None
    assert frames[2].pose.pos_enu[0] == pytest.approx(0.2, abs=1e-9)


async def test_video_replay_honours_frame_stride(tmp_path: Path) -> None:
    _write_images(tmp_path, 4)
    clock = SimClock()
    source = VideoReplaySource(
        "D1",
        tmp_path,
        clock=clock,
        telemetry_window=TelemetryWindow(),
        fps=10.0,
        frame_stride=2,
    )
    frames = await _take(source, 2)
    assert len(frames) == 2
    assert frames[0].ts == pytest.approx(0.0)
    assert frames[1].ts == pytest.approx(0.2)


def test_video_replay_rejects_a_missing_path(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        VideoReplaySource(
            "D1",
            tmp_path / "missing.mp4",
            clock=SimClock(),
            telemetry_window=TelemetryWindow(),
        )


# ======================================================================
# LiveCameraSource
# ======================================================================
class _FakeCapture:
    def __init__(self, frames: int) -> None:
        self._images = [np.zeros((24, 32, 3), dtype=np.uint8) for _ in range(frames)]
        self.released = False

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV's name
        return True

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self._images:
            return True, self._images.pop(0)
        return False, None

    def release(self) -> None:
        self.released = True


async def test_live_camera_reads_frames_and_releases_the_capture() -> None:
    clock = SimClock()
    window = TelemetryWindow()
    window.add(_telemetry("ESP32_01", 0.0, 0.0, 0.0, 10.0))
    capture = _FakeCapture(frames=2)
    source = LiveCameraSource(
        "ESP32_01",
        "http://camera.local:81/stream",
        clock=clock,
        telemetry_window=window,
        fps=10.0,
        max_failures=1,
        capture_factory=lambda _url: capture,
    )
    frames = await _take(source, 2)
    assert len(frames) == 2
    assert all(frame.image is not None for frame in frames)
    assert all(frame.pose is not None for frame in frames)
    assert capture.released is True


# ======================================================================
# Detector: frame stride, parsing and behavioural derivation
# ======================================================================
class _FakeBoxes:
    xyxy = np.array([[10.0, 20.0, 30.0, 60.0]])
    conf = np.array([0.9])
    cls = np.array([0.0])


class _FakeResult:
    boxes = _FakeBoxes()
    names: ClassVar[dict[int, str]] = {0: "person"}


class _FakeModel:
    def __init__(self) -> None:
        self.calls = 0

    def predict(self, **_: Any) -> list[_FakeResult]:
        self.calls += 1
        return [_FakeResult()]


def test_yolo_detector_parses_boxes_and_applies_frame_stride() -> None:
    model = _FakeModel()
    detector = YoloDetector(model=model, imgsz=480, frame_stride=2)
    image = np.zeros((480, 640, 3), dtype=np.uint8)

    first = detector.detect(image, drone_id="D1", frame_ts=1.0)
    assert len(first) == 1
    assert first[0].uv == (20.0, 40.0)
    assert first[0].bbox_xyxy == (10.0, 20.0, 30.0, 60.0)
    assert first[0].cls == "person"
    assert first[0].conf == pytest.approx(0.9)

    assert detector.detect(image, drone_id="D1", frame_ts=1.1) == []
    assert len(detector.detect(image, drone_id="D1", frame_ts=1.2)) == 1
    assert model.calls == 2


def test_yolo_detector_derives_a_drowning_alert_inside_water() -> None:
    model = _FakeModel()
    water = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    detector = YoloDetector(
        model=model,
        water_polygon_enu=water,
        geolocate=lambda _detection: (5.0, 5.0),
    )
    detections = detector.detect(
        np.zeros((480, 640, 3), dtype=np.uint8), drone_id="D1", frame_ts=0.0
    )
    assert {detection.cls for detection in detections} == {"person", "drowning_person"}
    derived = next(d for d in detections if d.cls == "drowning_person")
    assert derived.conf == pytest.approx(0.9 * 0.9)


def test_yolo_detector_does_not_derive_outside_water() -> None:
    detector = YoloDetector(
        model=_FakeModel(),
        water_polygon_enu=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
        geolocate=lambda _detection: (5.0, 5.0),
    )
    detections = detector.detect(
        np.zeros((480, 640, 3), dtype=np.uint8), drone_id="D1", frame_ts=0.0
    )
    assert [detection.cls for detection in detections] == ["person"]


def test_derive_drowning_person_is_a_pure_water_filter() -> None:
    water = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]

    def detection(cls: str) -> Detection:
        return Detection(
            drone_id="D1",
            frame_ts=0.0,
            cls=cls,
            conf=0.8,
            bbox_xyxy=(0.0, 0.0, 10.0, 10.0),
            uv=(5.0, 5.0),
        )

    inside = [detection("person"), detection("swimmer"), detection("boat")]
    derived = derive_drowning_person(
        inside, water_polygon=water, geolocate=lambda _d: (5.0, 5.0)
    )
    assert [item.cls for item in derived] == ["drowning_person", "drowning_person"]
    assert all(item.conf == pytest.approx(0.72) for item in derived)

    outside = derive_drowning_person(
        [detection("person")], water_polygon=water, geolocate=lambda _d: (50.0, 50.0)
    )
    assert outside == []


def test_yolo_detector_reports_a_missing_optional_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "ultralytics", None)
    detector = YoloDetector("weights.pt")
    with pytest.raises(UltralyticsNotInstalledError):
        detector.detect(
            np.zeros((480, 640, 3), dtype=np.uint8), drone_id="D1", frame_ts=0.0
        )


def test_yolo_detector_validates_its_configuration() -> None:
    with pytest.raises(ValueError):
        YoloDetector()
    with pytest.raises(ValueError):
        YoloDetector(model=_FakeModel(), imgsz=0)
    with pytest.raises(ValueError):
        YoloDetector(model=_FakeModel(), frame_stride=0)
    with pytest.raises(ValueError):
        YoloDetector(model=_FakeModel(), water_polygon_enu=[(0.0, 0.0), (1.0, 1.0)])


# ======================================================================
# Geolocator and Kalman filter
# ======================================================================
def test_geolocator_maps_the_centre_pixel_below_the_drone() -> None:
    geolocator = Geolocator(CAMERA, NADIR)
    detection = Detection(
        drone_id="D1",
        frame_ts=0.0,
        cls="swimmer",
        conf=0.9,
        bbox_xyxy=(310.0, 230.0, 330.0, 250.0),
        uv=(320.0, 240.0),
    )
    measurement = geolocator.locate(detection, _pose(0.0, 0.0, 10.0))
    assert measurement is not None
    assert measurement.pos_enu == pytest.approx((0.0, 0.0), abs=1e-9)
    assert measurement.sigma_m > 0.0
    assert measurement.drone_id == "D1"


def test_geolocator_rejects_a_horizon_ray() -> None:
    geolocator = Geolocator(CAMERA, 0.0)
    detection = Detection(
        drone_id="D1",
        frame_ts=0.0,
        cls="person",
        conf=0.5,
        bbox_xyxy=(310.0, 230.0, 330.0, 250.0),
        uv=(320.0, 240.0),
    )
    assert geolocator.locate(detection, _pose(0.0, 0.0, 10.0)) is None


def test_kalman_track_learns_velocity_and_shrinks_uncertainty() -> None:
    track = KalmanTrack(
        WorldMeasurement("D1", 0.0, "swimmer", (0.0, 0.0), 1.0, 0.95)
    )
    initial_sigma = track.sigma95_m
    for step in range(1, 11):
        track.predict_to(float(step))
        track.update((float(step), 0.0), 0.5)
    assert track.position == pytest.approx((10.0, 0.0), abs=1e-3)
    assert track.velocity[0] == pytest.approx(1.0, abs=1e-3)
    assert track.sigma95_m < initial_sigma
    assert track.mahalanobis((10.0, 0.0), 0.5) < track.mahalanobis((30.0, 0.0), 0.5)


def test_world_measurement_validation() -> None:
    with pytest.raises(ValueError):
        WorldMeasurement("", 0.0, "person", (0.0, 0.0), 1.0, 0.5)
    with pytest.raises(ValueError):
        WorldMeasurement("D1", -1.0, "person", (0.0, 0.0), 1.0, 0.5)
    with pytest.raises(ValueError):
        WorldMeasurement("D1", 0.0, "person", (0.0, 0.0), 0.0, 0.5)
    with pytest.raises(ValueError):
        WorldMeasurement("D1", 0.0, "person", (0.0, 0.0), 1.0, 1.5)


# ======================================================================
# Required behaviour 1: drifting target tracked with error < 3 m
# ======================================================================
async def test_drifting_target_is_tracked_within_three_metres(tmp_path: Path) -> None:
    clock = SimClock()
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(10.0, 5.0),
        current_ms=(0.4, 0.1),
        walk_sigma_m=0.0,
        stamina_s=10_000.0,
    )
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=lambda: [WorldTarget("V1", victim.pos_enu, "swimmer")],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        sigma_px=2.0,
        seed=11,
    )
    manager = TrackManager(clock=clock, snapshot_dir=tmp_path)

    estimates = []
    last_true = victim.pos_enu
    for _ in range(120):
        frame = source.frame_at(clock.now_mono())
        assert frame.pose is not None
        estimates = await manager.update_frame(
            frame.detections or [],
            pose=frame.pose,
            camera=CAMERA,
            tilt_down_rad=NADIR,
        )
        last_true = victim.pos_enu
        victim.step(0.1)
        await clock.sleep(0.1)

    assert estimates
    estimate = estimates[0]
    assert estimate.confirmed is True
    assert estimate.reporters == ["SCOUT_01"]
    assert estimate.sigma_m <= 3.0
    assert math.dist((estimate.pos_enu.e, estimate.pos_enu.n), last_true) < 3.0

    # The confirmation snapshot is written and its SHA-256 sidecar matches.
    assert estimate.snapshot_path is not None
    snapshot = Path(estimate.snapshot_path)
    assert snapshot.exists()
    digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    sidecar = snapshot.with_suffix(".json.sha256")
    assert sidecar.exists()
    assert digest in sidecar.read_text(encoding="utf-8")
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    assert payload["target_id"] == estimate.target_id
    assert payload["confirmed"] is True


# ======================================================================
# Required behaviour 2: 1000 false-alarm frames never confirm
# ======================================================================
async def test_thousand_false_alarm_frames_never_confirm() -> None:
    clock = SimClock()
    source = GroundTruthFovSource(
        "SCOUT_01",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[],
        pose_provider=_provider("SCOUT_01", clock, 0.0, 0.0),
        lambda_fp=1.0,
        seed=3,
    )
    manager = TrackManager(clock=clock)

    confirmations = 0
    for _ in range(1000):
        frame = source.frame_at(clock.now_mono())
        assert frame.pose is not None
        estimates = await manager.update_frame(
            frame.detections or [],
            pose=frame.pose,
            camera=CAMERA,
            tilt_down_rad=NADIR,
        )
        confirmations += sum(1 for estimate in estimates if estimate.confirmed)
        await clock.sleep(0.1)

    assert confirmations == 0
    assert manager.confirmed_count == 0


# ======================================================================
# Required behaviour 3: two-drone fusion
# ======================================================================
async def test_two_drones_fuse_one_target_with_lower_uncertainty() -> None:
    clock = SimClock()
    target = WorldTarget("V1", (20.0, 10.0), "swimmer")
    source_a = GroundTruthFovSource(
        "SCOUT_A",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[target],
        pose_provider=_provider("SCOUT_A", clock, 10.0, 10.0),
        sigma_px=1.0,
        seed=1,
    )
    source_b = GroundTruthFovSource(
        "SCOUT_B",
        clock=clock,
        camera=CAMERA,
        tilt_down_rad=NADIR,
        targets=[target],
        pose_provider=_provider("SCOUT_B", clock, 30.0, 10.0),
        sigma_px=1.0,
        seed=2,
    )
    frame_a = source_a.frame_at(0.0)
    frame_b = source_b.frame_at(0.0)
    assert frame_a.pose is not None and frame_b.pose is not None
    assert frame_a.detections and frame_b.detections

    geolocator = Geolocator(CAMERA, NADIR)
    measurement_a = geolocator.locate(frame_a.detections[0], frame_a.pose)
    measurement_b = geolocator.locate(frame_b.detections[0], frame_b.pose)
    assert measurement_a is not None and measurement_b is not None

    manager = TrackManager(clock=clock)
    after_a = await manager.update([measurement_a], ts=0.0)
    assert len(after_a) == 1
    sigma_a = after_a[0].sigma_m

    after_both = await manager.update([measurement_b], ts=0.0)
    assert len(after_both) == 1
    assert after_both[0].reporters == ["SCOUT_A", "SCOUT_B"]
    assert after_both[0].sigma_m <= sigma_a


# ======================================================================
# N-of-M confirmation, events and loss
# ======================================================================
async def test_candidate_confirmed_and_lost_events_are_published(tmp_path: Path) -> None:
    clock = SimClock()
    bus = InProcBus()
    received: list[Any] = []

    async def handler(event: Any) -> None:
        received.append(event)

    subscription = bus.subscribe("*", handler)
    manager = TrackManager(
        clock=clock,
        n_confirm=3,
        m_window=4,
        snapshot_dir=tmp_path,
        bus=bus,
        mission_id="M-PERCEPTION",
    )
    measurement = WorldMeasurement("SCOUT_01", 0.0, "swimmer", (5.0, 5.0), 0.8, 0.95)
    try:
        for step in range(3):
            await manager.update([measurement], ts=float(step))
        await subscription.queue.join()

        types = [event.type for event in received]
        assert types.count(EventType.TARGET_CANDIDATE) == 1
        assert types.count(EventType.TARGET_CONFIRMED) == 1
        confirmed_event = next(
            event for event in received if event.type is EventType.TARGET_CONFIRMED
        )
        assert confirmed_event.payload["confirmed"] is True
        assert confirmed_event.payload["hits"] == 3
        assert confirmed_event.payload["window"] == 4
        assert confirmed_event.payload["sigma_m"] <= 3.0

        estimate = manager.tracks[0]
        assert estimate.confirmed is True
        assert estimate.snapshot_path is not None

        await manager.update([], ts=10.0)
        await subscription.queue.join()
        assert any(event.type is EventType.TARGET_LOST for event in received)
        assert manager.tracks == ()
    finally:
        await subscription.close()
        await bus.close()


async def test_confirmation_requires_confidence_and_sigma() -> None:
    clock = SimClock()
    manager = TrackManager(
        clock=clock, n_confirm=2, m_window=3, confirm_avg_conf=0.8, confirm_sigma_m=0.5
    )
    low_confidence = WorldMeasurement("D1", 0.0, "person", (0.0, 0.0), 1.0, 0.4)
    for step in range(3):
        estimates = await manager.update([low_confidence], ts=float(step))
    assert estimates[0].confirmed is False

    # A high-confidence but very uncertain measurement is also rejected.
    uncertain_manager = TrackManager(
        clock=clock, n_confirm=2, m_window=3, confirm_sigma_m=0.5
    )
    uncertain = WorldMeasurement("D1", 0.0, "person", (0.0, 0.0), 5.0, 0.99)
    for step in range(3):
        estimates = await uncertain_manager.update([uncertain], ts=float(step))
    assert estimates[0].confirmed is False


async def test_tracks_are_lost_after_the_timeout() -> None:
    clock = SimClock()
    manager = TrackManager(clock=clock, n_confirm=2, m_window=2, lost_timeout_s=1.0)
    measurement = WorldMeasurement("D1", 0.0, "swimmer", (0.0, 0.0), 0.5, 0.95)
    await manager.update([measurement], ts=0.0)
    await manager.update([measurement], ts=0.5)
    assert len(manager.tracks) == 1
    await manager.update([], ts=2.0)
    assert manager.tracks == ()


def test_track_manager_validates_its_configuration() -> None:
    clock = SimClock()
    with pytest.raises(ValueError):
        TrackManager(clock=clock, n_confirm=0)
    with pytest.raises(ValueError):
        TrackManager(clock=clock, n_confirm=5, m_window=4)
    with pytest.raises(ValueError):
        TrackManager(clock=clock, confirm_sigma_m=0.0)
    with pytest.raises(ValueError):
        TrackManager(clock=clock, lost_timeout_s=0.0)
    with pytest.raises(ValueError):
        TrackManager(clock=clock, gate_chi2=0.0)
