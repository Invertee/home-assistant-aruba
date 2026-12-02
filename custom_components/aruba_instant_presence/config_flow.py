"""Configure the AP, credentials, and poll interval from Home Assistant."""

from __future__ import annotations

import re
from ipaddress import ip_address
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import create_client
from .api import (
    AccessDenied,
    ArubaError,
    AuthenticationError,
    CertificateError,
    InvalidResponse,
    RestUnavailable,
)
from .const import (
    CONF_CONNECTION_MODE,
    CONF_FINGERPRINT,
    CONF_POLL_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODE_REST,
    MODE_WEB_UI,
)

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
_INTERVAL = vol.All(vol.Coerce(int), vol.Range(min=10, max=600))
_MODE = SelectSelector(
    SelectSelectorConfig(
        options=[MODE_REST, MODE_WEB_UI], translation_key=CONF_CONNECTION_MODE
    )
)


def _normalize_host(value: str) -> str:
    host = value.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if "%" in host:
        raise ValueError
    try:
        return str(ip_address(host))
    except ValueError:
        host = host.removesuffix(".")
    if len(host) > 253 or not all(_LABEL.fullmatch(part) for part in host.split(".")):
        raise ValueError
    return host


class ArubaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create or update an Aruba Instant Presence entry."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a new access point or Virtual Controller."""
        return await self._async_connection_step("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update a saved access point, credentials, or poll interval."""
        return await self._async_connection_step(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Prompt for new credentials when the access point rejects a login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Test new credentials against the saved Aruba Instant endpoint."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        username = entry.data[CONF_USERNAME]
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            if not username or not user_input[CONF_PASSWORD]:
                errors["base"] = "invalid_auth"
            else:
                data = {**entry.data, **user_input, CONF_USERNAME: username}
                if error := await self._async_validate(data):
                    errors["base"] = error
                else:
                    return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=username): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD,
                }
            ),
            errors=errors,
        )

    async def _async_connection_step(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        saved = {} if entry is None else entry.data
        suggested = saved if user_input is None else user_input
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(user_input)
            try:
                data[CONF_HOST] = _normalize_host(data[CONF_HOST])
            except ValueError:
                errors[CONF_HOST] = "invalid_host"
            else:
                if data[CONF_CONNECTION_MODE] == MODE_REST:
                    try:
                        ipv4 = ip_address(data[CONF_HOST]).version == 4
                    except ValueError:
                        ipv4 = False
                    if not ipv4:
                        errors[CONF_HOST] = "rest_ipv4"

            fingerprint = re.sub(r"[:\s]", "", data.get(CONF_FINGERPRINT, "")).lower()
            if fingerprint and not _FINGERPRINT.fullmatch(fingerprint):
                errors[CONF_FINGERPRINT] = "invalid_fingerprint"
            data[CONF_FINGERPRINT] = fingerprint

            data[CONF_USERNAME] = data[CONF_USERNAME].strip()
            if data[CONF_HOST] == saved.get(CONF_HOST) and data[CONF_PORT] == saved.get(
                CONF_PORT
            ):
                data[CONF_PASSWORD] = data.get(CONF_PASSWORD) or saved.get(
                    CONF_PASSWORD
                )
            else:
                data[CONF_PASSWORD] = data.get(CONF_PASSWORD)
            if not data[CONF_USERNAME] or not data[CONF_PASSWORD]:
                errors["base"] = "invalid_auth"

            if not errors:
                endpoint = {CONF_HOST: data[CONF_HOST], CONF_PORT: data[CONF_PORT]}
                self._async_abort_entries_match(endpoint)
                if error := await self._async_validate(data):
                    errors["base"] = error
                else:
                    # Check again after network I/O in case another flow added it.
                    self._async_abort_entries_match(endpoint)
                    title = f"Aruba Instant ({data[CONF_HOST]})"
                    if entry is not None:
                        return self.async_update_reload_and_abort(
                            entry, title=title, data=data
                        )
                    return self.async_create_entry(title=title, data=data)

        password_field = vol.Required if entry is None else vol.Optional
        schema = vol.Schema(
            {
                vol.Required(CONF_CONNECTION_MODE, default=MODE_REST): _MODE,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): _PORT,
                vol.Required(CONF_USERNAME): str,
                password_field(CONF_PASSWORD): _PASSWORD,
                vol.Optional(CONF_FINGERPRINT): str,
                vol.Required(
                    CONF_POLL_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): _INTERVAL,
            }
        )
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {
                    key: value
                    for key, value in suggested.items()
                    if key != CONF_PASSWORD
                },
            ),
            errors=errors,
        )

    async def _async_validate(self, data: dict[str, Any]) -> str | None:
        client = create_client(self.hass, data)
        try:
            await client.async_get_clients()
        except CertificateError:
            return "certificate_error"
        except RestUnavailable:
            return "rest_unavailable"
        except AuthenticationError:
            return "invalid_auth"
        except AccessDenied:
            return "access_denied"
        except InvalidResponse:
            return "invalid_response"
        except ArubaError:
            return "cannot_connect"
        finally:
            await client.async_close()
        return None
