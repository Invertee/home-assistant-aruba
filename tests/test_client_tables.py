"""Check that incomplete AP results cannot mark devices away."""

import json
import unittest

from custom_components.aruba_instant_presence.api import (
    InvalidResponse,
    SessionExpired,
    parse_clients,
    parse_rest_clients,
)

_MAC = "02:00:00:00:00:01"
_CELLS = (
    "Name",
    "IP Address",
    "MAC Address",
    "OS",
    "ESSID",
    "Access Point",
    "IPv6 Address",
)
_WIDTHS = (18, 17, 20, 12, 18, 16, 20)


def rest_table(*rows, count):
    """Build the fixed-width command output returned inside a REST reply."""

    def padded(values):
        return "".join(
            value.ljust(width) for value, width in zip(values, _WIDTHS, strict=True)
        )

    output = ["Client List", "-----------", padded(_CELLS)]
    output.extend(padded(row) for row in rows)
    output.append(f"Number of Clients :{count}")
    return json.dumps(
        {"Status-code": 0, "Command output": "\r\n".join(output)}
    ).encode()


class TestClientTables(unittest.TestCase):
    def test_rest_keeps_spaces_and_empty_columns(self):
        row = ("My Phone", "0.0.0.0", _MAC, "", "Home WiFi", "Hall AP", "2001:db8::1")
        client = parse_rest_clients(rest_table(row, count=1))[_MAC]
        self.assertEqual(client.name, "My Phone")
        self.assertEqual(client.ssid, "Home WiFi")
        self.assertEqual(client.access_point, "Hall AP")
        self.assertEqual(client.ip, "2001:db8::1")

    def test_rest_empty_table_and_partial_table(self):
        self.assertEqual(parse_rest_clients(rest_table(count=0)), {})
        with self.assertRaises(InvalidResponse):
            parse_rest_clients(rest_table(count=1))

    def test_rest_invalid_payload_and_expired_session(self):
        with self.assertRaises(InvalidResponse):
            parse_rest_clients(
                b'{"Status-code": 0, "Command output": "No such command"}'
            )
        with self.assertRaises(SessionExpired):
            parse_rest_clients(b'{"Status-code": 1, "message": "Invalid session id"}')

    def test_web_table_accepts_a_real_empty_scan_only(self):
        header = b"<th><h>MAC Address</h><h>Access Point</h></th>"
        self.assertEqual(parse_clients(b"<re><t>" + header + b"</t></re>"), {})
        with self.assertRaises(InvalidResponse):
            parse_clients(b"<re/>")
        with self.assertRaises(InvalidResponse):
            parse_clients(b"<re><t>" + header + b"<r><c>invalid</c></r></t></re>")

    def test_web_wrapped_table_retains_mac_and_access_point(self):
        xml = b"""<re><output command="show clients"><t>
          <th><h>Name</h><h>MAC Address</h><h>Access Point</h></th>
          <r><c>My Phone</c><c>02-00-00-00-00-01</c><c>Hall AP</c></r>
        </t></output></re>"""
        self.assertEqual(parse_clients(xml)[_MAC].access_point, "Hall AP")


if __name__ == "__main__":
    unittest.main()
