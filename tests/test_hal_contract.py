"""Task 2.4 — unified HAL contract (spec §7.7).

The HAL makes four promises to the orchestrator, and this module checks each
one against the real :class:`~aegis.adapters.SimLiteAdapter`:

1. **Capability honesty.** A command is either declared in
   ``capabilities.supports`` *and* implemented by the adapter, or it raises
   :class:`~aegis.contracts.UnsupportedCapability`.  There is no third state.
2. **Ack timing.** Every :class:`~aegis.contracts.Ack` is stamped with the
   injected :class:`~aegis.core.Clock`, never with the wall clock.
3. **Frame conventions.** ``takeoff`` climbs along ``+U`` (ENU Up) with the
   horizontal position unchanged — no ``NED``/``Z`` leak into the HAL.
4. **Local failsafe (S-12).** Silence from the orchestrator makes the adapter
   act on its own (RTL outdoors) and publish ``SAFETY_ACTION``; heartbeats
   keep it quiet.

The tests drive the adapter on a :class:`~aegis.core.SimClock`, so a 10-second
flight costs milliseconds and every timestamp is reproducible.
"""

from __future__ import annotations

import asyncio

import pytest

from aegis.adapters import (
    FAILSAFE_TIMEOUT_S,
    BaseDroneAdapter,
    SimDroneState,
    SimLiteAdapter,
)
from aegis.contracts import (
    AckStatus,
    Envelope,
    EventType,
    UnsupportedCapability,
)
from aegis.core import InProcBus, SimClock

DRONE_ID = "SCOUT_01"

# Every command method on the HAL surface, optional ones included.
COMMAND_SURFACE = (
    "arm",
    "takeoff",
    "goto_local",
    "rtl",
    "land",
    "kill",
    "set_velocity_body",
    "set_attitude_target",
    "release_payload",
    "start_tow",
    "stop_tow",
)

SCOUT_SUPPORTS = frozenset({"arm", "takeoff", "goto_local", "rtl", "land", "kill"})
RESCUE_SUPPORTS = SCOUT_SUPPORTS | {"release_payload", "start_tow", "stop_tow"}


class _Recorder:
    """Collect every event published while a test runs."""

    def __init__(self, bus: InProcBus) -> None:
        self.events: list[Envelope] = []
        self._done = asyncio.Event()
        self._watch: EventType | None = None
        self.subscription = bus.subscribe("*", self._handle)

    def watch(self, event_type: EventType) -> asyncio.Event:
        """Resolve when the first event of ``event_type`` arrives."""
        self._watch = event_type
        return self._done

    async def _handle(self, event: Envelope) -> None:
        self.events.append(event)
        if self._watch is not None and event.type is self._watch:
            self._done.set()

    def of_type(self, event_type: EventType) -> list[Envelope]:
        return [event for event in self.events if event.type is event_type]

    async def drain(self) -> None:
        await self.subscription.queue.join()

    async def close(self) -> None:
        await self.subscription.close()


async def _connected_adapter(
    *,
    rescue: bool = False,
    failsafe_timeout_s: float = FAILSAFE_TIMEOUT_S,
) -> tuple[SimLiteAdapter, InProcBus, SimClock]:
    clock = SimClock()
    bus = InProcBus()
    adapter = SimLiteAdapter(
        DRONE_ID,
        clock=clock,
        bus=bus,
        rescue=rescue,
        failsafe_timeout_s=failsafe_timeout_s,
    )
    await adapter.connect()
    return adapter, bus, clock


# ----------------------------------------------------------------------
# 1. Capability honesty
# ----------------------------------------------------------------------
def test_scout_declares_only_its_honest_subset() -> None:
    adapter = SimLiteAdapter(DRONE_ID, clock=SimClock(), bus=InProcBus())
    assert adapter.capabilities.supports == SCOUT_SUPPORTS
    assert adapter.capabilities.has_payload_drop is False
    assert adapter.capabilities.has_tow_hook is False


