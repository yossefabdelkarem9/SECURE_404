"""Detectors stay in pixel space; geolocation is not their job (§7.11).

The interface is deliberately tiny::

    class Detector(Protocol):
        def detect(image, *, drone_id, frame_ts) -> list[Detection]: ...

``drone_id`` and ``frame_ts`` are explicit because every :class:`Detection`
carries them; hiding them in detector state would make replay frames report
the wrong timestamp.

:class:`YoloDetector` wraps Ultralytics and is the **only** module that
imports it.  The import is lazy, so the rest of AEGIS runs on a machine
without the optional dependency.  On CPU the honest starting point is
``imgsz=480`` with ``frame_stride=2`` (§2.4).

``drowning_person`` is never a direct YOLO class in this version.  It is a
*behavioral derivation* from ``person``/``swimmer`` detections whose
geolocated position falls inside the water polygon; it is an alert that still
needs human confirmation (§7.11).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from aegis.contracts import Detection
from aegis.core.world_config import point_in_polygon

__all__ = [
    "Detector",
    "UltralyticsNotInstalledError",
    "YoloDetector",
    "derive_drowning_person",
]

Image = npt.NDArray[np.uint8]
Point = tuple[float, float]

_WATER_CLASSES = frozenset({"person", "swimmer"})


class UltralyticsNotInstalledError(RuntimeError):
    """Raised when ``YoloDetector`` is used without the optional dependency."""


class Detector(Protocol):
    """A detector turns one BGR image into pixel-space detections."""

    def detect(
        self,
        image: Image,
        *,
        drone_id: str,
        frame_ts: float,
    ) -> list[Detection]:
        """Return detections for one frame."""
        ...


def _to_numpy(value: Any) -> npt.NDArray[np.float64]:
    """Convert a torch tensor or array-like to a float64 NumPy array."""
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        value = value.numpy()
    return np.asarray(value, dtype=np.float64)


def derive_drowning_person(
    detections: Sequence[Detection],
    *,
    water_polygon: Sequence[Point],
    geolocate: Callable[[Detection], Point | None],
    conf_scale: float = 0.9,
) -> list[Detection]:
    """Derive ``drowning_person`` alerts for people inside the water polygon.

    Only ``person`` and ``swimmer`` detections are considered.  The result is
    a *new* list of derived detections; the caller decides whether to keep the
    raw detection too.  Confidence is scaled down because the derivation is a
    heuristic, not a trained class.
    """
    if not 0.0 < conf_scale <= 1.0:
        raise ValueError("conf_scale must be in (0, 1]")
    if len(water_polygon) < 3:
        raise ValueError("water_polygon needs at least three points")

    derived: list[Detection] = []
    for detection in detections:
        if detection.cls not in _WATER_CLASSES:
            continue
        point = geolocate(detection)
        if point is None or not point_in_polygon(point, water_polygon):
            continue
        derived.append(
            detection.model_copy(
                update={"cls": "drowning_person", "conf": detection.conf * conf_scale}
            )
        )
    return derived


class YoloDetector:
    """Ultralytics YOLO wrapper with CPU-friendly defaults and frame stride.

    ``model`` may be injected (anything with a ``predict`` method returning a
    list of results) which keeps the parsing logic testable without the heavy
    optional dependency.  When omitted, Ultralytics is imported lazily and a
    clear :class:`UltralyticsNotInstalledError` is raised if it is absent.
    """

    def __init__(
        self,
        model_path: str | None = None,
        *,
        imgsz: int = 480,
        frame_stride: int = 2,
        conf_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        device: str = "cpu",
        class_names: dict[int, str] | None = None,
        water_polygon_enu: Sequence[Point] | None = None,
        geolocate: Callable[[Detection], Point | None] | None = None,
        emit_behavioral_alerts: bool = True,
        model: Any | None = None,
    ) -> None:
        if model_path is None and model is None:
            raise ValueError("model_path is required when no model is injected")
        if imgsz <= 0:
            raise ValueError("imgsz must be positive")
        if frame_stride <= 0:
            raise ValueError("frame_stride must be positive")
        if not 0.0 <= conf_threshold <= 1.0:
            raise ValueError("conf_threshold must be in [0, 1]")
        if not 0.0 <= iou_threshold <= 1.0:
            raise ValueError("iou_threshold must be in [0, 1]")
        if water_polygon_enu is not None and len(water_polygon_enu) < 3:
            raise ValueError("water_polygon_enu needs at least three points")

        self.model_path = model_path
        self.imgsz = imgsz
        self.frame_stride = frame_stride
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.device = device
        self.class_names = class_names or {}
        self.water_polygon_enu = (
            tuple(water_polygon_enu) if water_polygon_enu is not None else None
        )
        self.geolocate = geolocate
        self.emit_behavioral_alerts = emit_behavioral_alerts
        self._model = model
        self._frame_counter = 0

    # ------------------------------------------------------------------
    # Model loading and parsing
    # ------------------------------------------------------------------
    def _load_model(self) -> Any:
        try:
            from ultralytics import YOLO  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - depends on the machine
            raise UltralyticsNotInstalledError(
                "Ultralytics is not installed; install the optional 'ultralytics' "
                "package or inject a model for tests."
            ) from exc
        assert self.model_path is not None
        self._model = YOLO(self.model_path)
        return self._model

    def _name_for(self, class_id: int, result: Any) -> str:
        names = getattr(result, "names", None)
        if isinstance(names, dict):
            return str(names.get(class_id, class_id))
        if isinstance(names, (list, tuple)) and 0 <= class_id < len(names):
            return str(names[class_id])
        return self.class_names.get(class_id, str(class_id))

    def _parse(self, result: Any, drone_id: str, frame_ts: float) -> list[Detection]:
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            return []
        xyxy = _to_numpy(boxes.xyxy)
        confidences = _to_numpy(boxes.conf)
        classes = _to_numpy(boxes.cls).astype(int)
        detections: list[Detection] = []
        for (x1, y1, x2, y2), confidence, class_id in zip(
            xyxy, confidences, classes, strict=True
        ):
            detections.append(
                Detection(
                    drone_id=drone_id,
                    frame_ts=frame_ts,
                    cls=self._name_for(int(class_id), result),
                    conf=float(np.clip(confidence, 0.0, 1.0)),
                    bbox_xyxy=(float(x1), float(y1), float(x2), float(y2)),
                    uv=((float(x1) + float(x2)) / 2.0, (float(y1) + float(y2)) / 2.0),
                )
            )
        return detections

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------
    def detect(
        self,
        image: Image,
        *,
        drone_id: str,
        frame_ts: float,
    ) -> list[Detection]:
        """Run the detector on one frame; skipped frames return ``[]``."""
        stride_index = self._frame_counter
        self._frame_counter += 1
        if stride_index % self.frame_stride != 0:
            return []

        model = self._model if self._model is not None else self._load_model()
        results = model.predict(
            source=image,
            imgsz=self.imgsz,
            conf=self.conf_threshold,
            iou=self.iou_threshold,
            device=self.device,
            verbose=False,
        )
        if not results:
            return []
        detections = self._parse(results[0], drone_id, frame_ts)

        if (
            self.emit_behavioral_alerts
            and self.water_polygon_enu is not None
            and self.geolocate is not None
        ):
            detections.extend(
                derive_drowning_person(
                    detections,
                    water_polygon=self.water_polygon_enu,
                    geolocate=self.geolocate,
                )
            )
        return detections
