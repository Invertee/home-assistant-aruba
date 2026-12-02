"""Set up Aruba Instant Presence from a Home Assistant config entry."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ArubaError, ArubaInstant, AuthenticationError, Client
from .const import (
    CONF_CONNECTION_MODE,
    CONF_FINGERPRINT,
    CONF_POLL_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODE_REST,
)

_LOGGER = logging.getLogger(__name__)
_PLATFORMS = [Platform.DEVICE_TRACKER]


@callback
def create_client(hass: HomeAssistant, config: Mapping[str, Any]) -> ArubaInstant:
    """Use the Home Assistant HTTP session for the configured AP."""
    return ArubaInstant(
        async_get_clientsession(hass),
        config[CONF_HOST],
        config[CONF_PORT],
        config[CONF_USERNAME],
        config[CONF_PASSWORD],
        config.get(CONF_FINGERPRINT, ""),
        config.get(CONF_CONNECTION_MODE, MODE_REST),
    )


class ArubaCoordinator(DataUpdateCoordinator[dict[str, Client]]):
    """Provide each tracker with the same complete client snapshot."""

    def __init__(self, hass: HomeAssistant, entry: ArubaConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.data.get(CONF_POLL_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
            always_update=False,
        )
        self.client = create_client(hass, entry.data)

    async def _async_update_data(self) -> dict[str, Client]:
        try:
            return await self.client.async_get_clients()
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ArubaError as err:
            raise UpdateFailed(str(err)) from err

    async def async_shutdown(self) -> None:
        """Stop polling and end the Instant UI session."""
        await super().async_shutdown()
        await self.client.async_close()


type ArubaConfigEntry = ConfigEntry[ArubaCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ArubaConfigEntry) -> bool:
    """Fetch the initial client snapshot and load the trackers."""
    coordinator = ArubaCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ArubaConfigEntry) -> bool:
    """Unload the tracker platform."""
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)