def test_rescue_variant_declares_payload_and_tow() -> None:
    adapter = SimLiteAdapter(DRONE_ID, clock=SimClock(), bus=InProcBus(), rescue=True)
    assert adapter.capabilities.supports == RESCUE_SUPPORTS
    assert adapter.capabilities.has_payload_drop is True
    assert adapter.capabilities.has_tow_hook is True


@pytest.mark.parametrize("rescue", [False, True])
def test_declared_capabilities_are_actually_implemented(rescue: bool) -> None:
    """Every declared command must override the HAL default (no fake OK)."""
    adapter = SimLiteAdapter(DRONE_ID, clock=SimClock(), bus=InProcBus(), rescue=rescue)
    for name in COMMAND_SURFACE:
        if name not in adapter.capabilities.supports:
            continue
        overridden = getattr(type(adapter), name) is not getattr(BaseDroneAdapter, name)
        assert overridden, f"{name} is declared but not implemented"


async def test_unsupported_commands_raise_unsupported_capability() -> None:
    adapter, bus, _ = await _connected_adapter()
    try:
        with pytest.raises(UnsupportedCapability):
            await adapter.set_velocity_body(1.0, 0.0, 0.0, 0.0)
        with pytest.raises(UnsupportedCapability):
            await adapter.set_attitude_target(0.0, 0.0, 0.0, 0.5)
        with pytest.raises(UnsupportedCapability):
            await adapter.release_payload()
        with pytest.raises(UnsupportedCapability):
            await adapter.start_tow()
        with pytest.raises(UnsupportedCapability):
            await adapter.stop_tow()
    finally:
        await adapter.disconnect()
        await bus.close()


# ----------------------------------------------------------------------
# 2. Ack timing
# ----------------------------------------------------------------------
async def test_ack_is_stamped_with_the_injected_clock() -> None:
    adapter, bus, clock = await _connected_adapter()
    try:
        first = await adapter.arm(command_id="cmd-A")
        assert first.command_id == "cmd-A"
        assert first.drone_id == DRONE_ID
        assert first.status is AckStatus.OK
        assert first.ts_mono == clock.now_mono() == 0.0

        await clock.sleep(0.5)
        second = await adapter.arm()
        assert second.status is AckStatus.OK
        assert second.ts_mono == clock.now_mono() == 0.5
        assert second.ts_mono > first.ts_mono
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_rejected_commands_are_also_acked() -> None:
    adapter, bus, _ = await _connected_adapter()
    try:
        # Not armed yet: takeoff is rejected, but still acknowledged.
        ack = await adapter.takeoff(10.0)
        assert ack.status is AckStatus.REJECTED
        assert ack.ts_mono == 0.0
        assert "ARMED" in (ack.reason or "")
    finally:
        await adapter.disconnect()
        await bus.close()


# ----------------------------------------------------------------------
# 3. U axis (ENU Up) on takeoff
# ----------------------------------------------------------------------
async def test_takeoff_climbs_along_the_u_axis() -> None:
    adapter, bus, _ = await _connected_adapter()
    recorder = _Recorder(bus)
    try:
        assert (await adapter.arm()).status is AckStatus.OK
        assert (await adapter.takeoff(12.0)).status is AckStatus.OK

        state = adapter.state
        e, n, u = adapter.position_enu

        # Stop the telemetry stream before draining, otherwise the queue is
        # refilled every 0.2 s and ``join()`` never reaches zero.
        await adapter.disconnect()
        await recorder.drain()

        samples = [
            event.payload
            for event in recorder.of_type(EventType.TELEMETRY)
            if event.source == DRONE_ID
        ]
        assert samples
        altitudes = [sample["pos_enu"]["u"] for sample in samples]
        # Climbed monotonically along +U and stopped at the requested altitude.
        assert altitudes == sorted(altitudes)
        assert altitudes[-1] == pytest.approx(12.0, abs=0.05)
        assert any(0.0 < altitude < 12.0 for altitude in altitudes)
        # A vertical takeoff must not move the horizontal axes.
        assert all(abs(sample["pos_enu"]["e"]) < 0.05 for sample in samples)
        assert all(abs(sample["pos_enu"]["n"]) < 0.05 for sample in samples)

        assert (e, n) == pytest.approx((0.0, 0.0), abs=0.05)
        assert u == pytest.approx(12.0, abs=0.05)
        assert state is SimDroneState.HOVERING
    finally:
        await adapter.disconnect()
        await recorder.close()
        await bus.close()


