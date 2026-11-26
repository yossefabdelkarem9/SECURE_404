"""Perception sources: pixels plus the pose at the frame timestamp (§7.11).

Every source yields :class:`Frame` objects.  A frame always carries the pose
of the drone **at the frame timestamp** (not at arrival), interpolated from a
:class:`TelemetryWindow` with linear position and SLERP attitude.  This is the
rule of §3.5 and it matters: a moving camera paired with a late pose is worse
than no detection at all.

Three sources are provided:

- :class:`GroundTruthFovSource` — Sim-Lite.  It projects world targets into
  the image with the exact pinhole model, adds pixel noise, drops detections
  with ``p_miss`` and injects Poisson false alarms.  No YOLO is involved.
- :class:`VideoReplaySource` — a video file or a folder of aerial images.
  Poses are looked up at the *video* timestamp.
- :class:`LiveCameraSource` — an MJPEG stream (ESP32-CAM or laptop camera)
  read through OpenCV, again with time-interpolated poses.

The module never calls ``time.time`` or ``asyncio.sleep``: pacing goes through
the injected :class:`~aegis.core.clock.Clock`.
"""

from __future__ import annotations

import asyncio
import bisect
import math
import random
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

import cv2
import numpy as np
import numpy.typing as npt

from aegis.contracts import Detection, Envelope, EventType, Telemetry
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus
from aegis.core.ids import Uuid7Factory

from .frames import CameraCalibration, Quaternion, enu_to_pixel

__all__ = [
    "Frame",
    "GroundTruthFovSource",
    "LiveCameraSource",
    "PerceptionSource",
    "PoseSample",
    "TelemetryWindow",
    "VideoReplaySource",
    "WorldTarget",
]

Image = npt.NDArray[np.uint8]
"""An 8-bit BGR image as returned by OpenCV."""


@dataclass(frozen=True, slots=True)
class PoseSample:
    """Drone pose at one instant, in ENU/FLU with an ``(x, y, z, w)`` quat."""

    ts_mono: float
    pos_enu: tuple[float, float, float]
    quat_wb: tuple[float, float, float, float]

    @property
    def rotation(self) -> npt.NDArray[np.float64]:
        """Body→world rotation matrix."""
        return Quaternion.from_tuple(self.quat_wb).to_matrix()


@dataclass(frozen=True, slots=True)
class Frame:
    """One perception frame: an image (or ground truth) and its pose."""

    drone_id: str
    ts: float
    image: Image | None
    pose: PoseSample | None
    detections: list[Detection] | None = None


