"""Build HAL adapters from ``fleet_registry.yaml`` and active profile (A5)."""

from __future__ import annotations

from aegis.contracts import UnsupportedCapability
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus
from aegis.core.fleet_registry import Fleet

from .base_adapter import BaseDroneAdapter
from .sim_lite import SimLiteAdapter

__all__ = ["AdapterFactory", "build_adapters"]


class AdapterFactory:
    """Instantiate safety-compatible HAL adapters for a deployment profile."""

    @staticmethod
    def build_adapters(
        fleet: Fleet,
        *,
        clock: Clock,
        bus: EventBus,
        profile: str = "sim_lite",
    ) -> dict[str, BaseDroneAdapter]:
        """Build adapters matching ``profile`` from ``fleet``."""
        adapters: dict[str, BaseDroneAdapter] = {}
        for entry in fleet:
            if entry.adapter == "sim_lite":
                if profile in {"sim_lite", "sim_full"}:
                    is_rescue = (
                        entry.capabilities.has_payload_drop
                        or entry.capabilities.has_tow_hook
                    )
                    adapters[entry.drone_id] = SimLiteAdapter(
                        entry.drone_id,
                        clock=clock,
                        bus=bus,
                        home_enu=(entry.home[0], entry.home[1]),
                        max_speed_ms=entry.capabilities.max_speed_ms,
                        rescue=is_rescue,
                    )
            elif entry.adapter == "esp32_udp":
                if profile == "hil_indoor":
                    raise UnsupportedCapability(
                        entry.drone_id,
                        "esp32_udp_adapter",
                    )
            elif entry.adapter == "mavlink":
                if profile == "field":
                    raise UnsupportedCapability(
                        entry.drone_id,
                        "mavlink_adapter",
                    )
            else:
                raise ValueError(
                    f"{entry.drone_id}: unknown adapter type {entry.adapter!r}"
                )

        if not adapters:
            raise ValueError(f"no adapters available in fleet for profile {profile!r}")
        return adapters


def build_adapters(
    fleet: Fleet,
    *,
    clock: Clock,
    bus: EventBus,
    profile: str = "sim_lite",
) -> dict[str, BaseDroneAdapter]:
    """Convenience wrapper around :meth:`AdapterFactory.build_adapters`."""
    return AdapterFactory.build_adapters(
        fleet, clock=clock, bus=bus, profile=profile
    )
