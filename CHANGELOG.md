# Changelog

## Unreleased

- Add optional Smart Life QR setup to retrieve device IDs, local keys, and product IDs. Sensor communication remains local.

## 0.1.0-alpha.1

Initial prerelease for battery-powered Tuya Wi-Fi temperature and humidity sensors with a reachable local TCP interface during their wake window. It adds a companion config entry, offline setup, read-only DPS mappings, timestamped state retention, and bounded reconnection. Standard devices remain with their existing Tuya Local entries.

Software compatibility was exercised with Home Assistant `2026.11.0` and `2026.11.3`, Tuya Local `2026.11.2`, and TinyTuya `1.21.2`. The HACS minimum is Home Assistant `2026.11.0`. [Exact Tuya Local commit and test targets](compatibility.yaml)

The intended sensor’s firmware, protocol, DPS mapping, and operation without internet access require [physical-device verification](docs/hardware-verification.md).

Before moving an existing sensor, disable its Tuya Local config entry and let Home Assistant unload it. The companion creates its own entities. Update automations and dashboards that referenced the previous entity IDs. See [installation and removal](docs/installation.md).
