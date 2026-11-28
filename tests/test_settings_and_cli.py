"""A5: Tests for SystemSettings, profiles, AdapterFactory, app, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.adapters import build_adapters
from aegis.app import build_app, run_command_once
from aegis.cli import main as cli_main
from aegis.contracts import UnsupportedCapability
from aegis.core import load_fleet_registry, load_system_settings


@pytest.mark.parametrize("profile", ["sim_lite", "sim_full", "hil_indoor", "field"])
def test_load_system_settings_for_every_profile(profile: str) -> None:
    settings = load_system_settings(profile=profile)
    assert settings.profile == profile
    assert settings.llm.temperature == 0.0


def test_adapter_factory_builds_sim_adapters_and_rejects_unbuilt_hardware() -> None:
    from aegis.core import InProcBus, SimClock

    fleet = load_fleet_registry()
    clock = SimClock()
    bus = InProcBus()
    adapters = build_adapters(fleet, clock=clock, bus=bus, profile="sim_lite")
    assert set(adapters) == {"SCOUT_01", "SCOUT_02", "RESCUE_01"}

    with pytest.raises(UnsupportedCapability):
        build_adapters(fleet, clock=clock, bus=bus, profile="hil_indoor")


def test_cli_rejects_unknown_subcommand() -> None:
    with pytest.raises(SystemExit):
        cli_main(["unknown"])


async def test_app_runs_one_command_end_to_end_and_cli_replay_export(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cli.db"
    app = build_app(profile="sim_lite", db_path=db_path, seed=42)
    await app.start()
    try:
        plan, validation, result = await run_command_once(
            app,
            "امسح الساحل الشرقي",
            mission_id="M-A5-001",
        )
        assert validation.ok
        assert plan.mission_id == "M-A5-001"
        assert result.state == "COMPLETED"
        assert result.coverage_complete
    finally:
        await app.close()

    assert cli_main(["validate-config", "--profile", "sim_lite"]) == 0
    assert (
        cli_main(
            ["replay", "--mission-id", "M-A5-001", "--db", str(db_path), "--speed", "100"]
        )
        == 0
    )
    out_json = tmp_path / "export.json"
    assert (
        cli_main(
            [
                "export",
                "--mission-id",
                "M-A5-001",
                "--db",
                str(db_path),
                "--out",
                str(out_json),
            ]
        )
        == 0
    )
    exported = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(exported) > 0
