"""Tests for the browser simulation API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from aegis.api.demo_server import create_demo_app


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
