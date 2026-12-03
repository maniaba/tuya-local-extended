# Changelog

## Unreleased

- Read a sleeping device's local DPS during setup. Use the captured values in the manual mapping form or copy a sanitized prompt for mapping help.

## 0.1.0-alpha.2

Add optional **Smart Life cloud-assisted device setup**. Scan a QR code in the Smart Life or Tuya Smart app and choose a sensor to import its Device ID, local key and product ID when available. Enter the sensor's LAN address and select its protocol and DPS mapping in Home Assistant. Cloud authorization is used only during setup.

Updating from alpha.1 preserves configured sensors. The QR option is available when adding an integration entry. The published alpha targets Home Assistant 2026.11.0 or later. Coexistence is tested with Tuya Local 2026.11.2.

## 0.1.0-alpha.1

Initial prerelease for battery-powered Tuya Wi-Fi temperature and humidity sensors with a reachable local TCP interface during their wake window. It adds a companion config entry, offline setup, read-only DPS mappings, timestamped state retention, and bounded reconnection. Standard devices remain with their existing Tuya Local entries.

Software compatibility was exercised with Home Assistant `2026.11.0` and `2026.11.3`, Tuya Local `2026.11.2`, and TinyTuya `1.21.2`. The HACS minimum is Home Assistant `2026.11.0`. [Exact Tuya Local commit and test targets](compatibility.yaml)

The intended sensor’s firmware, protocol, DPS mapping, and operation without internet access require [physical-device verification](docs/hardware-verification.md).

Before moving an existing sensor, disable its Tuya Local config entry and let Home Assistant unload it. The companion creates its own entities. Update automations and dashboards that referenced the previous entity IDs. See [installation and removal](docs/installation.md).
