"""B1 — shared simulated world and YAML scenario contracts."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aegis.adapters import (
    DriftingVictim,
    FaultKind,
    ScenarioFault,
    ScenarioSpec,
    ScenarioVictim,
    SimWorld,
)
from aegis.app import build_app
from aegis.core import SimClock


def _scenario() -> ScenarioSpec:
    return ScenarioSpec(
        name="sar_basic",
        seed=42,
        zone="EAST_COAST_A",
        wind=(0.4, 0.1),
        victims=(
            ScenarioVictim(
                victim_id="V-001",
                pos_enu=(300.0, 200.0),
                seed=7,
                current_ms=(0.3, 0.1),
                stamina_s=60.0,
            ),
        ),
        faults=(
            ScenarioFault(
                drone_id="SCOUT_01",
                kind=FaultKind.LINK_LOSS,
                start_s=30.0,
                duration_s=2.0,
                magnitude=1.0,
            ),
        ),
        acceptance={"coverage_ratio": 0.95, "victim_rescued": True},
    )


def test_scenario_contract_is_frozen_and_seeded() -> None:
    scenario = _scenario()
    assert scenario.name == "sar_basic"
    assert scenario.seed == 42
    with pytest.raises(ValueError):
        ScenarioSpec(name="", seed=1)


def test_scenario_rejects_victim_on_land() -> None:
    with pytest.raises(ValueError):
        ScenarioVictim(victim_id="V", pos_enu=(300.0, -20.0))


def test_shared_world_contains_deterministic_victims_and_faults() -> None:
    clock = SimClock(time_scale=1.0)
    world = SimWorld(clock=clock, scenario=_scenario())
    snapshot = world.snapshot()
    assert snapshot["seed"] == 42
    assert snapshot["victims"][0]["victim_id"] == "V-001"
    assert snapshot["wind"] == (0.4, 0.1)
    assert world.fault_injector("SCOUT_01").link_available(29.0)
    assert not world.fault_injector("SCOUT_01").link_available(30.0)


def test_world_advance_is_seed_reproducible() -> None:
    def run(seed: int) -> tuple[float, float]:
        scenario = _scenario().model_copy(update={"seed": seed})
        victim = scenario.victims[0].model_copy(update={"seed": seed})
        world = SimWorld(
            clock=SimClock(time_scale=1.0),
            scenario=scenario.model_copy(update={"victims": (victim,)})
        )
        world.step_once(10.0)
        return world.snapshot()["victims"][0]["pos_enu"]

    assert run(7) == run(7)
    assert run(7) != run(8)


@given(
    east=st.floats(min_value=0.0, max_value=600.0, allow_nan=False),
    north=st.floats(min_value=0.0, max_value=400.0, allow_nan=False),
)
def test_victim_drift_hypothesis_keeps_finite_world_position(
    east: float,
    north: float,
) -> None:
    victim = DriftingVictim(
        victim_id="V",
        pos_enu=(east, north),
        current_ms=(0.3, 0.1),
        walk_sigma_m=0.1,
        seed=123,
    )
    victim.step(1.0)
    assert -1_000.0 < victim.pos_enu[0] < 1_000.0
    assert -1_000.0 < victim.pos_enu[1] < 1_000.0


def test_load_scenario_yaml(tmp_path: Path) -> None:
    path = tmp_path / "scenario.yaml"
    path.write_text(
        """
name: sar_basic
seed: 19
zone: EAST_COAST_A
wind: [0.2, 0.1]
victims:
  - victim_id: V-1
    pos_enu: [300, 200]
    seed: 19
faults:
  - drone_id: SCOUT_01
    kind: link_loss
    start_s: 10
    duration_s: 5
    magnitude: 1
acceptance:
  coverage_ratio: 0.95
  victim_rescued: true
""",
        encoding="utf-8",
    )
    scenario = ScenarioSpec.load(path)
    assert scenario.name == "sar_basic"
    assert scenario.seed == 19


@pytest.mark.parametrize(
    "filename",
    [
        "sar_basic.yaml",
        "sar_drift.yaml",
        "multi_victim.yaml",
        "link_loss.yaml",
        "low_battery.yaml",
        "false_positives_storm.yaml",
    ],
)
def test_all_shipped_scenarios_load(filename: str) -> None:
    scenario = ScenarioSpec.load(Path("scenarios") / filename)
    assert scenario.name
    assert scenario.seed >= 0
    assert scenario.acceptance


def test_app_accepts_scenario_profile(tmp_path: Path) -> None:
    app = build_app(
        profile="sim_lite",
        db_path=tmp_path / "scenario.db",
        seed=42,
        scenario_path="scenarios/sar_basic.yaml",
    )
    assert app.world is not None
    assert app.world.scenario.name == "sar_basic"
