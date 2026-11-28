"""Deterministic terminal visual demo for AEGIS simulated SAR scenarios."""

from __future__ import annotations

import argparse
from pathlib import Path

from aegis.adapters import ScenarioSpec, SimWorld
from aegis.core import SimClock, load_fleet_registry, load_shoreline

COLS = 72
ROWS = 24


def _map_point(east: float, north: float) -> tuple[int, int]:
    column = max(0, min(COLS - 1, round(east / 600.0 * (COLS - 1))))
    row = max(0, min(ROWS - 1, ROWS - 1 - round(north / 400.0 * (ROWS - 1))))
    return column, row


def render(world: SimWorld, *, now_s: float) -> str:
    grid = [["." for _ in range(COLS)] for _ in range(ROWS)]

    shoreline = load_shoreline()
    for point in shoreline.points_enu:
        column, row = _map_point(point[0], point[1])
        for dx in (-1, 0, 1):
            col = max(0, min(COLS - 1, column + dx))
            grid[row][col] = "~"

    fleet = load_fleet_registry()
    for entry in fleet:
        east, north, _altitude = entry.home
        column, row = _map_point(east, north)
        marker = "R" if "RESCUE" in entry.drone_id else "S"
        grid[row][column] = marker

    for victim in world.victims.values():
        east, north = victim.pos_enu
        column, row = _map_point(east, north)
        grid[row][column] = "V"

    border = "+" + "-" * COLS + "+"
    lines = [
        "╔ AEGIS SWARM C2 / SIMULATION BRIEF " + "═" * 34 + "╗",
        f"  Scenario: {world.scenario.name:<18} Seed: {world.scenario.seed}",
        f"  Virtual time: {now_s:8.1f} s    Wind: {world.scenario.wind}",
        f"  Victims: {len(world.victims):2d}",
        border,
    ]
    for row in grid:
        lines.append("|" + "".join(row) + "|")
    lines.extend(
        [
            border,
            "  [S] Scout  [R] Rescue  [V] Victim  [~] Shoreline  [.] Water",
            "  ENU east is right; ENU north is up.",
        ]
    )
    for victim in world.victims.values():
        east, north = victim.pos_enu
        lines.append(
            f"  {victim.victim_id}: ENU=({east:7.2f}, {north:7.2f}) "
            f"state={victim.state.value}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Professional AEGIS SAR simulation")
    parser.add_argument(
        "scenario",
        nargs="?",
        default="scenarios/sar_basic.yaml",
    )
    parser.add_argument("--steps", type=int, default=6)
    parser.add_argument("--step-s", type=float, default=10.0)
    args = parser.parse_args()

    scenario_path = Path(args.scenario)
    scenario = ScenarioSpec.load(scenario_path)
    clock = SimClock(time_scale=1.0)
    world = SimWorld(clock=clock, scenario=scenario)

    now_s = 0.0
    print(render(world, now_s=now_s))
    for _ in range(max(1, args.steps)):
        world.step_once(args.step_s)
        now_s += args.step_s
        print("\033[2J\033[H", end="")
        print(render(world, now_s=now_s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
