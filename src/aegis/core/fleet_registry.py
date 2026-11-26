"""Fleet registry: load ``fleet_registry.yaml`` and validate it (spec §7.4).

The registry is the single source of truth for *what each vehicle can do*.
It is validated with Pydantic so a contradictory file fails at startup, not
in mid-flight:

- ``has_tow_hook: true`` without ``has_payload_drop: true`` is rejected by
  :class:`~aegis.contracts.Capabilities` itself;
- ``position_source: none`` with ``has_gps: true`` is rejected;
- a rescue unit without a payload drop is rejected here;
- an ESP32 entry that claims GPS is rejected here;
- ``home`` must be a 3-D ENU point with a non-negative altitude.

``capabilities`` may be written inline or as ``{profile: name}``, resolved
from ``config/capabilities/<name>.yaml``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, Self

from pydantic import Field, model_validator

from aegis.contracts import Capabilities, DroneRole, Frozen, PositionSource

from .yaml_io import YamlConfigError, read_yaml_mapping

__all__ = [
    "DEFAULT_PROFILES_DIR",
    "DEFAULT_REGISTRY_PATH",
    "Endpoint",
    "Fleet",
    "FleetConfigError",
    "FleetEntry",
    "load_fleet_registry",
]

DEFAULT_REGISTRY_PATH = Path("config/fleet_registry.yaml")
DEFAULT_PROFILES_DIR = Path("config/capabilities")

_BOOL_CAPABILITIES = frozenset(
    {
        "has_gps",
        "has_baro",
        "has_optical_flow",
        "has_tof",
        "has_imu",
        "has_payload_drop",
        "has_tow_hook",
    }
)
_OBJECT_CAPABILITIES = frozenset({"camera", "energy"})


class FleetConfigError(YamlConfigError):
    """Raised when the fleet registry is missing, malformed or inconsistent."""


class Endpoint(Frozen):
    """Network endpoint of a real platform (UDP control + video stream)."""

    ip: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    video: str | None = None


class FleetEntry(Frozen):
    """One registered vehicle."""

    drone_id: str = Field(min_length=1)
    role: DroneRole
    adapter: str = Field(min_length=1)
    home: tuple[float, float, float] = (0.0, 0.0, 0.0)
    endpoint: Endpoint | None = None
    capabilities: Capabilities

    @model_validator(mode="after")
    def _validate_entry(self) -> Self:
        if self.home[2] < 0.0:
            raise ValueError(f"{self.drone_id}: home altitude cannot be negative")

        if self.adapter == "esp32_udp":
            if self.endpoint is None:
                raise ValueError(f"{self.drone_id}: esp32_udp requires an endpoint")
            if self.capabilities.has_gps:
                raise ValueError(
                    f"{self.drone_id}: the indoor ESP32 has no GPS; "
                    "has_gps must be false"
                )
        elif self.endpoint is not None:
            raise ValueError(
                f"{self.drone_id}: endpoint is only valid for hardware adapters"
            )

        if (
            self.role is DroneRole.ROLE_RESCUE
            and not self.capabilities.has_payload_drop
        ):
            raise ValueError(
                f"{self.drone_id}: ROLE_RESCUE requires has_payload_drop=true"
            )

        if (
            self.capabilities.position_source is PositionSource.NONE
            and self.capabilities.supports
            & frozenset({"goto_local", "takeoff"})
        ):
            raise ValueError(
                f"{self.drone_id}: position_source='none' cannot declare "
                "goto_local/takeoff (no position feedback)"
            )
        return self


def _satisfies(capabilities: Capabilities, requirement: str) -> bool:
    """Whether a capability set satisfies one ``find`` requirement.

    A requirement is either a boolean capability field (``has_tow_hook``), a
    nullable capability object (``camera``), or an entry in ``supports``
    (``goto_local``).
    """
    if requirement in _BOOL_CAPABILITIES:
        return bool(getattr(capabilities, requirement))
    if requirement in _OBJECT_CAPABILITIES:
        return getattr(capabilities, requirement) is not None
    return requirement in capabilities.supports


class Fleet:
    """Immutable, deterministically ordered collection of fleet entries."""

    def __init__(self, entries: Mapping[str, FleetEntry]) -> None:
        if not entries:
            raise FleetConfigError("fleet registry is empty")
        self._entries: dict[str, FleetEntry] = dict(sorted(entries.items()))

    @property
    def drone_ids(self) -> tuple[str, ...]:
        """Registered drone ids, sorted."""
        return tuple(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, drone_id: object) -> bool:
        return drone_id in self._entries

    def __iter__(self) -> Iterator[FleetEntry]:
        return iter(self._entries.values())

    def __getitem__(self, drone_id: str) -> FleetEntry:
        return self._entries[drone_id]

    def get(self, drone_id: str) -> FleetEntry | None:
        """Return one entry or ``None``."""
        return self._entries.get(drone_id)

    def find(
        self,
        *,
        role: DroneRole | None = None,
        requires: Iterable[str] = (),
    ) -> list[FleetEntry]:
        """Return every vehicle matching ``role`` and all ``requires``.

        ``requires`` accepts both ``supports`` names and capability flags::

            fleet.find(role=DroneRole.ROLE_RESCUE,
                       requires=["start_tow", "has_tow_hook"])

        The result is sorted by ``drone_id`` so dispatch decisions are
        reproducible.
        """
        requirements = tuple(requires)
        return [
            entry
            for entry in self._entries.values()
            if (role is None or entry.role is role)
            and all(_satisfies(entry.capabilities, item) for item in requirements)
        ]


def _load_profile(profiles_dir: Path, name: str) -> dict[str, Any]:
    """Read one capability profile by name (no path traversal)."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise FleetConfigError(f"invalid capability profile name: {name!r}")
    path = profiles_dir / f"{name}.yaml"
    try:
        return read_yaml_mapping(path)
    except YamlConfigError as exc:
        raise FleetConfigError(f"capability profile {name!r}: {exc}") from exc


def load_fleet_registry(
    path: str | Path = DEFAULT_REGISTRY_PATH,
    *,
    profiles_dir: str | Path | None = None,
) -> Fleet:
    """Load, resolve profiles and validate the fleet registry."""
    registry_path = Path(path)
    try:
        raw = read_yaml_mapping(registry_path)
    except YamlConfigError as exc:
        raise FleetConfigError(str(exc)) from exc
    profile_root = (
        Path(profiles_dir)
        if profiles_dir is not None
        else registry_path.parent / DEFAULT_PROFILES_DIR.name
    )

    entries: dict[str, FleetEntry] = {}
    for drone_id, payload in raw.items():
        if not isinstance(payload, dict):
            raise FleetConfigError(
                f"{registry_path}: entry {drone_id!r} must be a mapping"
            )
        data: dict[str, Any] = dict(payload)
        data["drone_id"] = str(drone_id)

        declared = data.get("capabilities")
        if isinstance(declared, dict) and set(declared) == {"profile"}:
            profile_name = declared["profile"]
            if not isinstance(profile_name, str):
                raise FleetConfigError(
                    f"{registry_path}: entry {drone_id!r} has a non-string profile"
                )
            data["capabilities"] = _load_profile(profile_root, profile_name)
        elif not isinstance(declared, dict):
            raise FleetConfigError(
                f"{registry_path}: entry {drone_id!r} needs a 'capabilities' mapping"
            )

        try:
            entries[str(drone_id)] = FleetEntry.model_validate(data)
        except ValueError as exc:
            raise FleetConfigError(
                f"{registry_path}: invalid entry {drone_id!r}: {exc}"
            ) from exc

    return Fleet(entries)