# ----------------------------------------------------------------------
# 4. Local failsafe (S-12) on orchestrator silence
# ----------------------------------------------------------------------
async def test_local_failsafe_fires_after_orchestrator_silence() -> None:
    adapter, bus, clock = await _connected_adapter()
    recorder = _Recorder(bus)
    fired = recorder.watch(EventType.SAFETY_ACTION)
    try:
        assert (await adapter.arm()).status is AckStatus.OK
        assert (await adapter.takeoff(10.0)).status is AckStatus.OK

        # No command and no heartbeat from here on.
        await clock.sleep(FAILSAFE_TIMEOUT_S + 1.0)
        await asyncio.wait_for(fired.wait(), timeout=2.0)

        # The adapter acted on its own: it left HOVER and is coming home.
        state = adapter.state
        await adapter.disconnect()
        await recorder.drain()

        actions = recorder.of_type(EventType.SAFETY_ACTION)
        assert len(actions) == 1
        payload = actions[0].payload
        assert payload["rule"] == "S-12"
        assert payload["drone_id"] == DRONE_ID
        assert payload["action"] == "RTL"
        assert "heartbeat" in payload["reason"]
        assert state in {
            SimDroneState.RTL,
            SimDroneState.LANDING,
            SimDroneState.LANDED,
        }
    finally:
        await adapter.disconnect()
        await recorder.close()
        await bus.close()


async def test_heartbeats_keep_the_local_failsafe_quiet() -> None:
    adapter, bus, clock = await _connected_adapter()
    recorder = _Recorder(bus)
    fired = recorder.watch(EventType.SAFETY_ACTION)
    try:
        assert (await adapter.arm()).status is AckStatus.OK
        assert (await adapter.takeoff(5.0)).status is AckStatus.OK

        # Ten seconds of silence *broken* every second: longer than the
        # timeout in total, but never silent for the timeout itself.
        for _ in range(10):
            await clock.sleep(1.0)
            adapter.heartbeat()
        assert adapter.state is SimDroneState.HOVERING
        assert not fired.is_set()

        # Stop the heartbeats and the watchdog finally fires.
        silence_start = clock.now_mono()
        await clock.sleep(FAILSAFE_TIMEOUT_S + 1.0)
        await asyncio.wait_for(fired.wait(), timeout=2.0)
        await adapter.disconnect()
        await recorder.drain()

        actions = recorder.of_type(EventType.SAFETY_ACTION)
        assert len(actions) == 1
        # It fired during the silence, not while heartbeats were arriving.
        assert actions[0].ts_mono >= silence_start
    finally:
        await adapter.disconnect()
        await recorder.close()
        await bus.close()


# ----------------------------------------------------------------------
# Telemetry cadence (the durable 5 Hz rate of the event store)
# ----------------------------------------------------------------------
async def test_telemetry_is_published_at_five_hertz() -> None:
    adapter, bus, clock = await _connected_adapter()
    recorder = _Recorder(bus)
    try:
        await clock.sleep(2.1)
        # Stop telemetry before draining so the queue can actually empty.
        await adapter.disconnect()
        await recorder.drain()
        samples = [
            event
            for event in recorder.of_type(EventType.TELEMETRY)
            if event.source == DRONE_ID
        ]
        # 0.2 s period over 2.1 s → ten samples (allowing one boundary).
        assert 9 <= len(samples) <= 11
        timestamps = [event.ts_mono for event in samples]
        assert timestamps == sorted(timestamps)
        assert timestamps[1] - timestamps[0] == pytest.approx(0.2, abs=1e-6)
    finally:
        await adapter.disconnect()
        await recorder.close()
        await bus.close()