class TelemetryWindow:
    """Time-ordered telemetry samples with interpolated pose lookup.

    Samples without a position (for example the indoor ESP32) are ignored:
    a pose that does not exist must not be invented.  Lookups outside the
    window clamp to the first/last sample rather than extrapolating.
    """

    def __init__(self, maxlen: int = 500) -> None:
        if maxlen <= 0:
            raise ValueError("maxlen must be positive")
        self._maxlen = maxlen
        self._samples: list[PoseSample] = []

    def __len__(self) -> int:
        return len(self._samples)

    @property
    def samples(self) -> tuple[PoseSample, ...]:
        """A read-only snapshot of the stored poses."""
        return tuple(self._samples)

    def clear(self) -> None:
        """Drop every stored sample."""
        self._samples.clear()

    def add(self, telemetry: Telemetry) -> None:
        """Add a telemetry sample (ignored when it has no position)."""
        if telemetry.pos_enu is None:
            return
        self.add_pose(
            PoseSample(
                ts_mono=telemetry.ts_mono,
                pos_enu=(
                    telemetry.pos_enu.e,
                    telemetry.pos_enu.n,
                    telemetry.pos_enu.u,
                ),
                quat_wb=telemetry.quat_wb,
            )
        )

    def add_pose(self, pose: PoseSample) -> None:
        """Insert a pose in timestamp order, replacing a duplicate instant."""
        times = [sample.ts_mono for sample in self._samples]
        index = bisect.bisect_left(times, pose.ts_mono)
        if index < len(self._samples) and self._samples[index].ts_mono == pose.ts_mono:
            self._samples[index] = pose
        else:
            self._samples.insert(index, pose)
        if len(self._samples) > self._maxlen:
            del self._samples[0]

    def at(self, ts_mono: float) -> PoseSample | None:
        """Interpolate the pose at ``ts_mono`` (clamped at both ends)."""
        if not self._samples:
            return None
        if ts_mono <= self._samples[0].ts_mono:
            return self._samples[0]
        if ts_mono >= self._samples[-1].ts_mono:
            return self._samples[-1]

        times = [sample.ts_mono for sample in self._samples]
        index = bisect.bisect_left(times, ts_mono)
        before = self._samples[index - 1]
        after = self._samples[index]
        span = after.ts_mono - before.ts_mono
        if span <= 0.0:  # pragma: no cover - duplicates are replaced on insert
            return after
        alpha = (ts_mono - before.ts_mono) / span
        quat = Quaternion.from_tuple(before.quat_wb).slerp(
            Quaternion.from_tuple(after.quat_wb), alpha
        )
        position: tuple[float, float, float] = (
            before.pos_enu[0] + alpha * (after.pos_enu[0] - before.pos_enu[0]),
            before.pos_enu[1] + alpha * (after.pos_enu[1] - before.pos_enu[1]),
            before.pos_enu[2] + alpha * (after.pos_enu[2] - before.pos_enu[2]),
        )
        return PoseSample(ts_mono=ts_mono, pos_enu=position, quat_wb=quat.to_tuple())

    def latest(self) -> PoseSample | None:
        """The newest stored pose."""
        if not self._samples:
            return None
        return self._samples[-1]


class PerceptionSource(Protocol):
    """Anything that can produce a stream of :class:`Frame` objects."""

    def frames(self) -> AsyncIterator[Frame]:
        """Yield frames in timestamp order."""
        ...


@dataclass(frozen=True, slots=True)
class WorldTarget:
    """A ground-truth target the simulator may project into the image."""

    target_id: str
    pos_enu: tuple[float, float]
    cls: str = "swimmer"
    height_m: float = 1.7

    def __post_init__(self) -> None:
        if not self.target_id:
            raise ValueError("target_id must be non-empty")
        if not self.cls:
            raise ValueError("cls must be non-empty")
        if self.height_m <= 0.0:
            raise ValueError("height_m must be positive")


def _poisson(rng: random.Random, mean: float) -> int:
    """Deterministic Poisson draw (Knuth for small means, Gaussian tail)."""
    if mean <= 0.0:
        return 0
    if mean > 30.0:
        return max(0, round(rng.gauss(mean, math.sqrt(mean))))
    limit = math.exp(-mean)
    count = 0
    product = 1.0
    while product > limit:
        count += 1
        product *= rng.random()
    return count - 1


