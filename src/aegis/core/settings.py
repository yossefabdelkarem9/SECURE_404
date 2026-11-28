"""Typed system settings and profile overlay loader (spec §2.1, A5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from aegis.contracts import ApprovalLevel, Frozen

from .yaml_io import read_yaml_mapping

__all__ = [
    "DEFAULT_PROFILES_DIR",
    "DEFAULT_SETTINGS_PATH",
    "BusSettings",
    "ClockSettings",
    "CloudLlmSettings",
    "ConfirmSettings",
    "DetectorSettings",
    "LlmSettings",
    "OllamaSettings",
    "PerceptionSettings",
    "PlanningSectionSettings",
    "ProfileName",
    "SafetySettings",
    "StorageSettings",
    "SystemSettings",
    "load_system_settings",
]

ProfileName = Literal["sim_lite", "sim_full", "hil_indoor", "field"]
DEFAULT_SETTINGS_PATH = Path("config/system_settings.yaml")
DEFAULT_PROFILES_DIR = Path("config/profiles")


class PlanningSectionSettings(Frozen):
    """Deterministic plan-compiler defaults from ``system_settings.yaml``."""

    min_alt_m: float = Field(default=10.0, gt=0.0)
    max_alt_m: float = Field(default=60.0, gt=0.0)
    coverage_altitude_m: float = Field(default=25.0, gt=0.0)
    coverage_overlap: float = Field(default=0.2, ge=0.0, lt=1.0)
    coverage_speed_ms: float = Field(default=5.0, gt=0.0)
    min_scouts: int = Field(default=1, ge=1)
    max_scouts: int = Field(default=3, ge=1)
    max_area_m2: float = Field(default=250_000.0, gt=0.0)
    drop_alt_m: float = Field(default=3.0, gt=0.0)
    hold_s: float = Field(default=30.0, gt=0.0)
    approval_level: ApprovalLevel = ApprovalLevel.L1
    geofence_name: str = Field(default="default", min_length=1)
    system_area_m: float = Field(default=20.0, gt=0.0)
    orbit_radius_fraction: float = Field(default=0.8, gt=0.0, le=1.0)


class BusSettings(Frozen):
    """Event bus backend configuration."""

    backend: Literal["inproc", "mqtt"] = "inproc"


class ClockSettings(Frozen):
    """Clock mode and virtual time-scale."""

    mode: Literal["sim", "real"] = "sim"
    time_scale: float = Field(default=5.0, gt=0.0)


class OllamaSettings(Frozen):
    """Local Ollama provider settings."""

    host: str = Field(default="http://localhost:11434", min_length=1)
    model: str = Field(default="qwen2.5:3b-instruct", min_length=1)
    num_ctx: int = Field(default=4096, ge=256)


class CloudLlmSettings(Frozen):
    """Cloud fallback LLM provider settings."""

    provider: str = Field(default="gemini", min_length=1)
    model: str = Field(default="gemini-2.5-flash", min_length=1)
    api_key_env: str = Field(default="GEMINI_API_KEY", min_length=1)


class LlmSettings(Frozen):
    """LLM policy and provider configuration."""

    provider: Literal["ollama", "cloud", "mock"] = "mock"
    policy: Literal["local_only", "cloud_only", "local_first_cloud_fallback"] = (
        "local_first_cloud_fallback"
    )
    temperature: float = Field(default=0.0, ge=0.0, le=0.0)
    max_retries: int = Field(default=2, ge=0)
    ollama: OllamaSettings = Field(default_factory=OllamaSettings)
    cloud: CloudLlmSettings = Field(default_factory=CloudLlmSettings)


class DetectorSettings(Frozen):
    """Object detector configuration."""

    name: str = Field(default="yolo", min_length=1)
    weights: str = Field(default="models/aerial_sar_n.pt", min_length=1)
    imgsz: int = Field(default=480, ge=64)
    frame_stride: int = Field(default=2, ge=1)


class ConfirmSettings(Frozen):
    """N-of-M target confirmation parameters."""

    n: int = Field(default=5, ge=1)
    m: int = Field(default=8, ge=1)
    min_conf: float = Field(default=0.8, ge=0.0, le=1.0)
    max_sigma_m: float = Field(default=3.0, gt=0.0)


class PerceptionSettings(Frozen):
    """Perception pipeline configuration."""

    source: Literal["ground_truth_fov", "video_replay", "live_camera"] = (
        "ground_truth_fov"
    )
    detector: DetectorSettings = Field(default_factory=DetectorSettings)
    tracker: str = Field(default="botsort", min_length=1)
    confirm: ConfirmSettings = Field(default_factory=ConfirmSettings)


class SafetySettings(Frozen):
    """Safety supervisor settings."""

    geofence: str = Field(default="config/geofence.yaml", min_length=1)
    link_hold_s: float = Field(default=2.0, gt=0.0)
    link_rtl_s: float = Field(default=10.0, gt=0.0)
    batt_reserve_pct: float = Field(default=20.0, ge=0.0, lt=100.0)


class StorageSettings(Frozen):
    """SQLite storage settings."""

    dir: str = Field(default="storage", min_length=1)
    telemetry_hz_stored: float = Field(default=5.0, gt=0.0)


class SystemSettings(Frozen):
    """Top-level configuration validated against ``config/system_settings.yaml``."""

    profile: ProfileName = "sim_lite"
    autonomy_level: ApprovalLevel = ApprovalLevel.L1
    planning: PlanningSectionSettings = Field(default_factory=PlanningSectionSettings)
    bus: BusSettings = Field(default_factory=BusSettings)
    clock: ClockSettings = Field(default_factory=ClockSettings)
    llm: LlmSettings = Field(default_factory=LlmSettings)
    perception: PerceptionSettings = Field(default_factory=PerceptionSettings)
    safety: SafetySettings = Field(default_factory=SafetySettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_system_settings(
    path: str | Path = DEFAULT_SETTINGS_PATH,
    *,
    profile: ProfileName | str | None = None,
    profiles_dir: str | Path = DEFAULT_PROFILES_DIR,
) -> SystemSettings:
    """Load ``system_settings.yaml`` and apply an optional profile overlay."""
    data = read_yaml_mapping(path)
    chosen_profile = profile if profile is not None else data.get("profile", "sim_lite")
    if not isinstance(chosen_profile, str) or not chosen_profile.strip():
        raise ValueError("profile must be a non-empty string")
    if "/" in chosen_profile or "\\" in chosen_profile or ".." in chosen_profile:
        raise ValueError(f"invalid profile name {chosen_profile!r}")

    overlay_path = Path(profiles_dir) / f"{chosen_profile}.yaml"
    if overlay_path.exists():
        overlay = read_yaml_mapping(overlay_path)
        data = _deep_merge(data, overlay)
    if profile is not None:
        data["profile"] = profile
    return SystemSettings.model_validate(data)
