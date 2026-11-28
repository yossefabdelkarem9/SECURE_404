"""A6: EventBus latency (p50/p99) and throughput benchmark."""

from __future__ import annotations

import asyncio
import socket
import statistics
import time
from pathlib import Path

from aegis.contracts import EventType, make_envelope
from aegis.core import InProcBus, SimClock, Uuid7Factory


async def run_benchmark(
    *,
    num_messages: int = 2000,
    target_rate_hz: float = 1000.0,
) -> dict[str, float]:
    """Publish ``num_messages`` through InProcBus and measure latency + throughput."""
    bus = InProcBus()
    clock = SimClock()
    ids = Uuid7Factory(clock, tag="BENCH")
    latencies_ms: list[float] = []
    sent_ts: dict[str, int] = {}
    done = asyncio.Event()

    async def handler(env: object) -> None:
        recv_ns = time.perf_counter_ns()
        eid = env.event_id
        start_ns = sent_ts.get(eid)
        if start_ns is not None:
            latencies_ms.append((recv_ns - start_ns) / 1_000_000.0)
        if len(latencies_ms) >= num_messages:
            done.set()

    sub = bus.subscribe("*", handler, qsize=num_messages + 100)
    try:
        t0 = time.perf_counter_ns()
        for seq in range(1, num_messages + 1):
            eid = ids.new()
            env = make_envelope(
                event_id=eid,
                seq=seq,
                ts_utc="2026-11-27T00:00:00+00:00",
                ts_mono=float(seq) / target_rate_hz,
                source="BENCH",
                event_type=EventType.TELEMETRY,
                payload={
                    "drone_id": "SCOUT_01",
                    "ts_mono": float(seq) / target_rate_hz,
                    "pos_enu": {"e": 0.0, "n": 0.0, "u": 10.0},
                    "vel_enu": {"e": 0.0, "n": 0.0, "u": 0.0},
                    "quat_wb": [0.0, 0.0, 0.0, 1.0],
                    "battery_pct": 95.0,
                    "state": "HOVERING",
                    "health": {"imu": True, "gps": True, "link": True},
                },
            )
            sent_ts[eid] = time.perf_counter_ns()
            await bus.publish(env)
        await asyncio.wait_for(done.wait(), timeout=15.0)
        elapsed_s = (time.perf_counter_ns() - t0) / 1_000_000_000.0
    finally:
        await sub.close()
        await bus.close()

    latencies_sorted = sorted(latencies_ms)
    p50 = statistics.median(latencies_sorted)
    p99_idx = min(len(latencies_sorted) - 1, int(0.99 * len(latencies_sorted)))
    p99 = latencies_sorted[p99_idx]
    throughput = num_messages / max(elapsed_s, 1e-9)
    return {
        "messages": float(num_messages),
        "elapsed_s": elapsed_s,
        "throughput_msg_s": throughput,
        "p50_ms": p50,
        "p99_ms": p99,
    }


def main() -> None:
    metrics = asyncio.run(run_benchmark())
    host = socket.gethostname()
    clock = SimClock()
    date_str = clock.now_utc().strftime("%Y-%m-%d")
    out_dir = Path("docs/benchmarks")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"bus_bench_{host}_{date_str}.md"
    content = (
        f"# EventBus Benchmark ({host} — {date_str})\n\n"
        f"- **Messages:** {int(metrics['messages'])}\n"
        f"- **Elapsed:** {metrics['elapsed_s']:.4f} s\n"
        f"- **Throughput:** {metrics['throughput_msg_s']:.1f} msg/s\n"
        f"- **p50 latency:** {metrics['p50_ms']:.4f} ms\n"
        f"- **p99 latency:** {metrics['p99_ms']:.4f} ms\n"
    )
    out_path.write_text(content, encoding="utf-8")
    print(f"Wrote {out_path} ({metrics['throughput_msg_s']:.1f} msg/s)")


if __name__ == "__main__":
    main()