class GroundTruthFovSource:
    """Sim-Lite source: project world targets through the real pinhole model.

    The simulator knows where every target is, so no detector is needed.  It
    still produces *pixel* detections — never world coordinates — because
    geolocation is the perception layer's job (decision D-11).

    Parameters mirror §2.4: ``sigma_px`` is the per-axis pixel noise,
    ``p_miss`` the per-target miss probability and ``lambda_fp`` the Poisson
    rate of false alarms per frame.
    """

    def __init__(
        self,
        drone_id: str,
        *,
        clock: Clock,
        camera: CameraCalibration,
        tilt_down_rad: float,
        targets: Sequence[WorldTarget] | Callable[[], Sequence[WorldTarget]],
        pose_provider: Callable[[], Telemetry] | None = None,
        telemetry_window: TelemetryWindow | None = None,
        fps: float = 10.0,
        sigma_px: float = 2.0,
        p_miss: float = 0.0,
        lambda_fp: float = 0.0,
        ground_z: float = 0.0,
        max_range_m: float = 300.0,
        target_height_m: float = 1.7,
        seed: int = 0,
        bus: EventBus | None = None,
        mission_id: str | None = None,
        publish_raw: bool = False,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        if fps <= 0.0:
            raise ValueError("fps must be positive")
        if sigma_px < 0.0:
            raise ValueError("sigma_px cannot be negative")
        if not 0.0 <= p_miss <= 1.0:
            raise ValueError("p_miss must be in [0, 1]")
        if lambda_fp < 0.0:
            raise ValueError("lambda_fp cannot be negative")
        if max_range_m <= 0.0:
            raise ValueError("max_range_m must be positive")
        if target_height_m <= 0.0:
            raise ValueError("target_height_m must be positive")
        if pose_provider is None and telemetry_window is None:
            raise ValueError("a pose_provider or a telemetry_window is required")
        if publish_raw and bus is None:
            raise ValueError("publish_raw requires a bus")

        self.drone_id = drone_id
        self.clock = clock
        self.camera = camera
        self.tilt_down_rad = tilt_down_rad
        self.fps = fps
        self.sigma_px = sigma_px
        self.p_miss = p_miss
        self.lambda_fp = lambda_fp
        self.ground_z = ground_z
        self.max_range_m = max_range_m
        self.target_height_m = target_height_m
        self._targets = targets
        self._pose_provider = pose_provider
        self._window = telemetry_window if telemetry_window is not None else TelemetryWindow()
        self._bus = bus
        self._mission_id = mission_id
        self._publish_raw = publish_raw
        self._ids = Uuid7Factory(clock, tag=drone_id)
        self._seq = 0
        self._rng = random.Random(seed)

    def _target_list(self) -> Sequence[WorldTarget]:
        if callable(self._targets):
            return self._targets()
        return self._targets

    def _pose_at(self, ts_mono: float) -> PoseSample | None:
        if self._pose_provider is not None:
            self._window.add(self._pose_provider())
        return self._window.at(ts_mono)

    def frame_at(self, ts_mono: float) -> Frame:
        """Build the frame for ``ts_mono`` without advancing the clock."""
        pose = self._pose_at(ts_mono)
        if pose is None:
            return Frame(
                drone_id=self.drone_id,
                ts=ts_mono,
                image=None,
                pose=None,
                detections=None,
            )
        return Frame(
            drone_id=self.drone_id,
            ts=ts_mono,
            image=None,
            pose=pose,
            detections=self._detections(ts_mono, pose),
        )

    def _detections(self, ts_mono: float, pose: PoseSample) -> list[Detection]:
        detections: list[Detection] = []
        rotation = pose.rotation
        for target in self._target_list():
            if math.dist(pose.pos_enu[:2], target.pos_enu) > self.max_range_m:
                continue
            uv = enu_to_pixel(
                (target.pos_enu[0], target.pos_enu[1], self.ground_z),
                self.camera.K,
                self.camera.dist,
                rotation,
                self.tilt_down_rad,
                pose.pos_enu,
                ground_z=self.ground_z,
            )
            if uv is None:
                continue
            if not (0.0 <= uv[0] < self.camera.width and 0.0 <= uv[1] < self.camera.height):
                continue
            if self._rng.random() < self.p_miss:
                continue
            u = uv[0] + self._rng.gauss(0.0, self.sigma_px)
            v = uv[1] + self._rng.gauss(0.0, self.sigma_px)
            if not (0.0 <= u < self.camera.width and 0.0 <= v < self.camera.height):
                continue
            target_enu = (target.pos_enu[0], target.pos_enu[1], self.ground_z)
            distance = math.dist(pose.pos_enu, target_enu)
            height_px = max(6.0, self.camera.focal_px * target.height_m / max(distance, 1e-6))
            width_px = max(3.0, 0.5 * height_px)
            detections.append(
                Detection(
                    drone_id=self.drone_id,
                    frame_ts=ts_mono,
                    cls=target.cls,
                    conf=0.9 + 0.09 * self._rng.random(),
                    bbox_xyxy=(
                        max(0.0, u - width_px / 2.0),
                        max(0.0, v - height_px / 2.0),
                        min(float(self.camera.width - 1), u + width_px / 2.0),
                        min(float(self.camera.height - 1), v + height_px / 2.0),
                    ),
                    uv=(u, v),
                )
            )

        for _ in range(_poisson(self._rng, self.lambda_fp)):
            u = self._rng.uniform(0.0, float(self.camera.width - 1))
            v = self._rng.uniform(0.0, float(self.camera.height - 1))
            size = self._rng.uniform(6.0, 30.0)
            cls = str(self._rng.choice(("person", "swimmer", "boat")))
            detections.append(
                Detection(
                    drone_id=self.drone_id,
                    frame_ts=ts_mono,
                    cls=cls,
                    conf=self._rng.uniform(0.3, 0.6),
                    bbox_xyxy=(
                        max(0.0, u - 0.25 * size),
                        max(0.0, v - 0.5 * size),
                        min(float(self.camera.width - 1), u + 0.25 * size),
                        min(float(self.camera.height - 1), v + 0.5 * size),
                    ),
                    uv=(u, v),
                )
            )
        return detections

    async def _publish(self, detection: Detection) -> None:
        if self._bus is None:
            return
        self._seq += 1
        await self._bus.publish(
            Envelope(
                event_id=self._ids.new(),
                seq=self._seq,
                ts_utc=self.clock.now_utc().isoformat(),
                ts_mono=self.clock.now_mono(),
                mission_id=self._mission_id,
                source=self.drone_id,
                type=EventType.DETECTION_RAW,
                payload=detection.model_dump(mode="json"),
            )
        )

    async def frames(self) -> AsyncIterator[Frame]:
        """Yield ground-truth frames at ``fps`` until the consumer stops."""
        period = 1.0 / self.fps
        while True:
            frame = self.frame_at(self.clock.now_mono())
            if self._publish_raw and frame.detections is not None:
                for detection in frame.detections:
                    await self._publish(detection)
            yield frame
            await self.clock.sleep(period)


class VideoReplaySource:
    """Replay a video file or a folder of aerial images with timed poses."""

    IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"})

    def __init__(
        self,
        drone_id: str,
        path: str | Path,
        *,
        clock: Clock,
        telemetry_window: TelemetryWindow,
        fps: float = 10.0,
        frame_stride: int = 1,
        loop: bool = False,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        if fps <= 0.0:
            raise ValueError("fps must be positive")
        if frame_stride <= 0:
            raise ValueError("frame_stride must be positive")
        self.drone_id = drone_id
        self.path = Path(path)
        self.clock = clock
        self.telemetry_window = telemetry_window
        self.fps = fps
        self.frame_stride = frame_stride
        self.loop = loop
        if not self.path.exists():
            raise FileNotFoundError(self.path)

    def _image_paths(self) -> list[Path]:
        if not self.path.is_dir():
            return []
        return sorted(
            child
            for child in self.path.iterdir()
            if child.is_file() and child.suffix.lower() in self.IMAGE_SUFFIXES
        )

    async def frames(self) -> AsyncIterator[Frame]:
        """Yield image/video frames with the pose interpolated at each frame."""
        if self.path.is_dir():
            async for frame in self._frames_from_images():
                yield frame
        else:
            async for frame in self._frames_from_video():
                yield frame

    async def _frames_from_images(self) -> AsyncIterator[Frame]:
        images = self._image_paths()
        if not images:
            raise FileNotFoundError(f"no images in {self.path}")
        start_mono = self.clock.now_mono()
        index = 0
        while True:
            for image_path in images:
                if index % self.frame_stride == 0:
                    ts_mono = start_mono + index / self.fps
                    delay = ts_mono - self.clock.now_mono()
                    if delay > 0.0:
                        await self.clock.sleep(delay)
                    image = cv2.imread(str(image_path))
                    if image is None:
                        raise ValueError(f"cannot read image {image_path}")
                    yield Frame(
                        drone_id=self.drone_id,
                        ts=ts_mono,
                        image=cast(Image, image),
                        pose=self.telemetry_window.at(ts_mono),
                    )
                index += 1
            if not self.loop:
                return

    async def _frames_from_video(self) -> AsyncIterator[Frame]:
        capture = cv2.VideoCapture(str(self.path))
        if not capture.isOpened():
            raise RuntimeError(f"cannot open video {self.path}")
        source_fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        effective_fps = source_fps if source_fps > 0.0 else self.fps
        start_mono = self.clock.now_mono()
        try:
            index = 0
            while True:
                ok, image = capture.read()
                if not ok or image is None:
                    if not self.loop:
                        return
                    capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    index = 0
                    start_mono = self.clock.now_mono()
                    continue
                ts_mono = start_mono + index / effective_fps
                if index % self.frame_stride == 0:
                    delay = ts_mono - self.clock.now_mono()
                    if delay > 0.0:
                        await self.clock.sleep(delay)
                    yield Frame(
                        drone_id=self.drone_id,
                        ts=ts_mono,
                        image=cast(Image, image),
                        pose=self.telemetry_window.at(ts_mono),
                    )
                index += 1
        finally:
            capture.release()


class _Capture(Protocol):
    """The subset of ``cv2.VideoCapture`` the live source uses."""

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV's name
        ...

    def read(self) -> tuple[bool, Image | None]:
        ...

    def release(self) -> None:
        ...


class LiveCameraSource:
    """Read an MJPEG stream (ESP32-CAM or laptop camera) through OpenCV.

    Frame arrival time comes from the injected clock; the pose is interpolated
    at that timestamp from the shared :class:`TelemetryWindow`.  ``read`` is
    blocking, so it runs in a worker thread and never blocks the event loop.
    """

    def __init__(
        self,
        drone_id: str,
        stream_url: str,
        *,
        clock: Clock,
        telemetry_window: TelemetryWindow,
        fps: float = 15.0,
        frame_stride: int = 1,
        max_failures: int = 30,
        capture_factory: Callable[[str], _Capture] | None = None,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        if not stream_url:
            raise ValueError("stream_url must be non-empty")
        if fps <= 0.0:
            raise ValueError("fps must be positive")
        if frame_stride <= 0:
            raise ValueError("frame_stride must be positive")
        if max_failures <= 0:
            raise ValueError("max_failures must be positive")
        self.drone_id = drone_id
        self.stream_url = stream_url
        self.clock = clock
        self.telemetry_window = telemetry_window
        self.fps = fps
        self.frame_stride = frame_stride
        self.max_failures = max_failures
        self._capture_factory = capture_factory

    def _open(self) -> _Capture:
        if self._capture_factory is not None:
            capture = self._capture_factory(self.stream_url)
        else:
            capture = cast(_Capture, cv2.VideoCapture(self.stream_url))
        if not capture.isOpened():
            raise RuntimeError(f"cannot open stream {self.stream_url}")
        return capture

    async def frames(self) -> AsyncIterator[Frame]:
        """Yield frames from the live stream until it fails or is closed."""
        capture = self._open()
        period = 1.0 / self.fps
        index = 0
        failures = 0
        try:
            while True:
                ok, image = await asyncio.to_thread(capture.read)
                if not ok or image is None:
                    failures += 1
                    if failures >= self.max_failures:
                        return
                    await self.clock.sleep(period)
                    continue
                failures = 0
                if index % self.frame_stride == 0:
                    ts_mono = self.clock.now_mono()
                    yield Frame(
                        drone_id=self.drone_id,
                        ts=ts_mono,
                        image=image,
                        pose=self.telemetry_window.at(ts_mono),
                    )
                index += 1
                await self.clock.sleep(period)
        finally:
            capture.release()

