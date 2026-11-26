"""Task 2.1 — fleet registry and world configuration.

The registry is a safety artifact, not a convenience file: a drone that
claims a capability it does not have is rejected at startup.  These tests
load the shipped configuration, exercise ``Fleet.find`` and then inject one
contradiction at a time to prove each one is refused with a clear message.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aegis.contracts import DroneRole, PositionSource
from aegis.core.fleet_registry import (
    FleetConfigError,
    load_fleet_registry,
)
from aegis.core.world_config import (
    WorldConfigError,
    load_geofence,
    load_shoreline,
    load_world_config,
    load_zones,
    point_in_polygon,
)

REGISTRY = Path("config/fleet_registry.yaml")


def _inline_capabilities(**overrides: Any) -> dict[str, Any]:
    """A valid outdoor capability mapping, with targeted overrides."""
    capabilities: dict[str, Any] = {
        "position_source": "sim_truth",
        "has_gps": True,
        "has_baro": True,
        "has_optical_flow": False,
        "has_tof": False,
        "has_imu": True,
        "camera": None,
        "has_payload_drop": False,
        "has_tow_hook": False,
        "supports": ["arm", "takeoff", "goto_local", "rtl", "land", "kill"],
        "max_speed_ms": 12.0,
        "energy": None,
    }
    capabilities.update(overrides)
    return capabilities


def _entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "role": "ROLE_SCOUT",
        "adapter": "sim_lite",
        "home": [0.0, 0.0, 0.0],
        "capabilities": _inline_capabilities(),
    }
    entry.update(overrides)
    return entry


def _write_registry(tmp_path: Path, entries: dict[str, Any]) -> Path:
    path = tmp_path / "fleet_registry.yaml"
    path.write_text(yaml.safe_dump(entries), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# The shipped configuration
# ---------------------------------------------------------------------------
def test_shipped_registry_loads_the_expected_fleet() -> None:
    fleet = load_fleet_registry(REGISTRY)

    assert fleet.drone_ids == ("ESP32_01", "RESCUE_01", "SCOUT_01", "SCOUT_02")
    assert len(fleet) == 4
    assert "SCOUT_01" in fleet
    assert fleet.get("NOPE") is None
    with pytest.raises(KeyError):
        fleet["NOPE"]

    assert fleet["SCOUT_01"].role is DroneRole.ROLE_SCOUT
    assert fleet["RESCUE_01"].role is DroneRole.ROLE_RESCUE
    assert fleet["ESP32_01"].role is DroneRole.ROLE_SCOUT_INDOOR
    assert fleet["ESP32_01"].adapter == "esp32_udp"
    assert fleet["ESP32_01"].endpoint is not None
    assert fleet["ESP32_01"].endpoint.port == 8888
    assert fleet["SCOUT_01"].endpoint is None


def test_indoor_esp32_declares_only_what_it_really_has() -> None:
    capabilities = load_fleet_registry(REGISTRY)["ESP32_01"].capabilities

    assert capabilities.position_source is PositionSource.NONE
    assert capabilities.has_gps is False
    assert capabilities.has_baro is False
    assert capabilities.has_tof is False
    assert capabilities.has_optical_flow is False
    assert capabilities.has_imu is True
    assert capabilities.has_payload_drop is False
    assert capabilities.has_tow_hook is False
    assert "attitude_target" in capabilities.supports
    assert "goto_local" not in capabilities.supports
    assert "takeoff" not in capabilities.supports


def test_profile_capabilities_are_resolved_from_disk() -> None:
    fleet = load_fleet_registry(REGISTRY)

    scout = fleet["SCOUT_01"].capabilities
    rescue = fleet["RESCUE_01"].capabilities

    assert scout.has_payload_drop is False
    assert scout.camera is not None
    assert scout.camera.intrinsics_file == "config/cam_sim_scout.yaml"
    assert rescue.has_payload_drop is True
    assert rescue.has_tow_hook is True
    assert {"release_payload", "start_tow", "stop_tow"} <= rescue.supports
    assert rescue.max_speed_ms < scout.max_speed_ms


def test_find_filters_by_role_and_required_capabilities() -> None:
    fleet = load_fleet_registry(REGISTRY)

    assert [entry.drone_id for entry in fleet.find(role=DroneRole.ROLE_SCOUT)] == [
        "SCOUT_01",
        "SCOUT_02",
    ]
    assert [
        entry.drone_id
        for entry in fleet.find(
            role=DroneRole.ROLE_RESCUE,
            requires=["has_tow_hook", "start_tow"],
        )
    ] == ["RESCUE_01"]
    assert [
        entry.drone_id for entry in fleet.find(requires=["goto_local"])
    ] == ["RESCUE_01", "SCOUT_01", "SCOUT_02"]
    assert [
        entry.drone_id for entry in fleet.find(requires=["camera"])
    ] == ["ESP32_01", "RESCUE_01", "SCOUT_01", "SCOUT_02"]
    assert [
        entry.drone_id for entry in fleet.find(requires=["has_gps"])
    ] == ["RESCUE_01", "SCOUT_01", "SCOUT_02"]
    assert [
        entry.drone_id for entry in fleet.find(requires=["goto_local", "has_tow_hook"])
    ] == ["RESCUE_01"]
    assert fleet.find(requires=["has_gps", "mjpeg_video"]) == []
    assert fleet.find(requires=["not_a_capability"]) == []


def test_find_is_deterministically_ordered() -> None:
    fleet = load_fleet_registry(REGISTRY)
    first = [entry.drone_id for entry in fleet.find()]
    second = [entry.drone_id for entry in fleet.find()]
    assert first == second == sorted(first)


# ---------------------------------------------------------------------------
# Rejected registries (one injected contradiction each)
# ---------------------------------------------------------------------------
def test_rejects_tow_hook_without_payload_drop(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {
            "BAD_01": _entry(
                capabilities=_inline_capabilities(
                    has_tow_hook=True,
                    has_payload_drop=False,
                )
            )
        },
    )
    with pytest.raises(FleetConfigError, match="has_tow_hook requires has_payload_drop"):
        load_fleet_registry(path)


def test_rejects_indoor_entry_that_claims_gps(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {
            "BAD_01": _entry(
                adapter="esp32_udp",
                endpoint={"ip": "192.168.4.1", "port": 8888},
                capabilities=_inline_capabilities(
                    position_source="none",
                    has_gps=True,
                    supports=["attitude_target", "kill"],
                ),
            )
        },
    )
    with pytest.raises(FleetConfigError, match="incompatible with has_gps=True"):
        load_fleet_registry(path)


def test_rejects_rescue_without_payload_drop(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {
            "BAD_01": _entry(
                role="ROLE_RESCUE",
                capabilities=_inline_capabilities(has_payload_drop=False),
            )
        },
    )
    with pytest.raises(FleetConfigError, match="ROLE_RESCUE requires has_payload_drop"):
        load_fleet_registry(path)


def test_rejects_esp32_entry_without_endpoint(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {
            "BAD_01": _entry(
                adapter="esp32_udp",
                capabilities=_inline_capabilities(
                    position_source="none",
                    has_gps=False,
                    supports=["attitude_target", "kill"],
                ),
            )
        },
    )
    with pytest.raises(FleetConfigError, match="requires an endpoint"):
        load_fleet_registry(path)


def test_rejects_hardware_endpoint_on_a_simulated_drone(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {"BAD_01": _entry(endpoint={"ip": "10.0.0.1", "port": 8888})},
    )
    with pytest.raises(FleetConfigError, match="only valid for hardware adapters"):
        load_fleet_registry(path)


def test_rejects_negative_home_altitude(tmp_path: Path) -> None:
    path = _write_registry(tmp_path, {"BAD_01": _entry(home=[0.0, 0.0, -3.0])})
    with pytest.raises(FleetConfigError, match="home altitude cannot be negative"):
        load_fleet_registry(path)


def test_rejects_positionless_drone_that_claims_goto(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {
            "BAD_01": _entry(
                adapter="esp32_udp",
                endpoint={"ip": "192.168.4.1", "port": 8888},
                capabilities=_inline_capabilities(
                    position_source="none",
                    has_gps=False,
                    supports=["goto_local", "kill"],
                ),
            )
        },
    )
    with pytest.raises(FleetConfigError, match="position_source='none' cannot declare"):
        load_fleet_registry(path)


def test_rejects_entry_without_capabilities(tmp_path: Path) -> None:
    entry = _entry()
    del entry["capabilities"]
    path = _write_registry(tmp_path, {"BAD_01": entry})
    with pytest.raises(FleetConfigError, match="needs a 'capabilities' mapping"):
        load_fleet_registry(path)


def test_rejects_unknown_profile(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {"BAD_01": _entry(capabilities={"profile": "does_not_exist"})},
    )
    with pytest.raises(FleetConfigError, match="config file not found"):
        load_fleet_registry(path)


def test_rejects_profile_name_path_traversal(tmp_path: Path) -> None:
    path = _write_registry(
        tmp_path,
        {"BAD_01": _entry(capabilities={"profile": "../secrets"})},
    )
    with pytest.raises(FleetConfigError, match="invalid capability profile name"):
        load_fleet_registry(path)


def test_rejects_missing_registry_file(tmp_path: Path) -> None:
    with pytest.raises(FleetConfigError, match="config file not found"):
        load_fleet_registry(tmp_path / "missing.yaml")


def test_rejects_empty_registry(tmp_path: Path) -> None:
    path = tmp_path / "fleet_registry.yaml"
    path.write_text("{}\n", encoding="utf-8")
    with pytest.raises(FleetConfigError, match="fleet registry is empty"):
        load_fleet_registry(path)


# ---------------------------------------------------------------------------
# World configuration
# ---------------------------------------------------------------------------
def test_zones_geofence_and_shoreline_load_together() -> None:
    world = load_world_config()

    zone = world.zones.get("EAST_COAST_A")
    assert zone is not None
    assert len(zone.polygon_enu) >= 3
    assert world.zones.get("NOPE") is None

    fence = world.geofence
    assert fence.max_alt_m > fence.min_alt_m
    assert fence.contains_3d(100.0, 100.0, 30.0)
    assert not fence.contains_3d(5000.0, 100.0, 30.0)
    assert not fence.contains_3d(100.0, 100.0, fence.max_alt_m + 1.0)
    assert not fence.contains_3d(100.0, 100.0, -1.0)


def test_shoreline_only_offers_usable_access_points() -> None:
    shoreline = load_shoreline()

    ids = {point.id for point in shoreline.accessible_points()}
    assert "ACCESS_ALPHA" in ids
    assert "ACCESS_CHARLIE" not in ids

    nearest = shoreline.nearest_accessible(500.0, 240.0)
    assert nearest is not None
    assert nearest.id == "ACCESS_BRAVO"
    assert nearest.access is True


def test_point_in_polygon_handles_inside_and_outside() -> None:
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert point_in_polygon((5.0, 5.0), square)
    assert not point_in_polygon((15.0, 5.0), square)


def test_geofence_rejects_an_inverted_altitude_band(tmp_path: Path) -> None:
    path = tmp_path / "geofence.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "geofence": {
                    "boundary_enu": [[0, 0], [10, 0], [10, 10], [0, 10]],
                    "min_alt_m": 50.0,
                    "max_alt_m": 10.0,
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(WorldConfigError, match="min_alt_m cannot exceed max_alt_m"):
        load_geofence(path)


def test_zones_reject_a_degenerate_polygon(tmp_path: Path) -> None:
    path = tmp_path / "zones.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "zones": {
                    "DEGENERATE": {
                        "polygon_enu": [[0.0, 0.0], [1.0, 1.0], [0.0, 0.0]],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(WorldConfigError, match="at least three distinct vertices"):
        load_zones(path)
