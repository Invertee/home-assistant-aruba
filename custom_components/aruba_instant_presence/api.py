"""Read the client table from the local Aruba Instant HTTPS interfaces."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any
from urllib.parse import quote, urlencode
from xml.etree import ElementTree

import aiohttp
from yarl import URL

from .const import MODE_REST

_COMMAND = "show clients"
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)
_MAC = re.compile(r"[0-9a-f]{12}")
_CLIENT_COUNT = re.compile(r"^\s*(?:Number of|Total) Clients\s*:\s*(\d+)\s*$", re.I)
_COLUMN = re.compile(r"\S+(?: \S+)*")
_COLUMN_ALIASES = {
    "ip": "ip address",
    "ipv6": "ipv6 address",
    "mac": "mac address",
    "accesspoint": "access point",
}
_SEPARATOR = re.compile(r"[-\s]+")


class ArubaError(Exception):
    """The AP could not supply a valid client list."""


class AuthenticationError(ArubaError):
    """The web interface rejected the account login."""


class AccessDenied(ArubaError):
    """The signed-in account could not read the client list."""


class CertificateError(ArubaError):
    """The AP certificate could not be verified."""


class RestUnavailable(ArubaError):
    """The documented REST endpoint is unavailable on this AP."""


class InvalidResponse(ArubaError):
    """The response did not contain the expected Aruba Instant data."""


class SessionExpired(ArubaError):
    """The web interface no longer accepts the session ID."""


@dataclass(frozen=True, slots=True)
class Client:
    """A client currently associated with the Aruba Instant network."""

    mac: str
    name: str | None
    ip: str | None
    ssid: str | None
    access_point: str | None


def normalize_mac(value: str) -> str:
    """Return a canonical MAC address or reject an invalid table value."""
    mac = value.strip().lower().replace(":", "").replace("-", "")
    if not _MAC.fullmatch(mac):
        raise InvalidResponse("Client table contains an invalid MAC address")
    return ":".join(mac[i : i + 2] for i in range(0, 12, 2))


def _parse_response(body: bytes) -> ElementTree.Element:
    """Accept only the XML response format used by the Instant UI."""
    try:
        xml = body.decode("utf-8-sig")
        if "<!DOCTYPE" in xml:
            raise InvalidResponse("Unexpected document type from AP")
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError):
        raise InvalidResponse(
            "Expected XML from the Aruba Instant web interface"
        ) from None
    if root.tag != "re":
        raise InvalidResponse("Unexpected Aruba Instant response format")
    return root


def _parse_login(body: bytes) -> str:
    root = _parse_response(body)
    if sid := root.findtext("data[@name='sid']", "").strip():
        return sid
    error = root.findtext("error", "").lower()
    if len(root) == 0 or any(
        hint in error
        for hint in ("login failed", "invalid credentials", "invalid password")
    ):
        raise AuthenticationError("Aruba Instant rejected the login")
    raise InvalidResponse("Aruba Instant did not return a session ID")


def _primary_ip(row: dict[str, str]) -> str | None:
    for column in ("ip address", "ipv6 address"):
        try:
            address = ip_address(row.get(column, ""))
        except ValueError:
            continue
        if not address.is_unspecified:
            return str(address)
    return None


def _column_name(heading: str) -> str:
    key = " ".join(heading.casefold().split())
    return _COLUMN_ALIASES.get(key, key)


def _client_from_row(row: dict[str, str]) -> Client:
    values = {
        key: value for key, value in row.items() if value not in {"", "-", "--", "N/A"}
    }
    return Client(
        mac=normalize_mac(values.get("mac address", "")),
        name=values.get("name"),
        ip=_primary_ip(values),
        ssid=values.get("essid") or values.get("network"),
        access_point=values.get("access point"),
    )


def parse_clients(body: bytes) -> dict[str, Client]:
    """Parse a complete client table, including a valid empty table."""
    root = _parse_response(body)
    output = root.find(f"output[@command='{_COMMAND}']")
    for response in (root, output):
        if response is None or (error := response.find("error")) is None:
            continue
        message = (error.text or "").casefold()
        if "session" in message and any(
            word in message for word in ("invalid", "expired", "timeout")
        ):
            raise SessionExpired("Aruba Instant session expired")
        if any(
            word in message
            for word in ("permission", "denied", "authoriz", "privilege")
        ):
            raise AccessDenied("The account cannot read the Aruba Instant client list")
        raise InvalidResponse("The AP could not provide its client list")

    response = root if output is None else output
    for table in response.findall("t"):
        headers = [header.text or "" for header in table.findall("th/h")]
        columns = [_column_name(header) for header in headers]
        if {"mac address", "access point"}.issubset(columns):
            break
    else:
        raise InvalidResponse("No Aruba Instant client table was found")

    clients: dict[str, Client] = {}
    for element in table.findall("r"):
        cells = [(cell.text or "").strip() for cell in element.findall("c")]
        if len(cells) != len(columns):
            raise InvalidResponse("Incomplete Aruba Instant client table row")
        client = _client_from_row(dict(zip(columns, cells, strict=True)))
        clients[client.mac] = client
    return clients


def _rest_payload(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        raise RestUnavailable("Expected a reply from the Instant REST API") from None
    if not isinstance(data, dict):
        raise InvalidResponse("Unexpected Aruba Instant REST response format")
    return data


def _rest_login(body: bytes) -> str:
    data = _rest_payload(body)
    sid = data.get("sid")
    if data.get("Status") == "Success" and isinstance(sid, str) and sid.strip():
        return sid.strip()
    message = str(data.get("Error message") or data.get("message") or "").casefold()
    if any(
        word in message for word in ("disabled", "not enabled", "master", "conductor")
    ):
        raise RestUnavailable("Enable the REST API on the standalone or conductor AP")
    if data.get("Status") == "Failed":
        raise AuthenticationError("Aruba Instant rejected the REST login")
    raise InvalidResponse("Aruba Instant REST login did not return a session ID")


def parse_rest_clients(body: bytes) -> dict[str, Client]:
    """Read the fixed-width CLI table returned by REST and reject partial scans."""
    data = _rest_payload(body)
    status = str(data.get("Status-code"))
    if status == "1":
        raise SessionExpired("Aruba Instant REST session expired")
    if status == "7":
        raise RestUnavailable(
            "The REST address must point to the standalone or conductor AP"
        )
    output = data.get("Command output")
    if status != "0" or not isinstance(output, str):
        message = str(data.get("Error message") or data.get("message") or "").casefold()
        if any(
            word in message
            for word in ("permission", "denied", "authoriz", "privilege")
        ):
            raise AccessDenied("The account cannot read the Aruba Instant client list")
        raise InvalidResponse("The REST API did not provide the client list")

    lines = output.replace("\\r", "\r").replace("\\n", "\n").splitlines()
    count = next(
        (int(m[1]) for line in lines if (m := _CLIENT_COUNT.fullmatch(line))), None
    )
    for index, line in enumerate(lines):
        headings = [(m.start(), _column_name(m[0])) for m in _COLUMN.finditer(line)]
        if {"name", "ip address", "mac address"}.issubset(name for _, name in headings):
            break
    else:
        if count == 0 and any(
            line.strip().casefold() == "client list" for line in lines
        ):
            return {}
        raise InvalidResponse("No Aruba Instant REST client table was found")

    rows = 0
    clients: dict[str, Client] = {}
    for line in lines[index + 1 :]:
        stripped = line.strip()
        if _CLIENT_COUNT.fullmatch(line) or stripped.casefold().startswith(
            "info timestamp"
        ):
            break
        if not stripped or _SEPARATOR.fullmatch(line):
            continue
        row = {
            name: line[begin:end].strip()
            for (begin, name), end in zip(
                headings, [start for start, _ in headings[1:]] + [None], strict=True
            )
        }
        client = _client_from_row(row)
        clients[client.mac] = client
        rows += 1
    if count is not None and rows != count:
        raise InvalidResponse(
            "The Aruba Instant REST client count did not match the table"
        )
    return clients


class ArubaInstant:
    """Keep one authenticated session and request only the client table."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        fingerprint: str = "",
        mode: str = MODE_REST,
    ) -> None:
        self._session = session
        self._url = URL.build(scheme="https", host=host, port=port)
        self._use_rest = mode == MODE_REST
        self._ssl = (
            aiohttp.Fingerprint(bytes.fromhex(fingerprint)) if fingerprint else True
        )
        self._username = username
        self._password = password
        self._sid: str | None = None
        self._lock = asyncio.Lock()

    async def _request(
        self, action: str, path: str, fields: dict[str, str], *, query: bool = False
    ) -> bytes:
        url = self._url.with_path(path)
        if query:
            # Instant REST documents percent-encoded spaces in the command argument.
            url = URL(f"{url}?{urlencode(fields, quote_via=quote)}", encoded=True)
        try:
            async with self._session.request(
                "GET" if query else "POST",
                url,
                data=fields if not (query or self._use_rest) else None,
                json=fields if self._use_rest and not query else None,
                headers={"Content-Type": "application/json"}
                if self._use_rest
                else None,
                ssl=self._ssl,
                timeout=_REQUEST_TIMEOUT,
                allow_redirects=False,
                raise_for_status=False,
            ) as response:
                if response.status in (401, 403):
                    if action == "login":
                        raise AuthenticationError("Aruba Instant rejected the login")
                    if response.status == 401:
                        raise SessionExpired("Aruba Instant session expired")
                    raise AccessDenied(
                        "The account cannot read the Aruba Instant client list"
                    )
                if self._use_rest and response.status in (404, 405, 501):
                    raise RestUnavailable(
                        "Enable the REST API on the standalone or conductor AP"
                    )
                if response.status != 200:
                    raise ArubaError(f"Aruba Instant returned HTTP {response.status}")
                body = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    body.extend(chunk)
                    if len(body) > _MAX_RESPONSE_BYTES:
                        raise InvalidResponse(
                            "The Aruba Instant response was too large"
                        )
                return bytes(body)
        except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
            raise CertificateError(
                "Could not verify the Aruba Instant certificate"
            ) from None
        except (aiohttp.ClientError, TimeoutError):
            # aiohttp exceptions can include the request URL and its session ID.
            raise ArubaError(
                "Could not communicate with Aruba Instant over HTTPS"
            ) from None

    async def _login(self) -> str:
        credentials = {"user": self._username, "passwd": self._password}
        if self._use_rest:
            return _rest_login(await self._request("login", "/rest/login", credentials))
        return _parse_login(
            await self._request(
                "login",
                "/swarm.cgi",
                {"opcode": "login", "refresh": "false", **credentials},
            )
        )

    async def _read_clients(self, sid: str) -> dict[str, Client]:
        if self._use_rest:
            return parse_rest_clients(
                await self._request(
                    "show",
                    "/rest/show-cmd",
                    {"iap_ip_addr": self._url.host or "", "cmd": _COMMAND, "sid": sid},
                    query=True,
                )
            )
        return parse_clients(
            await self._request(
                "show",
                "/swarm.cgi",
                {
                    "opcode": "show",
                    "cmd": _COMMAND,
                    "ip": "127.0.0.1",
                    "refresh": "false",
                    "sid": sid,
                },
                query=True,
            )
        )

    async def async_get_clients(self) -> dict[str, Client]:
        """Read associated clients and renew an expired session once."""
        async with self._lock:
            if self._sid is None:
                self._sid = await self._login()
            try:
                return await self._read_clients(self._sid)
            except SessionExpired:
                self._sid = None
                self._sid = await self._login()
            try:
                return await self._read_clients(self._sid)
            except SessionExpired:
                self._sid = None
                raise

    async def async_close(self) -> None:
        """Release the AP's session when Home Assistant unloads the entry."""
        async with self._lock:
            sid, self._sid = self._sid, None
            if sid is not None:
                try:
                    if self._use_rest:
                        await self._request("logout", "/rest/logout", {"sid": sid})
                    else:
                        await self._request(
                            "logout", "/swarm.cgi", {"opcode": "logout", "sid": sid}
                        )
                except ArubaError:
                    # The AP may have already expired the session or gone offline.
                    pass
