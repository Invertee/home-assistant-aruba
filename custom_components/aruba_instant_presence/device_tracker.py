"""Expose Wi-Fi association as Home Assistant device tracker entities."""

from __future__ import annotations

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ArubaConfigEntry, ArubaCoordinator
from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ArubaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add known clients on startup and discover new clients on each poll."""
    coordinator = entry.runtime_data
    prefix = f"{entry.entry_id}_"
    restored = {
        entity.unique_id.removeprefix(prefix)
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "device_tracker"
        and entity.platform == DOMAIN
        and entity.unique_id.startswith(prefix)
    }
    added: set[str] = set()

    @callback
    def add_trackers(macs: set[str]) -> None:
        if new_macs := macs - added:
            async_add_entities(
                [
                    ArubaTracker(coordinator, prefix, mac, mac in restored)
                    for mac in sorted(new_macs)
                ]
            )
            added.update(new_macs)

    @callback
    def async_discover_clients() -> None:
        if coordinator.last_update_success:
            add_trackers(set(coordinator.data))

    add_trackers(restored | coordinator.data.keys())
    # This listener keeps polling even when no trackers are currently enabled.
    entry.async_on_unload(coordinator.async_add_listener(async_discover_clients))


class ArubaTracker(CoordinatorEntity[ArubaCoordinator], ScannerEntity):
    """Track a client by its MAC address within this config entry."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_entity_registry_enabled_default = True

    def __init__(
        self, coordinator: ArubaCoordinator, prefix: str, mac: str, restored: bool
    ) -> None:
        super().__init__(coordinator)
        self._attr_mac_address = mac
        self._attr_unique_id = f"{prefix}{mac}"
        client = coordinator.data.get(mac)
        name = client.name if client else None
        if name is None and not restored:
            name = mac
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)}, name=name
        )

    @property
    def unique_id(self) -> str:
        """Scope the MAC to its Aruba controller entry."""
        return self._attr_unique_id

    @property
    def is_connected(self) -> bool:
        """Return whether the AP reported this MAC in the latest snapshot."""
        return self._attr_mac_address in self.coordinator.data

    @property
    def hostname(self) -> str | None:
        """Return the name reported by the access point, if known."""
        client = self.coordinator.data.get(self._attr_mac_address)
        return client.name if client else None

    @property
    def ip_address(self) -> str | None:
        """Return the connected client's current IP address."""
        client = self.coordinator.data.get(self._attr_mac_address)
        return client.ip if client else None

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Expose the SSID and AP when the client is connected."""
        if not (client := self.coordinator.data.get(self._attr_mac_address)):
            return None
        return {
            key: value
            for key, value in {
                "ssid": client.ssid,
                "access_point": client.access_point,
            }.items()
            if value is not None
        }
