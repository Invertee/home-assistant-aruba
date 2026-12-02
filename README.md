# Aruba Instant Presence

Track Wi-Fi presence from a locally managed Aruba Instant access point in Home Assistant. Setup is through **Settings → Devices & services** and requires no YAML. This custom integration targets Aruba Instant AOS 8 and requires Home Assistant 2026.11 or later. The first version has been developed against the Aruba interfaces described below. Live hardware verification is pending.

## Install

**HACS**

1. In HACS, open **⋮ → Custom repositories**.
2. Add `https://github.com/Invertee/home-assistant-aruba` with the **Integration** type.
3. Download **Aruba Instant Presence** and restart Home Assistant.

**Manual**

1. Copy `custom_components/aruba_instant_presence` into your Home Assistant `config/custom_components` directory.
2. Restart Home Assistant.

## Choose a connection

| Method | Account | Aruba setup |
| --- | --- | --- |
| REST API (recommended) | Use an account allowed to log in to the REST API and read `show clients`. If `view` is rejected, use a dedicated administrator account. | Enable `allow-rest-api`. Use the IPv4 address of the standalone or current conductor AP. |
| Web interface | Try your existing **View Only** account, such as `view`. | Use the existing local HTTPS management interface on the standalone AP or Virtual Controller. |

To enable the official REST API, sign in to the standalone or conductor AP as an administrator and run these commands in the Aruba CLI. [HPE Instant AOS 8 REST API guide](https://arubanetworking.hpe.com/techdocs/Aruba-Instant-8.x-Books/Instant-8.x-REST-API-Guide.pdf#page=8)

```text
configure terminal
allow-rest-api
end
commit apply
```

The Web interface option uses the client table that the Aruba dashboard reads over HTTPS. The endpoint is firmware-dependent. HPE documents View Only access in the web interface, and setup checks that your AP grants the selected account access to the client table. [HPE Instant AOS 8 user guide](https://arubanetworking.hpe.com/techdocs/Aruba-Instant-8.x-Books/Instant-8.x-User-Guide.pdf#page=154) · [Aruba web interface protocol reference](https://github.com/ngoviet/aruba_instant_ha/blob/main/custom_components/aruba_instant_ha/api.py)

## Set up in Home Assistant

1. Go to **Settings → Devices & services → Add integration** and search for **Aruba Instant Presence**.
2. Select **REST API** or **Web interface**, then enter the AP address, HTTPS port (usually `4343`), username and password.
3. If the AP uses a self-signed certificate, open its HTTPS page from your management network, inspect the certificate and copy its **SHA-256 fingerprint** into the setup form. With a trusted certificate valid for the configured address, leave the fingerprint field empty. After a self-signed certificate changes, verify its new fingerprint before updating it in Home Assistant.
4. Keep the default 30-second poll interval, or enter your own. To change any setting later, use **⋮ → Reconfigure** on the integration card.

A client is `home` while its MAC address is present in the AP's client list and `not_home` after a successful scan where it is absent. Known clients remain visible across restarts. A failed scan makes their trackers `unavailable` until the AP responds. Trackers can be assigned to people or used in automations. If a phone uses a different private Wi-Fi MAC for each network, each MAC appears as its own tracker.

When moving from the legacy `aruba` tracker, verify the new entities, update any people and automations that reference the old entities, then remove the old Aruba stanza and restart. The legacy device-tracker API is scheduled for removal in Home Assistant 2027.5. [Home Assistant deprecation notice](https://contributors.home-assistant.io/blog/2026/04/20/legacy-device-tracker-deprecation/)
