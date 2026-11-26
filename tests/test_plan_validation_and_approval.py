"""Task 4.2 — deterministic plan compilation, validation and approval.

The tests cover the whole chain:

- ``PlanCompiler`` resolves a gazetteer name to its ENU polygon and emits a
  fixed template; it refuses clarifications, unknown zones and missing drawn
  polygons;
- ``PlanValidator`` runs all twelve checks and rejects adversarial plans for
  each code V-01…V-12;
- ``ApprovalGate`` enforces L0/L1/L2, issues HMAC-SHA256 tokens with a
  60-second TTL, and rejects missing, tampered, expired and mis-bound tokens.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from aegis.cognitive import (
    CHECK_CODES,
    ApprovalError,
    ApprovalGate,
    ApprovalStatus,
    PlanCompilationError,
    PlanValidationError,
    PlanningSettings,
    assert_valid_plan,
    compile_plan,
    decision_event_payload,
    load_planning_settings,
    request_event_payload,
    validate_plan,
)
from aegis.contracts import (
    ActionType,
    ApprovalLevel,
    ApprovalRequirement,
    AreaKind,
    AreaRef,
    DroneRole,
    IncidentRule,
    IntentType,
    MissionIntent,
    MissionPlan,
    MissionType,
    OnDetection,
    PlanArea,
    PlanConstraints,
    PlanStep,
    TargetClass,
)
from aegis.core import (
    ApprovalTokenService,
    Fleet,
    FlightCommand,
    SimClock,
    load_fleet_registry,
    load_shoreline,
    load_zones,
)

DRAWN_RESCUE_POLYGON = [
    (280.0, 180.0),
    (320.0, 180.0),
    (320.0, 220.0),
    (280.0, 220.0),
]


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _intent(
    *,
    intent: IntentType = IntentType.AREA_SEARCH,
    zone: str | None = "EAST_COAST_A",
    targets: tuple[TargetClass, ...] = (),
    on_detection: OnDetection = OnDetection.ALERT_ONLY,
    area_kind: AreaKind = AreaKind.NAMED_ZONE,
    clarification: str | None = None,
) -> MissionIntent:
    name = zone if area_kind is AreaKind.NAMED_ZONE else None
    return MissionIntent(
        intent=intent,
        area=AreaRef(kind=area_kind, name=name),
        targets=list(targets),
        on_detection=on_detection,
        clarification=clarification,
    )


def _golden_plan() -> MissionPlan:
    intent = _intent(
        intent=IntentType.SAR,
        targets=(TargetClass.DROWNING_PERSON,),
        on_detection=OnDetection.DISPATCH_RESCUE,
    )
    return compile_plan(
        intent,
        mission_id="OP-20261126-0001",
        command_raw="امسح الساحل الشرقي ولو في حد بيغرق ابعت إنقاذ",
    )


def _small_rescue_plan() -> MissionPlan:
    intent = _intent(
        intent=IntentType.SAR,
        targets=(TargetClass.DROWNING_PERSON,),
        on_detection=OnDetection.DISPATCH_RESCUE,
        area_kind=AreaKind.DRAWN,
    )
    return compile_plan(
        intent,
        mission_id="OP-SMALL-0001",
        command_raw="ابحث عن غريق في المنطقة اللي رسمتها وابعت إنقاذ",
        drawn_polygon=DRAWN_RESCUE_POLYGON,
    )


def _area_plan() -> MissionPlan:
    intent = _intent(intent=IntentType.AREA_SEARCH, zone="HARBOR_NORTH")
    return compile_plan(
        intent,
        mission_id="OP-AREA-0001",
        command_raw="امسح ميناء الشمال",
    )


def _with(plan: MissionPlan, **updates: Any) -> MissionPlan:
    return plan.model_copy(update=updates)


def _gate(
    plan: MissionPlan | None = None,
    *,
    level: ApprovalLevel | None = None,
    clock: SimClock | None = None,
) -> ApprovalGate:
    return ApprovalGate(
        _golden_plan() if plan is None else plan,
        tokens=ApprovalTokenService("test-secret", ttl_s=60.0),
        clock=SimClock() if clock is None else clock,
        level=level,
    )


# ----------------------------------------------------------------------
# Compiler
# ----------------------------------------------------------------------
def test_compile_golden_sar_command() -> None:
    plan = _golden_plan()
    assert plan.mission_type is MissionType.ISR_AND_SAR
    assert plan.area.zone_id == "EAST_COAST_A"
    zone = load_zones().get("EAST_COAST_A")
    assert zone is not None
    assert plan.area.polygon_enu == [
        (float(east), float(north)) for east, north in zone.polygon_enu
    ]
    assert [step.action for step in plan.steps] == [
        ActionType.TAKEOFF,
        ActionType.GRID_SCAN,
        ActionType.RETURN_TO_LAUNCH,
        ActionType.LAND,
    ]
    assert plan.steps[0].params == {"alt_m": 25.0}
    assert plan.steps[1].params == {"sector": "AUTO"}
    assert plan.coverage.altitude_m == 25.0
    assert plan.coverage.overlap == 0.2
    assert plan.coverage.speed_ms == 5.0
    assert plan.constraints.approval_level is ApprovalLevel.L1
    assert len(plan.incident_rules) == 1
    rule = plan.incident_rules[0]
    assert rule.target_class is TargetClass.DROWNING_PERSON
    assert rule.confirm.n_of_m == (5, 8)
    assert rule.scout_action.value == "HOVER_AND_TRACK"
    assert rule.dispatch is not None
    assert [step.value for step in rule.dispatch.sequence] == [
        "FLY_TO_TARGET",
        "DROP_FLOTATION",
        "TOW_TO_SHORE",
        "RELEASE_LINE",
    ]
    assert rule.dispatch.drop_alt_m == 3.0
    assert rule.dispatch.approval is ApprovalRequirement.REQUIRED
    assert rule.notify == ["DISPATCH_GROUND_TEAM"]


def test_compile_area_search_and_patrol_templates() -> None:
    area = _area_plan()
    assert area.mission_type is MissionType.AREA_SEARCH
    assert area.area.zone_id == "HARBOR_NORTH"
    assert [step.action for step in area.steps] == [
        ActionType.TAKEOFF,
        ActionType.GRID_SCAN,
        ActionType.RETURN_TO_LAUNCH,
        ActionType.LAND,
    ]
    assert area.incident_rules == []

    patrol = compile_plan(
        _intent(intent=IntentType.PATROL),
        mission_id="OP-PATROL",
        command_raw="اعمل دورية على الساحل الشرقي",
    )
    assert patrol.mission_type is MissionType.PATROL

    perimeter = compile_plan(
        _intent(intent=IntentType.PERIMETER_RECON),
        mission_id="OP-PERIMETER",
        command_raw="استطلع محيط الساحل الشرقي",
    )
    assert perimeter.mission_type is MissionType.PERIMETER_RECON
    actions = [step.action for step in perimeter.steps]
    assert ActionType.ORBIT in actions
    orbit = perimeter.steps[actions.index(ActionType.ORBIT)]
    assert orbit.params["center_e"] == pytest.approx(300.0)
    assert orbit.params["center_n"] == pytest.approx(200.0)
    assert orbit.params["radius_m"] == pytest.approx(160.0)
    assert orbit.params["turns"] == 1


def test_compile_status_and_abort_templates() -> None:
    status = compile_plan(
        _intent(intent=IntentType.STATUS_QUERY, zone=None, area_kind=AreaKind.UNSPECIFIED),
        mission_id="OP-STATUS",
        command_raw="ايه حالة الأسطول؟",
    )
    assert status.mission_type is MissionType.STATUS_QUERY
    assert [step.action for step in status.steps] == [ActionType.HOLD]
    assert status.area.zone_id == "SYSTEM"

    abort = compile_plan(
        _intent(intent=IntentType.ABORT, zone=None, area_kind=AreaKind.UNSPECIFIED),
        mission_id="OP-ABORT",
        command_raw="الغي المهمة",
    )
    assert abort.mission_type is MissionType.ABORT
    assert [step.action for step in abort.steps] == [ActionType.RETURN_TO_LAUNCH]


def test_compile_drawn_polygon_is_cleaned_and_deterministic() -> None:
    intent = _intent(area_kind=AreaKind.DRAWN)
    polygon = [*DRAWN_RESCUE_POLYGON, DRAWN_RESCUE_POLYGON[0]]
    first = compile_plan(
        intent,
        mission_id="OP-DRAWN",
        command_raw="امسح المضلع اللي رسمته",
        drawn_polygon=polygon,
    )
    second = compile_plan(
        intent,
        mission_id="OP-DRAWN",
        command_raw="امسح المضلع اللي رسمته",
        drawn_polygon=polygon,
    )
    assert first.area.zone_id == "DRAWN"
    assert first.area.polygon_enu == DRAWN_RESCUE_POLYGON
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_compile_rejects_clarification_unknown_zone_and_missing_polygon() -> None:
    with pytest.raises(PlanCompilationError, match="clarification"):
        compile_plan(
            _intent(zone=None, area_kind=AreaKind.UNSPECIFIED, clarification="حدد المنطقة"),
            mission_id="OP-1",
            command_raw="امسح المنطقة",
        )
    with pytest.raises(PlanCompilationError, match="zones.yaml"):
        compile_plan(
            _intent(zone="ATLANTIS"),
            mission_id="OP-1",
            command_raw="امسح أطلانطس",
        )
    with pytest.raises(PlanCompilationError, match="drawn"):
        compile_plan(
            _intent(area_kind=AreaKind.DRAWN),
            mission_id="OP-1",
            command_raw="امسح اللي رسمته",
        )
    with pytest.raises(PlanCompilationError, match="three distinct"):
        compile_plan(
            _intent(area_kind=AreaKind.DRAWN),
            mission_id="OP-1",
            command_raw="امسح اللي رسمته",
            drawn_polygon=[(0.0, 0.0), (10.0, 10.0)],
        )


def test_load_planning_settings_from_yaml() -> None:
    settings = load_planning_settings()
    assert settings.coverage_altitude_m == 25.0
    assert settings.coverage_overlap == 0.2
    assert settings.coverage_speed_ms == 5.0
    assert settings.confirm_n == 5
    assert settings.confirm_m == 8
    assert settings.approval_level is ApprovalLevel.L1
    assert settings.max_area_m2 == 250_000.0


# ----------------------------------------------------------------------
# Validator — the happy path
# ----------------------------------------------------------------------
def test_valid_plan_passes_all_twelve_checks() -> None:
    plan = _golden_plan()
    result = validate_plan(plan)
    assert result.ok, result.summary_ar()
    assert result.checked == CHECK_CODES
    assert result.codes == ()
    assert result.metrics["area_m2"] == pytest.approx(240_000.0)
    assert result.metrics["coverage_scouts"] >= 1.0
    assert result.metrics["duration_s"] > 0.0
    assert 0.0 < result.metrics["battery_margin"] < 1.0
    assert assert_valid_plan(plan).ok


# ----------------------------------------------------------------------
# Validator — one adversarial plan per check
# ----------------------------------------------------------------------
def test_v01_rejects_unknown_step_parameters_and_bad_schema() -> None:
    plan = _golden_plan()
    steps = list(plan.steps)
    steps[0] = steps[0].model_copy(update={"params": {"alt_m": 25.0, "teleport": True}})
    result = validate_plan(_with(plan, steps=steps))
    assert "V-01" in result.codes
    assert any("unknown params" in message for message in result.messages_for("V-01"))

    payload = plan.model_dump(mode="json")
    payload["steps"][0]["action"] = "TELEPORT"
    broken = validate_plan(payload)
    assert broken.codes == ("V-01",)
    assert "schema" in broken.messages_for("V-01")[0]


def test_v02_rejects_outside_oversized_and_tampered_areas() -> None:
    plan = _golden_plan()
    outside = PlanArea(
        zone_id="DRAWN",
        polygon_enu=[(2000.0, 2000.0), (2100.0, 2000.0), (2100.0, 2100.0)],
    )
    result = validate_plan(_with(plan, area=outside))
    assert "V-02" in result.codes
    assert any("geofence" in message for message in result.messages_for("V-02"))

    small_limit = PlanningSettings(max_area_m2=1000.0)
    oversized = validate_plan(plan, settings=small_limit)
    assert "V-02" in oversized.codes
    assert any("exceeds" in message for message in oversized.messages_for("V-02"))

    tampered = PlanArea(
        zone_id="EAST_COAST_A",
        polygon_enu=[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)],
    )
    mismatch = validate_plan(_with(plan, area=tampered))
    assert "V-02" in mismatch.codes
    assert any("gazetteer" in message for message in mismatch.messages_for("V-02"))


def test_v03_rejects_altitude_violations() -> None:
    plan = _golden_plan()
    too_high = plan.coverage.model_copy(update={"altitude_m": 100.0})
    result = validate_plan(_with(plan, coverage=too_high))
    assert "V-03" in result.codes

    rule = plan.incident_rules[0]
    assert rule.dispatch is not None
    bad_dispatch = rule.dispatch.model_copy(update={"drop_alt_m": 50.0})
    bad_rule = rule.model_copy(update={"dispatch": bad_dispatch})
    result = validate_plan(_with(plan, incident_rules=[bad_rule]))
    assert "V-03" in result.codes
    assert any("scan altitude" in message for message in result.messages_for("V-03"))


def test_v04_rejects_missing_scout_and_missing_rescue_role() -> None:
    fleet = load_fleet_registry()
    scouts_only = Fleet(
        {
            "SCOUT_01": fleet["SCOUT_01"],
            "SCOUT_02": fleet["SCOUT_02"],
        }
    )
    result = validate_plan(_golden_plan(), fleet=scouts_only)
    assert "V-04" in result.codes
    assert any("ROLE_RESCUE" in message for message in result.messages_for("V-04"))

    rescue_only = Fleet({"RESCUE_01": fleet["RESCUE_01"]})
    result = validate_plan(_golden_plan(), fleet=rescue_only)
    assert "V-04" in result.codes
    assert any("ROLE_SCOUT" in message for message in result.messages_for("V-04"))


def test_v05_rejects_units_without_the_required_commands() -> None:
    fleet = load_fleet_registry()
    indoor_as_scout = fleet["ESP32_01"].model_copy(update={"role": DroneRole.ROLE_SCOUT})
    result = validate_plan(
        _golden_plan(),
        fleet=Fleet({"ESP32_01": indoor_as_scout}),
    )
    assert "V-05" in result.codes
    assert any("goto_local" in message for message in result.messages_for("V-05"))


def test_v06_rejects_infeasible_coverage() -> None:
    intent = _intent(area_kind=AreaKind.DRAWN)
    polygon = [
        (0.0, 0.0),
        (800.0, 0.0),
        (800.0, 400.0),
        (0.0, 400.0),
    ]
    plan = compile_plan(
        intent,
        mission_id="OP-BIG",
        command_raw="امسح المنطقة اللي رسمتها",
        drawn_polygon=polygon,
    )
    result = validate_plan(
        plan,
        settings=PlanningSettings(max_area_m2=1_000_000.0),
    )
    assert "V-06" in result.codes
    assert any("coverage infeasible" in message for message in result.messages_for("V-06"))


def test_v07_rejects_missing_rescue_unit_or_shore() -> None:
    fleet = load_fleet_registry()
    scouts_only = Fleet(
        {
            "SCOUT_01": fleet["SCOUT_01"],
            "SCOUT_02": fleet["SCOUT_02"],
        }
    )
    result = validate_plan(_golden_plan(), fleet=scouts_only)
    assert "V-07" in result.codes

    empty_shore = load_shoreline().model_copy(update={"access_points": []})
    result = validate_plan(_golden_plan(), shoreline=empty_shore)
    assert "V-07" in result.codes
    assert any("shore" in message for message in result.messages_for("V-07"))


def test_v08_rejects_l0_and_optional_approval_for_rescue() -> None:
    plan = _golden_plan()
    constraints = plan.constraints.model_copy(
        update={"approval_level": ApprovalLevel.L0}
    )
    result = validate_plan(_with(plan, constraints=constraints))
    assert "V-08" in result.codes
    assert any("L0" in message for message in result.messages_for("V-08"))

    rule = plan.incident_rules[0]
    assert rule.dispatch is not None
    optional = rule.dispatch.model_copy(
        update={"approval": ApprovalRequirement.NOT_REQUIRED}
    )
    result = validate_plan(
        _with(plan, incident_rules=[rule.model_copy(update={"dispatch": optional})])
    )
    assert "V-08" in result.codes
    assert any("require approval" in message for message in result.messages_for("V-08"))


def test_v09_rejects_wrong_step_order() -> None:
    plan = _golden_plan()
    steps = [
        PlanStep(id=1, action=ActionType.GOTO, params={"e": 1.0, "n": 1.0, "u": 10.0}),
        PlanStep(id=2, action=ActionType.TAKEOFF, params={"alt_m": 25.0}),
        PlanStep(id=3, action=ActionType.GRID_SCAN, params={"sector": "AUTO"}),
        PlanStep(id=4, action=ActionType.RETURN_TO_LAUNCH),
        PlanStep(id=5, action=ActionType.LAND),
    ]
    result = validate_plan(_with(plan, steps=steps))
    assert "V-09" in result.codes
    assert any("first step" in message for message in result.messages_for("V-09"))

    land_first = [
        PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": 25.0}),
        PlanStep(id=2, action=ActionType.GRID_SCAN, params={"sector": "AUTO"}),
        PlanStep(id=3, action=ActionType.LAND),
        PlanStep(id=4, action=ActionType.RETURN_TO_LAUNCH),
    ]
    result = validate_plan(_with(plan, steps=land_first))
    assert "V-09" in result.codes
    assert any("LAND" in message for message in result.messages_for("V-09"))

    status = compile_plan(
        _intent(intent=IntentType.STATUS_QUERY, zone=None, area_kind=AreaKind.UNSPECIFIED),
        mission_id="OP-STATUS",
        command_raw="ايه حالة الأسطول؟",
    )
    wrong_status = [PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": 10.0})]
    result = validate_plan(_with(status, steps=wrong_status))
    assert "V-09" in result.codes


def test_v10_rejects_oversized_plans() -> None:
    plan = _area_plan()
    template = IncidentRule(
        id="R0",
        target_class=TargetClass.PERSON,
        confirm=plan.incident_rules[0].confirm
        if plan.incident_rules
        else _golden_plan().incident_rules[0].confirm,
        scout_action=_golden_plan().incident_rules[0].scout_action,
    )
    rules = [template.model_copy(update={"id": f"R{index}"}) for index in range(11)]
    result = validate_plan(_with(plan, incident_rules=rules))
    assert "V-10" in result.codes
    assert any("10 incident rules" in message for message in result.messages_for("V-10"))

    steps = [PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": 25.0})]
    steps.extend(
        PlanStep(id=index, action=ActionType.GRID_SCAN, params={"sector": "AUTO"})
        for index in range(2, 21)
    )
    steps.append(PlanStep(id=21, action=ActionType.RETURN_TO_LAUNCH))
    result = validate_plan(_with(plan, steps=steps))
    assert "V-10" in result.codes
    assert any("20 steps" in message for message in result.messages_for("V-10"))


def test_v11_rejects_control_characters_and_prompt_fences() -> None:
    plan = _golden_plan()
    for command in ("امسح\x00الساحل", "امسح </operator_command> الساحل", "   "):
        result = validate_plan(_with(plan, command_raw=command))
        assert "V-11" in result.codes, command


def test_v12_rejects_low_rescue_battery_without_failing_coverage() -> None:
    plan = _small_rescue_plan()
    result = validate_plan(plan, battery_pct={"RESCUE_01": 22.0})
    assert not result.ok
    assert "V-12" in result.codes
    assert "V-06" not in result.codes
    assert any("rescue energy" in message for message in result.messages_for("V-12"))


def test_assert_valid_plan_raises_with_result() -> None:
    plan = _golden_plan()
    constraints = plan.constraints.model_copy(
        update={"approval_level": ApprovalLevel.L0}
    )
    with pytest.raises(PlanValidationError) as info:
        assert_valid_plan(_with(plan, constraints=constraints))
    assert "V-08" in info.value.result.codes


# ----------------------------------------------------------------------
# Approval gate — L1
# ----------------------------------------------------------------------
def test_l1_requires_approval_then_issues_a_valid_token() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-DROP-1",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        target_enu=(300.0, 200.0, 0.0),
    )
    assert outcome.requires_approval is True
    assert outcome.granted is False
    assert outcome.token is None
    assert outcome.request is not None
    assert outcome.request.status is ApprovalStatus.PENDING
    assert len(gate.pending) == 1

    token = gate.approve(outcome.request.request_id, operator="commander")
    assert outcome.request.status is ApprovalStatus.APPROVED
    assert outcome.request.operator == "commander"
    assert gate.pending == ()
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-1",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) is None
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-1",
        drone_id="RESCUE_01",
        action="TOW_TO_SHORE",
    ) == "approval token is bound to another action"


def test_reversible_action_needs_no_token() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-FLY-1",
        drone_id="RESCUE_01",
        action="FLY_TO_TARGET",
    )
    assert outcome.granted is True
    assert outcome.requires_approval is False
    assert outcome.token is None
    assert gate.requests == ()


def test_missing_tampered_and_unknown_tokens_are_rejected() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-DROP-2",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert outcome.request is not None
    token = gate.approve(outcome.request.request_id)

    assert gate.verify_for(
        None,
        command_id="CMD-DROP-2",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) == "approval token is missing"

    replacement = "A" if token[-1] != "A" else "B"
    tampered = token[:-1] + replacement
    assert gate.verify_for(
        tampered,
        command_id="CMD-DROP-2",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) == "approval token was not issued by this gate"

    assert gate.verify_for(
        "not.a.token",
        command_id="CMD-DROP-2",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) == "approval token was not issued by this gate"

    service = ApprovalTokenService("test-secret", ttl_s=60.0)
    signed = service.issue(
        command_id="CMD-X",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        now_mono=0.0,
        mission_id=gate.plan.mission_id,
    )
    broken = signed[:-1] + ("A" if signed[-1] != "A" else "B")
    command = FlightCommand(
        command_id="CMD-X",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        issued_ts_mono=0.0,
        mission_id=gate.plan.mission_id,
    )
    assert service.verify(broken, command, 0.0) == "approval token signature is invalid"


def test_expired_token_is_rejected() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-DROP-3",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert outcome.request is not None
    token = gate.approve(outcome.request.request_id)
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-3",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        now_mono=59.0,
    ) is None
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-3",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        now_mono=61.0,
    ) == "approval token has expired"


def test_token_is_bound_to_command_drone_and_mission() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-DROP-4",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert outcome.request is not None
    token = gate.approve(outcome.request.request_id)
    assert gate.verify_for(
        token,
        command_id="CMD-OTHER",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) == "approval token is bound to another command"
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-4",
        drone_id="RESCUE_02",
        action="DROP_FLOTATION",
    ) == "approval token is bound to another drone"
    assert gate.verify_for(
        token,
        command_id="CMD-DROP-4",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        mission_id="OP-OTHER",
    ) == "approval token is bound to another mission"


# ----------------------------------------------------------------------
# Approval gate — L0 / L2 / denial / idempotency
# ----------------------------------------------------------------------
def test_l0_denies_irreversible_actions() -> None:
    plan = _golden_plan()
    constraints = plan.constraints.model_copy(
        update={"approval_level": ApprovalLevel.L0}
    )
    gate = _gate(_with(plan, constraints=constraints), level=ApprovalLevel.L0)
    outcome = gate.authorize(
        command_id="CMD-L0",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert outcome.granted is False
    assert outcome.request is not None
    assert outcome.request.status is ApprovalStatus.DENIED
    assert "L0" in outcome.reason
    assert gate.pending == ()
    with pytest.raises(ApprovalError):
        gate.approve(outcome.request.request_id)

    reversible = gate.authorize(
        command_id="CMD-L0-FLY",
        drone_id="RESCUE_01",
        action="FLY_TO_TARGET",
    )
    assert reversible.granted is True


def test_l2_auto_approves_only_actions_listed_in_the_plan() -> None:
    plan = _golden_plan()
    rule = plan.incident_rules[0]
    assert rule.dispatch is not None
    short_dispatch = rule.dispatch.model_copy(
        update={"sequence": rule.dispatch.sequence[:3]}
    )
    plan = _with(
        plan,
        incident_rules=[rule.model_copy(update={"dispatch": short_dispatch})],
    )
    gate = _gate(plan, level=ApprovalLevel.L2)

    auto = gate.authorize(
        command_id="CMD-L2-DROP",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert auto.granted is True
    assert auto.request is not None
    assert auto.request.status is ApprovalStatus.AUTO_APPROVED
    assert auto.token is not None
    assert gate.verify_for(
        auto.token,
        command_id="CMD-L2-DROP",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    ) is None

    manual = gate.authorize(
        command_id="CMD-L2-RELEASE",
        drone_id="RESCUE_01",
        action="RELEASE_LINE",
    )
    assert manual.granted is False
    assert manual.request is not None
    assert manual.request.status is ApprovalStatus.PENDING


def test_denial_prevents_a_token_and_unknown_requests_raise() -> None:
    gate = _gate()
    outcome = gate.authorize(
        command_id="CMD-DENY",
        drone_id="RESCUE_01",
        action="TOW_TO_SHORE",
    )
    assert outcome.request is not None
    gate.deny(outcome.request.request_id, operator="commander", reason="لا")
    assert gate.pending == ()
    assert gate.get(outcome.request.request_id) is not None
    assert gate.get(outcome.request.request_id).status is ApprovalStatus.DENIED  # type: ignore[union-attr]
    with pytest.raises(ApprovalError, match="denied"):
        gate.approve(outcome.request.request_id)
    with pytest.raises(ApprovalError, match="unknown"):
        gate.approve("APR-9999")
    with pytest.raises(ApprovalError, match="unknown"):
        gate.deny("APR-9999")

    retry = gate.authorize(
        command_id="CMD-DENY",
        drone_id="RESCUE_01",
        action="TOW_TO_SHORE",
    )
    assert retry.granted is False
    assert retry.request is outcome.request


def test_authorize_is_idempotent_per_command() -> None:
    gate = _gate()
    first = gate.authorize(
        command_id="CMD-IDEMPOTENT",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    second = gate.authorize(
        command_id="CMD-IDEMPOTENT",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert first.request is second.request
    assert len(gate.pending) == 1
    assert first.request is not None
    token = gate.approve(first.request.request_id)
    third = gate.authorize(
        command_id="CMD-IDEMPOTENT",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
    )
    assert third.granted is True
    assert third.token == token


# ----------------------------------------------------------------------
# Summary and event payloads
# ----------------------------------------------------------------------
def test_approval_summary_contains_expected_facts() -> None:
    gate = _gate()
    summary = gate.summary
    assert summary.validation_ok is True
    assert summary.drone_count == 3
    assert summary.estimated_duration_s is not None
    assert summary.estimated_duration_s > 0.0
    assert summary.battery_margin is not None
    assert summary.battery_margin > 0.0
    assert summary.irreversible_actions == (
        "DROP_FLOTATION",
        "RELEASE_LINE",
        "TOW_TO_SHORE",
    )
    assert "ملخص الخطة" in summary.text_ar
    assert "الدرونات المشاركة: 3" in summary.text_ar
    assert "سحب غريق" in "؛ ".join(summary.risks)

    outcome = gate.authorize(
        command_id="CMD-PAYLOAD",
        drone_id="RESCUE_01",
        action="DROP_FLOTATION",
        target_enu=(300.0, 200.0, 0.0),
    )
    assert outcome.request is not None
    requested = request_event_payload(outcome.request)
    assert requested["action"] == "DROP_FLOTATION"
    assert requested["target_enu"] == [300.0, 200.0, 0.0]
    assert "token" not in requested

    gate.approve(outcome.request.request_id, operator="commander")
    decided = decision_event_payload(outcome.request)
    assert decided["status"] == "APPROVED"
    assert decided["operator"] == "commander"
    assert "token" not in decided


def test_approval_summary_reports_validation_failures() -> None:
    plan = _golden_plan()
    constraints = plan.constraints.model_copy(
        update={"approval_level": ApprovalLevel.L0}
    )
    gate = _gate(_with(plan, constraints=constraints))
    assert gate.summary.validation_ok is False
    assert gate.summary.issues
    assert any("V-08" in issue for issue in gate.summary.issues)
    assert any("لم تجتز" in risk for risk in gate.summary.risks)


def test_approval_gate_requires_an_energy_consistent_plan() -> None:
    """A plan whose rescue unit cannot reach the shore is not approvable."""
    plan = _small_rescue_plan()
    validation = validate_plan(plan, battery_pct={"RESCUE_01": 22.0})
    gate = ApprovalGate(
        plan,
        tokens=ApprovalTokenService("test-secret"),
        clock=SimClock(),
        validation=validation,
    )
    assert gate.summary.validation_ok is False
    assert "V-12" in " ".join(gate.summary.issues)
    assert math.isfinite(gate.summary.battery_margin or 0.0)
