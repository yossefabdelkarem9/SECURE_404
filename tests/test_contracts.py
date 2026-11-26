"""Contract tests for Task 1.2.

The suite proves the three global guarantees (closed-world, immutable,
finite) plus the domain-specific invariants: closed event/action vocabularies,
coordinate-free LLM intents, hardware-honest capabilities and bounded plans.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aegis.contracts import (
    CONTRACT_MODELS,
    Ack,
    AckStatus,
    ActionType,
    AreaKind,
    AreaRef,
    CameraSpec,
    Capabilities,
    Detection,
    DroneRole,
    EnergySpec,
    Envelope,
    EventType,
    Frozen,
    IntentType,
    MissionIntent,
    MissionPlan,
    MissionType,
    OnDetection,
    PositionSource,
    RescueStep,
    TargetClass,
    TargetEstimate,
    Telemetry,
    UnsupportedCapability,
    Vec3,
    export_schemas,
)

UUID7 = "0193f0a0-0000-7000-8000-000000000000"
UUID4 = "6ba7b810-9dad-41d1-80b4-00c04fd430c8"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = PROJECT_ROOT / "docs" / "schemas"


def _envelope_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": UUID7,
        "seq": 0,
        "ts_utc": "2026-11-21T12:00:00+00:00",
        "ts_mono": 0.0,
        "source": "ORCHESTRATOR",
        "type": "MISSION_STATE_CHANGED",
        "payload": {},
    }
    payload.update(overrides)
    return payload


def _telemetry_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "drone_id": "SCOUT_01",
        "ts_mono": 12.5,
        "pos_enu": {"e": 10.0, "n": 20.0, "u": 25.0},
        "vel_enu": None,
        "quat_wb": (0.0, 0.0, 0.0, 1.0),
        "battery_pct": 80.0,
        "battery_v": 12.4,
        "state": "HOVERING",
        "link_rssi": -55.0,
        "health": {"imu": True},
    }
    payload.update(overrides)
    return payload


def _plan_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "3.0",
        "mission_id": "OP-20261121-0001",
        "command_raw": "امسح الساحل الشرقي ولو في حد بيغرق ابعت إنقاذ",
        "mission_type": "ISR_AND_SAR",
        "area": {
            "zone_id": "EAST_COAST_A",
            "polygon_enu": [[0, 0], [400, 0], [400, 250], [0, 250]],
        },
        "constraints": {
            "min_alt_m": 15,
            "max_alt_m": 40,
            "geofence": "default",
            "approval_level": "L1",
        },
        "coverage": {
            "altitude_m": 25,
            "overlap": 0.2,
            "speed_ms": 5,
            "min_scouts": 1,
            "max_scouts": 3,
        },
        "steps": [
            {"id": 1, "action": "TAKEOFF", "params": {"alt_m": 25}},
            {"id": 2, "action": "GRID_SCAN", "params": {"sector": "AUTO"}},
            {"id": 3, "action": "RETURN_TO_LAUNCH", "params": {}},
        ],
        "incident_rules": [
            {
                "id": "R1",
                "target_class": "drowning_person",
                "confirm": {"min_conf": 0.8, "n_of_m": [5, 8], "max_sigma_m": 3.0},
                "scout_action": "HOVER_AND_TRACK",
                "dispatch": {
                    "required_role": "ROLE_RESCUE",
                    "sequence": [
                        "FLY_TO_TARGET",
                        "DROP_FLOTATION",
                        "TOW_TO_SHORE",
                        "RELEASE_LINE",
                    ],
                    "drop_alt_m": 3,
                    "approval": "REQUIRED",
                },
                "notify": ["DISPATCH_GROUND_TEAM"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def _capabilities_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "position_source": "none",
        "has_gps": False,
        "has_baro": False,
        "has_optical_flow": False,
        "has_tof": False,
        "has_imu": True,
        "camera": {
            "width": 640,
            "height": 480,
            "fps": 15,
            "hfov_deg": 65,
            "tilt_down_deg": 0,
            "intrinsics_file": "config/cam_esp32.yaml",
        },
        "has_payload_drop": False,
        "has_tow_hook": False,
        "supports": [
            "attitude_target",
            "kill",
            "rtl_descend",
            "telemetry_attitude",
            "mjpeg_video",
        ],
        "max_speed_ms": 0.5,
        "energy": {
            "e_cap_wh": 3.0,
            "p_hover_w": 20,
            "p_cruise_w": 24,
            "v_cruise_ms": 0.5,
            "mass_empty_kg": 0.06,
            "thrust_max_n": 1.2,
        },
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Global contract policy
# ---------------------------------------------------------------------------


def test_every_contract_is_frozen_and_closed() -> None:
    for model in CONTRACT_MODELS:
        assert issubclass(model, Frozen)
        assert model.model_config.get("frozen") is True
        assert model.model_config.get("extra") == "forbid"


def test_vec3_is_enu_and_rejects_extra_fields() -> None:
    vector = Vec3(e=1.0, n=2.0, u=3.0)
    assert (vector.e, vector.n, vector.u) == (1.0, 2.0, 3.0)

    with pytest.raises(ValidationError):
        Vec3.model_validate({"e": 0.0, "n": 0.0, "u": 0.0, "extra": 1})


def test_vec3_is_immutable() -> None:
    vector = Vec3(e=1.0, n=2.0, u=3.0)
    with pytest.raises(ValidationError):
        vector.e = 9.0


def test_vec3_rejects_nan_and_infinity() -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            Vec3(e=bad, n=0.0, u=0.0)


# ---------------------------------------------------------------------------
# Envelope and event catalogue
# ---------------------------------------------------------------------------


def test_envelope_accepts_valid_event() -> None:
    envelope = Envelope.model_validate(_envelope_payload())
    assert envelope.schema_version == "3.0"
    assert envelope.type is EventType.MISSION_STATE_CHANGED
    assert envelope.seq == 0


def test_envelope_rejects_unknown_event_type() -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate(_envelope_payload(type="NOT_A_REAL_EVENT"))


def test_envelope_rejects_non_v7_uuid() -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate(_envelope_payload(event_id=UUID4))


def test_envelope_rejects_non_utc_timestamp() -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate(_envelope_payload(ts_utc="2026-11-21T12:00:00+02:00"))


def test_envelope_rejects_invalid_timestamp_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate(_envelope_payload(ts_utc="not-a-timestamp"))
    with pytest.raises(ValidationError):
        Envelope.model_validate(_envelope_payload(unexpected="field"))


def test_envelope_is_immutable() -> None:
    envelope = Envelope.model_validate(_envelope_payload())
    with pytest.raises(ValidationError):
        envelope.seq = 99


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


def test_telemetry_accepts_valid_sample() -> None:
    telemetry = Telemetry.model_validate(_telemetry_payload())
    assert telemetry.drone_id == "SCOUT_01"
    assert telemetry.pos_enu == Vec3(e=10.0, n=20.0, u=25.0)
    assert telemetry.health["imu"] is True


def test_telemetry_allows_missing_position_source() -> None:
    telemetry = Telemetry.model_validate(
        _telemetry_payload(pos_enu=None, vel_enu=None, battery_pct=None, link_rssi=None)
    )
    assert telemetry.pos_enu is None
    assert telemetry.battery_pct is None


def test_telemetry_rejects_out_of_range_battery_and_time() -> None:
    with pytest.raises(ValidationError):
        Telemetry.model_validate(_telemetry_payload(battery_pct=101))
    with pytest.raises(ValidationError):
        Telemetry.model_validate(_telemetry_payload(ts_mono=-1))


def test_telemetry_rejects_extra_fields_and_mutation() -> None:
    with pytest.raises(ValidationError):
        Telemetry.model_validate(_telemetry_payload(unexpected=True))
    telemetry = Telemetry.model_validate(_telemetry_payload())
    with pytest.raises(ValidationError):
        telemetry.state = "TRANSIT"


# ---------------------------------------------------------------------------
# Perception contracts
# ---------------------------------------------------------------------------


def test_detection_accepts_pixel_only_output() -> None:
    detection = Detection(
        drone_id="SCOUT_01",
        frame_ts=4.2,
        cls="swimmer",
        conf=0.91,
        bbox_xyxy=(10.0, 20.0, 40.0, 70.0),
        track_id=3,
        uv=(25.0, 45.0),
    )
    assert detection.uv == (25.0, 45.0)
    assert detection.bbox_xyxy == (10.0, 20.0, 40.0, 70.0)


def test_detection_rejects_invalid_bbox_and_confidence() -> None:
    with pytest.raises(ValidationError):
        Detection(
            drone_id="SCOUT_01",
            frame_ts=1.0,
            cls="person",
            conf=0.9,
            bbox_xyxy=(50.0, 20.0, 10.0, 70.0),
            uv=(25.0, 45.0),
        )
    with pytest.raises(ValidationError):
        Detection(
            drone_id="SCOUT_01",
            frame_ts=1.0,
            cls="person",
            conf=1.1,
            bbox_xyxy=(10.0, 20.0, 40.0, 70.0),
            uv=(25.0, 45.0),
        )


def test_detection_rejects_extra_fields_and_mutation() -> None:
    payload = {
        "drone_id": "SCOUT_01",
        "frame_ts": 1.0,
        "cls": "person",
        "conf": 0.9,
        "bbox_xyxy": [10.0, 20.0, 40.0, 70.0],
        "uv": [25.0, 45.0],
        "extra": 1,
    }
    with pytest.raises(ValidationError):
        Detection.model_validate(payload)
    detection = Detection.model_validate({k: v for k, v in payload.items() if k != "extra"})
    with pytest.raises(ValidationError):
        detection.conf = 0.1


def test_target_estimate_carries_uncertainty_and_drift() -> None:
    estimate = TargetEstimate(
        target_id="TGT-1",
        cls="drowning_person",
        pos_enu=Vec3(e=120.0, n=80.0, u=0.0),
        vel_enu=Vec3(e=0.4, n=-0.1, u=0.0),
        sigma_m=2.4,
        hits=5,
        window=8,
        confirmed=True,
        last_seen=42.0,
        reporters=["SCOUT_01", "SCOUT_02"],
        snapshot_path="storage/snapshots/TGT-1.jpg",
    )
    assert estimate.sigma_m == 2.4
    assert estimate.vel_enu is not None
    assert estimate.vel_enu.n == -0.1


def test_target_estimate_rejects_inconsistent_hits() -> None:
    with pytest.raises(ValidationError):
        TargetEstimate(
            target_id="TGT-1",
            cls="person",
            pos_enu=Vec3(e=0.0, n=0.0, u=0.0),
            vel_enu=None,
            sigma_m=1.0,
            hits=9,
            window=8,
            confirmed=False,
            last_seen=1.0,
            reporters=["SCOUT_01"],
        )


def test_target_estimate_requires_reporters_and_valid_sigma() -> None:
    with pytest.raises(ValidationError):
        TargetEstimate(
            target_id="TGT-1",
            cls="person",
            pos_enu=Vec3(e=0.0, n=0.0, u=0.0),
            vel_enu=None,
            sigma_m=1.0,
            hits=1,
            window=8,
            confirmed=False,
            last_seen=1.0,
            reporters=[],
        )
    with pytest.raises(ValidationError):
        TargetEstimate(
            target_id="TGT-1",
            cls="person",
            pos_enu=Vec3(e=0.0, n=0.0, u=0.0),
            vel_enu=None,
            sigma_m=-1.0,
            hits=1,
            window=8,
            confirmed=False,
            last_seen=1.0,
            reporters=["SCOUT_01"],
        )


# ---------------------------------------------------------------------------
# LLM intent isolation
# ---------------------------------------------------------------------------


def test_mission_intent_is_valid_and_coordinate_free() -> None:
    intent = MissionIntent(
        intent=IntentType.SAR,
        area=AreaRef(kind=AreaKind.NAMED_ZONE, name="EAST_COAST_A"),
        targets=[TargetClass.DROWNING_PERSON],
        on_detection=OnDetection.DISPATCH_RESCUE,
    )
    assert intent.intent is IntentType.SAR
    assert intent.area.name == "EAST_COAST_A"

    forbidden = {
        "e",
        "n",
        "u",
        "lat",
        "lon",
        "alt",
        "altitude",
        "polygon",
        "polygon_enu",
        "coords",
        "coordinates",
    }
    assert forbidden.isdisjoint(MissionIntent.model_fields)


def test_mission_intent_rejects_invalid_enums_and_named_zone_without_name() -> None:
    with pytest.raises(ValidationError):
        MissionIntent.model_validate(
            {"intent": "INVALID", "area": {"kind": "unspecified"}}
        )
    with pytest.raises(ValidationError):
        MissionIntent.model_validate(
            {
                "intent": "SAR",
                "area": {"kind": "named_zone"},
            }
        )
    with pytest.raises(ValidationError):
        MissionIntent.model_validate(
            {
                "intent": "SAR",
                "area": {"kind": "named_zone", "name": "EAST_COAST_A"},
                "targets": ["submarine"],
            }
        )
    with pytest.raises(ValidationError):
        MissionIntent.model_validate(
            {
                "intent": "SAR",
                "area": {"kind": "named_zone", "name": "EAST_COAST_A"},
                "on_detection": "NUKE",
            }
        )


def test_mission_intent_allows_unspecified_area_for_clarification() -> None:
    intent = MissionIntent(
        intent=IntentType.STATUS_QUERY,
        area=AreaRef(kind=AreaKind.UNSPECIFIED),
        clarification="أي منطقة تقصد؟",
    )
    assert intent.area.name is None
    assert intent.clarification is not None


def test_mission_intent_rejects_extra_fields_and_mutation() -> None:
    with pytest.raises(ValidationError):
        MissionIntent.model_validate(
            {
                "intent": "SAR",
                "area": {"kind": "named_zone", "name": "EAST_COAST_A"},
                "coordinates": [1, 2],
            }
        )
    intent = MissionIntent(
        intent=IntentType.SAR,
        area=AreaRef(kind=AreaKind.NAMED_ZONE, name="EAST_COAST_A"),
    )
    with pytest.raises(ValidationError):
        intent.want_report = False


# ---------------------------------------------------------------------------
# Mission plan and closed action vocabularies
# ---------------------------------------------------------------------------


def test_mission_plan_accepts_spec_example() -> None:
    plan = MissionPlan.model_validate(_plan_payload())
    assert plan.mission_type is MissionType.ISR_AND_SAR
    assert plan.steps[1].action is ActionType.GRID_SCAN
    assert plan.area.polygon_enu[0] == (0.0, 0.0)
    assert plan.incident_rules[0].confirm.n_of_m == (5, 8)
    assert plan.incident_rules[0].dispatch is not None
    assert plan.incident_rules[0].dispatch.required_role is DroneRole.ROLE_RESCUE


def test_mission_plan_json_roundtrip() -> None:
    plan = MissionPlan.model_validate(_plan_payload())
    restored = MissionPlan.model_validate(plan.model_dump(mode="json"))
    assert restored == plan


def test_rescue_step_vocabulary_is_closed_and_complete() -> None:
    assert {step.value for step in RescueStep} == {
        "FLY_TO_TARGET",
        "DROP_FLOTATION",
        "TOW_TO_SHORE",
        "RELEASE_LINE",
    }
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                incident_rules=[
                    {
                        "id": "R1",
                        "target_class": "drowning_person",
                        "confirm": {"min_conf": 0.8, "n_of_m": [5, 8], "max_sigma_m": 3.0},
                        "scout_action": "HOVER_AND_TRACK",
                        "dispatch": {
                            "required_role": "ROLE_RESCUE",
                            "sequence": ["FLY_TO_TARGET", "TELEPORT_TARGET"],
                            "drop_alt_m": 3,
                            "approval": "REQUIRED",
                        },
                    }
                ]
            )
        )


def test_plan_rejects_unknown_action_and_approval_level() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(steps=[{"id": 1, "action": "DO_A_BARREL_ROLL"}])
        )
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                constraints={
                    "min_alt_m": 15,
                    "max_alt_m": 40,
                    "geofence": "default",
                    "approval_level": "L9",
                }
            )
        )


def test_plan_area_requires_a_real_polygon() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(area={"zone_id": "EAST_COAST_A", "polygon_enu": [[0, 0], [1, 1]]})
        )
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                area={
                    "zone_id": "EAST_COAST_A",
                    "polygon_enu": [[0, 0], [0, 0], [1, 1]],
                }
            )
        )


def test_plan_rejects_invalid_altitude_and_coverage_bounds() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                constraints={
                    "min_alt_m": 50,
                    "max_alt_m": 40,
                    "geofence": "default",
                    "approval_level": "L1",
                }
            )
        )
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                coverage={
                    "altitude_m": 25,
                    "overlap": 1.0,
                    "speed_ms": 5,
                    "min_scouts": 1,
                    "max_scouts": 3,
                }
            )
        )
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                coverage={
                    "altitude_m": 25,
                    "overlap": 0.2,
                    "speed_ms": 5,
                    "min_scouts": 4,
                    "max_scouts": 3,
                }
            )
        )


def test_confirm_policy_rejects_invalid_n_of_m() -> None:
    for n_of_m in ([6, 5], [0, 8], [5]):
        with pytest.raises(ValidationError):
            MissionPlan.model_validate(
                _plan_payload(
                    incident_rules=[
                        {
                            "id": "R1",
                            "target_class": "drowning_person",
                            "confirm": {
                                "min_conf": 0.8,
                                "n_of_m": n_of_m,
                                "max_sigma_m": 3.0,
                            },
                            "scout_action": "HOVER_AND_TRACK",
                        }
                    ]
                )
            )


def test_dispatch_sequence_cannot_repeat_a_step() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(
            _plan_payload(
                incident_rules=[
                    {
                        "id": "R1",
                        "target_class": "drowning_person",
                        "confirm": {"min_conf": 0.8, "n_of_m": [5, 8], "max_sigma_m": 3.0},
                        "scout_action": "HOVER_AND_TRACK",
                        "dispatch": {
                            "required_role": "ROLE_RESCUE",
                            "sequence": ["FLY_TO_TARGET", "FLY_TO_TARGET"],
                            "drop_alt_m": 3,
                            "approval": "REQUIRED",
                        },
                    }
                ]
            )
        )


def test_plan_rejects_too_many_steps_and_duplicate_ids() -> None:
    too_many = [
        {"id": index, "action": "GRID_SCAN", "params": {}}
        for index in range(1, 22)
    ]
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(_plan_payload(steps=too_many))

    duplicate = [
        {"id": 1, "action": "TAKEOFF", "params": {}},
        {"id": 1, "action": "RETURN_TO_LAUNCH", "params": {}},
    ]
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(_plan_payload(steps=duplicate))


def test_plan_requires_at_least_one_step() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(_plan_payload(steps=[]))


def test_plan_rejects_extra_fields_and_mutation() -> None:
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(_plan_payload(unexpected="field"))
    plan = MissionPlan.model_validate(_plan_payload())
    with pytest.raises(ValidationError):
        plan.mission_id = "OP-CHANGED"


# ---------------------------------------------------------------------------
# Capabilities and hardware honesty
# ---------------------------------------------------------------------------


def test_esp32_capabilities_are_honest() -> None:
    capabilities = Capabilities.model_validate(_capabilities_payload())
    assert capabilities.position_source is PositionSource.NONE
    assert capabilities.has_gps is False
    assert capabilities.has_payload_drop is False
    assert capabilities.supports == frozenset(
        {
            "attitude_target",
            "kill",
            "rtl_descend",
            "telemetry_attitude",
            "mjpeg_video",
        }
    )


def test_gps_capabilities_are_consistent() -> None:
    capabilities = Capabilities.model_validate(
        _capabilities_payload(position_source="gps", has_gps=True)
    )
    assert capabilities.position_source is PositionSource.GPS
    assert capabilities.has_gps is True


def test_capabilities_reject_dishonest_combinations() -> None:
    with pytest.raises(ValidationError):
        Capabilities.model_validate(
            _capabilities_payload(has_tow_hook=True, has_payload_drop=False)
        )
    with pytest.raises(ValidationError):
        Capabilities.model_validate(_capabilities_payload(has_gps=True))
    with pytest.raises(ValidationError):
        Capabilities.model_validate(
            _capabilities_payload(position_source="gps", has_gps=False)
        )
    with pytest.raises(ValidationError):
        Capabilities.model_validate(_capabilities_payload(supports=["", "kill"]))


def test_capabilities_reject_invalid_camera_and_energy() -> None:
    with pytest.raises(ValidationError):
        CameraSpec(width=640, height=480, fps=15, hfov_deg=180, tilt_down_deg=0)
    with pytest.raises(ValidationError):
        CameraSpec(width=640, height=480, fps=15, hfov_deg=65, tilt_down_deg=91)
    with pytest.raises(ValidationError):
        EnergySpec(
            e_cap_wh=0,
            p_hover_w=20,
            p_cruise_w=24,
            v_cruise_ms=0.5,
            mass_empty_kg=0.06,
            thrust_max_n=1.2,
        )
    with pytest.raises(ValidationError):
        EnergySpec(
            e_cap_wh=3,
            soh=1.5,
            p_hover_w=20,
            p_cruise_w=24,
            v_cruise_ms=0.5,
            mass_empty_kg=0.06,
            thrust_max_n=1.2,
        )


def test_capabilities_reject_extra_fields_and_mutation() -> None:
    with pytest.raises(ValidationError):
        Capabilities.model_validate(_capabilities_payload(laser=True))
    capabilities = Capabilities.model_validate(_capabilities_payload())
    with pytest.raises(ValidationError):
        capabilities.has_gps = True


# ---------------------------------------------------------------------------
# Acknowledgements and errors
# ---------------------------------------------------------------------------


def test_ack_accepts_allowed_statuses() -> None:
    for status in AckStatus:
        ack = Ack(
            command_id="CMD-1",
            drone_id="SCOUT_01",
            status=status,
            ts_mono=1.0,
        )
        assert ack.status is status


def test_ack_rejects_unknown_status_and_missing_time() -> None:
    with pytest.raises(ValidationError):
        Ack.model_validate(
            {"command_id": "CMD-1", "drone_id": "SCOUT_01", "status": "MAYBE", "ts_mono": 1}
        )
    with pytest.raises(ValidationError):
        Ack.model_validate(
            {"command_id": "CMD-1", "drone_id": "SCOUT_01", "status": "OK"}
        )


def test_unsupported_capability_is_explicit() -> None:
    error = UnsupportedCapability(drone_id="ESP32_01", capability="goto_local")
    assert error.drone_id == "ESP32_01"
    assert error.capability == "goto_local"
    assert "goto_local" in str(error)


# ---------------------------------------------------------------------------
# Schema export
# ---------------------------------------------------------------------------


def test_export_schemas_writes_every_contract(tmp_path: Path) -> None:
    paths = export_schemas(tmp_path)
    assert {path.name for path in paths} == {
        f"{model.__name__}.schema.json" for model in CONTRACT_MODELS
    }
    for path in paths:
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False


def test_committed_schemas_are_current(tmp_path: Path) -> None:
    export_schemas(tmp_path)
    for model in CONTRACT_MODELS:
        name = f"{model.__name__}.schema.json"
        generated = json.loads((tmp_path / name).read_text(encoding="utf-8"))
        committed = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
        assert generated == committed, f"{name} is stale; run scripts/export_schemas.py"


def test_envelope_schema_exports_closed_event_enum() -> None:
    schema = json.loads((SCHEMA_DIR / "Envelope.schema.json").read_text(encoding="utf-8"))
    assert set(schema["$defs"]["EventType"]["enum"]) == {
        event.value for event in EventType
    }


def test_mission_intent_schema_has_no_coordinates() -> None:
    schema = json.loads(
        (SCHEMA_DIR / "MissionIntent.schema.json").read_text(encoding="utf-8")
    )
    assert set(schema["properties"]) == {
        "intent",
        "area",
        "targets",
        "on_detection",
        "want_report",
        "clarification",
    }
