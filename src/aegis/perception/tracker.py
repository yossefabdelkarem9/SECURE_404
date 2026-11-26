"""World-frame tracking and multi-drone fusion (§7.11).

The pipeline is:

``Detection`` (pixels) → :class:`Geolocator` (§3.4) → ``WorldMeasurement`` →
:class:`TrackManager` → ``TARGET_*`` events.

Design rules:

- **One Kalman filter per target**, state ``[x, y, vx, vy]`` with a
  constant-velocity model.  The measurement variance comes from the
  geolocation ``sigma_m``, so a distant/oblique detection is trusted less.
- **N-of-M confirmation**: by default 5 hits in the last 8 frames, average
  confidence ≥ 0.8 **and** 95 % horizontal uncertainty ≤ 3 m before
  ``TARGET_CONFIRMED``.  ``TARGET_CANDIDATE`` is emitted when the track is
  born; ``TARGET_LOST`` when it has not been seen for ``lost_timeout_s``.
- **Fusion happens in the world frame**, not in image space.  Two drones
  observing the same swimmer update the same filter when the measurement is
  inside the Mahalanobis gate; ``reporters`` accumulates both drone ids and
  the fused uncertainty shrinks.
- **The confirmation snapshot is hashed**: a deterministic JSON file plus a
  ``.sha256`` sidecar make the confirmed estimate auditable.

The manager uses the injected :class:`~aegis.core.clock.Clock` for every
timestamp; no wall clock is consulted.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from scipy.optimize import linear_sum_assignment

from aegis.contracts import Detection, Envelope, EventType, TargetEstimate, Vec3
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus
from aegis.core.ids import Uuid7Factory

from .frames import (
    DEFAULT_SIGMA_ALT_M,
    DEFAULT_SIGMA_ANGLE_RAD,
    DEFAULT_SIGMA_POS_M,
    CameraCalibration,
    pixel_to_enu,
)
from .sources import PoseSample

__all__ = [
    "Geolocator",
    "KalmanTrack",
    "TrackManager",
    "WorldMeasurement",
]

Matrix = npt.NDArray[np.float64]
Vector = npt.NDArray[np.float64]

_WATER_CLASSES = frozenset({"person", "swimmer", "drowning_person"})
_CLASS_PRIORITY = {"drowning_person": 3, "swimmer": 2, "person": 1}


@dataclass(frozen=True, slots=True)
class WorldMeasurement:
    """One detection geolocated to the horizontal ENU plane.

    ``sigma_m`` is the **1-sigma** horizontal radius from §3.5.  The tracker
    converts it to the 95 % value stored in ``TargetEstimate.sigma_m``.
    """

    drone_id: str
    ts: float
    cls: str
    pos_enu: tuple[float, float]
    sigma_m: float
    conf: float
    bbox_xyxy: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    uv: tuple[float, float] = (0.0, 0.0)

    def __post_init__(self) -> None:
        if not self.drone_id:
            raise ValueError("drone_id must be non-empty")
        if not self.cls:
            raise ValueError("cls must be non-empty")
        if self.ts < 0.0:
            raise ValueError("ts cannot be negative")
        if self.sigma_m <= 0.0:
            raise ValueError("sigma_m must be positive")
        if not 0.0 <= self.conf <= 1.0:
            raise ValueError("conf must be in [0, 1]")


class Geolocator:
    """Apply §3.4 to a pixel detection and a pose; nothing else."""

    def __init__(
        self,
        camera: CameraCalibration,
        tilt_down_rad: float,
        *,
        ground_z: float = 0.0,
        eps: float = 0.05,
        sigma_p_m: float = DEFAULT_SIGMA_POS_M,
        sigma_h_m: float = DEFAULT_SIGMA_ALT_M,
        sigma_ang_rad: float = DEFAULT_SIGMA_ANGLE_RAD,
    ) -> None:
        self.camera = camera
        self.tilt_down_rad = tilt_down_rad
        self.ground_z = ground_z
        self.eps = eps
        self.sigma_p_m = sigma_p_m
        self.sigma_h_m = sigma_h_m
        self.sigma_ang_rad = sigma_ang_rad

    def locate(self, detection: Detection, pose: PoseSample) -> WorldMeasurement | None:
        """Geolocate one detection, or return ``None`` for a sky ray."""
        hit = pixel_to_enu(
            detection.uv[0],
            detection.uv[1],
            self.camera.K,
            self.camera.dist,
            pose.rotation,
            self.tilt_down_rad,
            pose.pos_enu,
            ground_z=self.ground_z,
            eps=self.eps,
            sigma_p_m=self.sigma_p_m,
            sigma_h_m=self.sigma_h_m,
            sigma_ang_rad=self.sigma_ang_rad,
        )
        if hit is None:
            return None
        return WorldMeasurement(
            drone_id=detection.drone_id,
            ts=detection.frame_ts,
            cls=detection.cls,
            pos_enu=(hit.pos_enu[0], hit.pos_enu[1]),
            sigma_m=max(hit.sigma_m, 1e-3),
            conf=detection.conf,
            bbox_xyxy=detection.bbox_xyxy,
            uv=detection.uv,
        )


class KalmanTrack:
    """Constant-velocity Kalman filter over ``[x, y, vx, vy]``."""

    def __init__(self, measurement: WorldMeasurement, *, process_accel: float = 0.5) -> None:
        if process_accel <= 0.0:
            raise ValueError("process_accel must be positive")
        self.process_accel = process_accel
        self.x: Vector = np.array(
            [measurement.pos_enu[0], measurement.pos_enu[1], 0.0, 0.0],
            dtype=np.float64,
        )
        variance = measurement.sigma_m * measurement.sigma_m
        self.P: Matrix = np.diag([variance, variance, 4.0, 4.0])
        self.last_ts = measurement.ts

    # ------------------------------------------------------------------
    def predict_to(self, ts: float) -> None:
        """Advance the state to ``ts`` (no-op for a non-positive interval)."""
        dt = ts - self.last_ts
        if dt > 0.0:
            transition = np.array(
                [
                    [1.0, 0.0, dt, 0.0],
                    [0.0, 1.0, 0.0, dt],
                    [0.0, 0.0, 1.0, 0.0],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                dtype=np.float64,
            )
            q = self.process_accel * self.process_accel
            dt2 = dt * dt
            process = q * np.array(
                [
                    [dt2 * dt2 / 4.0, 0.0, dt2 * dt / 2.0, 0.0],
                    [0.0, dt2 * dt2 / 4.0, 0.0, dt2 * dt / 2.0],
                    [dt2 * dt / 2.0, 0.0, dt2, 0.0],
                    [0.0, dt2 * dt / 2.0, 0.0, dt2],
                ],
                dtype=np.float64,
            )
            self.x = transition @ self.x
            self.P = transition @ self.P @ transition.T + process
        self.last_ts = ts

    def update(self, position: tuple[float, float], sigma_m: float) -> None:
        """Fuse one horizontal measurement."""
        if sigma_m <= 0.0:
            raise ValueError("sigma_m must be positive")
        observation = np.array(
            [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]], dtype=np.float64
        )
        noise = np.eye(2, dtype=np.float64) * (sigma_m * sigma_m)
        innovation = np.array(position, dtype=np.float64) - observation @ self.x
        covariance = observation @ self.P @ observation.T + noise
        gain = self.P @ observation.T @ np.linalg.inv(covariance)
        self.x = self.x + gain @ innovation
        identity = np.eye(4, dtype=np.float64)
        correction = identity - gain @ observation
        self.P = correction @ self.P @ correction.T + gain @ noise @ gain.T

    def mahalanobis(self, position: tuple[float, float], sigma_m: float) -> float:
        """Squared Mahalanobis distance of a candidate measurement."""
        innovation = np.array(position, dtype=np.float64) - self.x[:2]
        covariance = self.P[:2, :2] + np.eye(2, dtype=np.float64) * (sigma_m * sigma_m)
        return float(innovation @ np.linalg.solve(covariance, innovation))

    @property
    def position(self) -> tuple[float, float]:
        return (float(self.x[0]), float(self.x[1]))

    @property
    def velocity(self) -> tuple[float, float]:
        return (float(self.x[2]), float(self.x[3]))

    @property
    def sigma95_m(self) -> float:
        """95 % horizontal radius (2 sigma, worst axis)."""
        eigenvalues = np.linalg.eigvalsh(self.P[:2, :2])
        return float(2.0 * math.sqrt(max(0.0, float(eigenvalues[-1]))))


def _merge_class(current: str, new: str) -> str:
    if _CLASS_PRIORITY.get(new, 0) > _CLASS_PRIORITY.get(current, 0):
        return new
    return current


def _compatible_classes(left: str, right: str) -> bool:
    if left in _WATER_CLASSES and right in _WATER_CLASSES:
        return True
    return left == right


class _Track:
    """Internal per-target state; the public surface is ``TargetEstimate``."""

    def __init__(
        self,
        track_id: str,
        *,
        m_window: int,
        process_accel: float,
    ) -> None:
        self.track_id = track_id
        self.cls = ""
        self.kf: KalmanTrack | None = None
        self.hits_window: deque[bool] = deque(maxlen=m_window)
        self.conf_window: deque[float] = deque(maxlen=m_window)
        self.reporters: set[str] = set()
        self.last_seen = 0.0
        self.confirmed = False
        self.snapshot_path: str | None = None
        self.process_accel = process_accel

    def record_hit(self, measurement: WorldMeasurement, now: float) -> None:
        if self.kf is None:
            self.kf = KalmanTrack(measurement, process_accel=self.process_accel)
            self.cls = measurement.cls
        else:
            self.kf.update(measurement.pos_enu, measurement.sigma_m)
            self.cls = _merge_class(self.cls, measurement.cls)
        self.hits_window.append(True)
        self.conf_window.append(measurement.conf)
        self.reporters.add(measurement.drone_id)
        self.last_seen = now

    def record_miss(self) -> None:
        self.hits_window.append(False)

    @property
    def hits(self) -> int:
        return sum(1 for hit in self.hits_window if hit)

    @property
    def window(self) -> int:
        return self.hits_window.maxlen or len(self.hits_window)

    @property
    def avg_conf(self) -> float:
        if not self.conf_window:
            return 0.0
        return sum(self.conf_window) / len(self.conf_window)

    def estimate(self) -> TargetEstimate:
        if self.kf is None:  # pragma: no cover - a track always has a first hit
            raise RuntimeError("track has no measurement")
        position = self.kf.position
        velocity = self.kf.velocity
        return TargetEstimate(
            target_id=self.track_id,
            cls=self.cls,
            pos_enu=Vec3(e=position[0], n=position[1], u=0.0),
            vel_enu=Vec3(e=velocity[0], n=velocity[1], u=0.0),
            sigma_m=self.kf.sigma95_m,
            hits=self.hits,
            window=self.window,
            confirmed=self.confirmed,
            last_seen=self.last_seen,
            reporters=sorted(self.reporters),
            snapshot_path=self.snapshot_path,
        )


class TrackManager:
    """World-frame multi-target, multi-drone tracker.

    The manager is the only component that emits ``TARGET_CANDIDATE``,
    ``TARGET_CONFIRMED`` and ``TARGET_LOST``.  It can run without a bus (pure
    tests) or publish every event on an injected :class:`~aegis.core.EventBus`.
    """

    def __init__(
        self,
        *,
        clock: Clock,
        n_confirm: int = 5,
        m_window: int = 8,
        confirm_sigma_m: float = 3.0,
        confirm_avg_conf: float = 0.8,
        lost_timeout_s: float = 2.0,
        gate_chi2: float = 9.21,
        process_accel: float = 0.5,
        snapshot_dir: str | Path | None = None,
        bus: EventBus | None = None,
        mission_id: str | None = None,
        id_prefix: str = "TRK",
    ) -> None:
        if n_confirm < 1:
            raise ValueError("n_confirm must be at least 1")
        if m_window < n_confirm:
            raise ValueError("m_window must be >= n_confirm")
        if confirm_sigma_m <= 0.0:
            raise ValueError("confirm_sigma_m must be positive")
        if not 0.0 <= confirm_avg_conf <= 1.0:
            raise ValueError("confirm_avg_conf must be in [0, 1]")
        if lost_timeout_s <= 0.0:
            raise ValueError("lost_timeout_s must be positive")
        if gate_chi2 <= 0.0:
            raise ValueError("gate_chi2 must be positive")
        if process_accel <= 0.0:
            raise ValueError("process_accel must be positive")
        if not id_prefix:
            raise ValueError("id_prefix must be non-empty")

        self.clock = clock
        self.n_confirm = n_confirm
        self.m_window = m_window
        self.confirm_sigma_m = confirm_sigma_m
        self.confirm_avg_conf = confirm_avg_conf
        self.lost_timeout_s = lost_timeout_s
        self.gate_chi2 = gate_chi2
        self.process_accel = process_accel
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir is not None else None
        self.bus = bus
        self.mission_id = mission_id
        self.id_prefix = id_prefix

        self._tracks: dict[str, _Track] = {}
        self._next_id = 1
        self._ids = Uuid7Factory(clock, tag="perception")
        self._seq = 0

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def tracks(self) -> tuple[TargetEstimate, ...]:
        """Current tracks in deterministic id order."""
        return tuple(
            track.estimate() for _, track in sorted(self._tracks.items())
        )

    @property
    def confirmed_count(self) -> int:
        return sum(1 for track in self._tracks.values() if track.confirmed)

    def track(self, target_id: str) -> TargetEstimate | None:
        """Look up one active track by id."""
        track = self._tracks.get(target_id)
        return None if track is None else track.estimate()

    def reset(self) -> None:
        """Drop every track (used between missions)."""
        self._tracks.clear()
        self._next_id = 1

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------
    async def update(
        self,
        measurements: Sequence[WorldMeasurement],
        *,
        ts: float | None = None,
    ) -> list[TargetEstimate]:
        """Fuse one batch of world measurements and return active tracks."""
        now = self.clock.now_mono() if ts is None else ts
        for track in self._tracks.values():
            if track.kf is not None:
                track.kf.predict_to(now)

        assigned_tracks: set[str] = set()
        assigned_measurements: set[int] = set()
        if self._tracks and measurements:
            track_ids = sorted(self._tracks)
            cost = np.full((len(track_ids), len(measurements)), 1e9, dtype=np.float64)
            for row, track_id in enumerate(track_ids):
                track = self._tracks[track_id]
                if track.kf is None:  # pragma: no cover - defensive
                    continue
                for column, measurement in enumerate(measurements):
                    if not _compatible_classes(track.cls, measurement.cls):
                        continue
                    distance = track.kf.mahalanobis(
                        measurement.pos_enu, measurement.sigma_m
                    )
                    if distance <= self.gate_chi2:
                        cost[row, column] = distance
            rows, columns = linear_sum_assignment(cost)
            for row, column in zip(rows, columns, strict=True):
                if cost[row, column] >= 1e9:
                    continue
                track_id = track_ids[int(row)]
                self._tracks[track_id].record_hit(measurements[int(column)], now)
                assigned_tracks.add(track_id)
                assigned_measurements.add(int(column))

        for track_id, track in self._tracks.items():
            if track_id not in assigned_tracks:
                track.record_miss()

        for index, measurement in enumerate(measurements):
            if index in assigned_measurements:
                continue
            track_id = f"{self.id_prefix}-{self._next_id:04d}"
            self._next_id += 1
            track = _Track(
                track_id,
                m_window=self.m_window,
                process_accel=self.process_accel,
            )
            track.record_hit(measurement, now)
            self._tracks[track_id] = track
            await self._emit(EventType.TARGET_CANDIDATE, track.estimate())

        for track in self._tracks.values():
            if not track.confirmed and self._is_confirmable(track):
                track.confirmed = True
                track.snapshot_path = self._write_snapshot(track.estimate(), now)
                await self._emit(EventType.TARGET_CONFIRMED, track.estimate())

        lost = [
            track_id
            for track_id, track in self._tracks.items()
            if now - track.last_seen > self.lost_timeout_s
        ]
        for track_id in lost:
            track = self._tracks.pop(track_id)
            await self._emit(EventType.TARGET_LOST, track.estimate())

        return [
            track.estimate() for _, track in sorted(self._tracks.items())
        ]

    async def update_frame(
        self,
        detections: Sequence[Detection],
        *,
        pose: PoseSample,
        camera: CameraCalibration,
        tilt_down_rad: float,
        ground_z: float = 0.0,
    ) -> list[TargetEstimate]:
        """Geolocate pixel detections and fuse them in one call."""
        geolocator = Geolocator(camera, tilt_down_rad, ground_z=ground_z)
        measurements = [
            measurement
            for detection in detections
            if (measurement := geolocator.locate(detection, pose)) is not None
        ]
        return await self.update(measurements, ts=pose.ts_mono)

    # ------------------------------------------------------------------
    # Confirmation and audit
    # ------------------------------------------------------------------
    def _is_confirmable(self, track: _Track) -> bool:
        if track.kf is None or track.hits < self.n_confirm:
            return False
        if track.avg_conf < self.confirm_avg_conf:
            return False
        return track.kf.sigma95_m <= self.confirm_sigma_m

    def _write_snapshot(self, estimate: TargetEstimate, now: float) -> str | None:
        if self.snapshot_dir is None:
            return None
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        payload = estimate.model_dump(mode="json")
        text = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        data = text.encode("utf-8")
        path = self.snapshot_dir / f"{estimate.target_id}_{round(now * 1000):012d}.json"
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        path.with_suffix(".json.sha256").write_text(
            f"{digest}  {path.name}\n", encoding="utf-8"
        )
        return str(path)

    async def _emit(self, event_type: EventType, estimate: TargetEstimate) -> None:
        if self.bus is None:
            return
        self._seq += 1
        await self.bus.publish(
            Envelope(
                event_id=self._ids.new(),
                seq=self._seq,
                ts_utc=self.clock.now_utc().isoformat(),
                ts_mono=self.clock.now_mono(),
                mission_id=self.mission_id,
                source="perception",
                type=event_type,
                payload=estimate.model_dump(mode="json"),
            )
        )
