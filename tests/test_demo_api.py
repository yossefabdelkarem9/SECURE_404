"""Tests for the browser simulation API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aegis.api.demo_server import DemoEngine, create_demo_app


def test_demo_page_and_state_api() -> None:
    with TestClient(create_demo_app()) as client:
        page = client.get("/demo")
        assert page.status_code == 200
        assert "غرفة العمليات" in page.text

        state = client.get("/api/demo/state")
        assert state.status_code == 200
        payload = state.json()
        assert payload["scenario"] == "sar_basic"
        assert payload["seed"] == 42
        assert payload["drones"]
        assert payload["victims"]
        assert payload["mission"]["objective"]
        assert payload["mission"]["phase"]
        assert payload["histories"]
        assert payload["timeline"]


def test_demo_scenario_and_controls() -> None:
    with TestClient(create_demo_app()) as client:
        scenarios = client.get("/api/demo/scenarios")
        assert scenarios.status_code == 200
        names = {item["name"] for item in scenarios.json()["scenarios"]}
        assert {"sar_basic", "sar_drift", "multi_victim"} <= names

        paused = client.post("/api/demo/control?action=pause")
        assert paused.status_code == 200
        assert paused.json()["running"] is False

        reset = client.post(
            "/api/demo/control?action=reset"
            "&scenario=scenarios%2Fsar_drift.yaml"
        )
        assert reset.status_code == 200
        assert reset.json()["scenario"] == "sar_drift"


def test_demo_rejects_invalid_control() -> None:
    with TestClient(create_demo_app()) as client:
        response = client.post("/api/demo/control?action=unknown")
        assert response.status_code == 400


def test_demo_sar_basic_has_real_rescue_phases() -> None:
    engine = DemoEngine(scenario_path="scenarios/sar_basic.yaml")
    engine.load()

    engine._now_s = 30.0
    scanning = engine.snapshot()
    assert scanning["mission"]["phase"] == "SCANNING"
    assert scanning["drones"][2]["status"] == "SEARCH"

    engine._now_s = 140.0
    tracking = engine.snapshot()
    assert tracking["mission"]["phase"] == "TRACKING"
    assert tracking["drones"][2]["status"] == "TRACK"

    engine._now_s = 300.0
    rescue = engine.snapshot()
    assert rescue["mission"]["phase"] == "RESCUE"
    assert rescue["drones"][1]["status"] == "APPROACH"


def test_demo_tows_victim_to_accessible_shore_and_returns() -> None:
    engine = DemoEngine(scenario_path="scenarios/sar_basic.yaml")
    engine.load()
    first = next(iter(engine._world.victims.values()))
    start = first.pos_enu

    engine._now_s = 420.0
    towing = engine.snapshot()
    assert towing["mission"]["phase"] == "TOWING"
    assert towing["drones"][1]["status"] == "TOW"
    assert towing["victims"][0]["pos_enu"] != list(start)
    assert towing["drones"][1]["pos_enu"][:2] == pytest.approx(
        towing["victims"][0]["pos_enu"],
        abs=1e-6,
    )

    engine._now_s = 520.0
    complete = engine.snapshot()
    assert complete["mission"]["phase"] == "COMPLETE"
    assert complete["victims"][0]["pos_enu"] == pytest.approx([300.0, 195.0])
    assert complete["drones"][1]["status"] == "RETURN"


@pytest.mark.parametrize(
    ("scenario", "phase", "now_s"),
    [
        ("false_positives_storm", "FALSE_POSITIVE", 150.0),
        ("low_battery", "GROUND_TEAM", 300.0),
    ],
)
def test_demo_no_irreversible_rescue_on_uncertain_or_low_battery(
    scenario: str,
    phase: str,
    now_s: float,
) -> None:
    engine = DemoEngine(
        scenario_path=f"scenarios/{scenario}.yaml",
    )
    engine.load()
    engine._now_s = now_s
    snapshot = engine.snapshot()
    assert snapshot["mission"]["phase"] == phase
    rescue = next(d for d in snapshot["drones"] if d["drone_id"] == "RESCUE_01")
    assert rescue["status"] in {"STANDBY", "RETURN"}
