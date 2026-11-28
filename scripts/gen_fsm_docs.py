"""Generate ``docs/fsm_matrix.md`` from ``DroneFSM`` and ``MissionFSM`` tables."""

from __future__ import annotations

from pathlib import Path

from aegis.core.drone_fsm import (
    COMMAND_MATRIX_COMMANDS,
    DroneContext,
    DroneState,
    can_accept,
)
from aegis.core.drone_fsm import (
    TRANSITIONS as DRONE_TRANSITIONS,
)
from aegis.core.state_machine import TRANSITIONS as MISSION_TRANSITIONS


def render_fsm_docs() -> str:
    """Render both FSM transition tables and §5.3 command matrix as Markdown."""
    lines: list[str] = [
        "# AEGIS Swarm C2 — FSM Transition & Command Matrix",
        "",
        "Generated from `src/aegis/core/drone_fsm.py` and "
        "`src/aegis/core/state_machine.py`.",
        "",
        "## 1. DroneFSM Transitions (§5.2)",
        "",
        "| From | Event | To | Guard | Description |",
        "|---|---|---|---|---|",
    ]
    for (src, event), tr in sorted(
        DRONE_TRANSITIONS.items(), key=lambda item: (item[0][0].value, item[0][1].value)
    ):
        lines.append(
            f"| `{src.value}` | `{event.value}` | `{tr.to_state.value}` "
            f"| {tr.guard_label} | {tr.description} |"
        )

    lines.extend(
        [
            "",
            "## 2. Command Acceptance Matrix (§5.3)",
            "",
            "| State | " + " | ".join(f"`{c}`" for c in COMMAND_MATRIX_COMMANDS) + " |",
            "|---|" + "|".join("---" for _ in COMMAND_MATRIX_COMMANDS) + "|",
        ]
    )
    ctx = DroneContext(
        drone_id="DOC_PROBE",
        supports=frozenset(COMMAND_MATRIX_COMMANDS),
        has_approval_token=True,
    )
    for state in DroneState:
        cells = []
        for cmd in COMMAND_MATRIX_COMMANDS:
            ok, _ = can_accept(state, cmd, ctx)
            cells.append("✅" if ok else "—")
        lines.append(f"| `{state.value}` | " + " | ".join(cells) + " |")

    lines.extend(
        [
            "",
            "## 3. MissionFSM Transitions (§5.4)",
            "",
            "| From | Event | To |",
            "|---|---|---|",
        ]
    )
    for (src, event), dst in sorted(
        MISSION_TRANSITIONS.items(), key=lambda item: (item[0][0].value, item[0][1].value)
    ):
        lines.append(f"| `{src.value}` | `{event.value}` | `{dst.value}` |")

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    out = Path("docs/fsm_matrix.md")
    out.write_text(render_fsm_docs(), encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
