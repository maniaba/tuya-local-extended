# Changelog

## 0.1.0-alpha.5

- Retry briefly when a sleeping sensor announces itself, even if a regular probe is already running. A matching announcement can trigger up to three probes over a five-second window.
- Allow a per-device retry delay as low as one second for sensors whose wake announcements do not reach Home Assistant. Diagnostics show when the integration accepted the most recent wake hint.
- Accept a separately authenticated report that follows a rejected status request on the same connection. The rejection itself does not update measurements.

Existing entries and their measurement expiry settings carry over from alpha.4. HACS requires Home Assistant 2026.11.0 or later. Coexistence was tested with Tuya Local 2026.11.2 on Home Assistant 2026.11.0 and 2026.11.3. Automatic reporting during a natural wake still needs verification on the physical sensor.

## 0.1.0-alpha.4

- Bundle a selectable TH05 Wi-Fi profile and suggest it when a verified response fits its temperature, humidity, and battery status mapping.
- Make the DPS mapping prompt return tentative field values and a verification step even when display readings are missing.
- Keep fresh measurements visible through missed probes and transient protocol errors when **Keep measurements during sleep** is enabled. Each measurement expires at its configured maximum age, which defaults to 60 minutes. Rejected status requests on a verified session leave the last measurement time unchanged. A new valid reading restores availability for that datapoint.

Existing entries carry over from alpha.3. HACS requires Home Assistant 2026.11.0 or later. Coexistence was tested with Tuya Local 2026.11.2 on Home Assistant 2026.11.0 and 2026.11.3. The TH05 Wi-Fi mapping is a suggestion to verify against the actual sensor.

## 0.1.0-alpha.3

- Choose **Read datapoints from device** during setup to try local reads for up to 60 seconds while the sensor wakes.
- Use captured DPS IDs and values in **Manual DPS mapping**. The form filters the choices by compatible data types and accepts manual IDs. Confirm each role and scale against the actual readings.
- Copy **Prompt for mapping help** with the sanitized response, the exact mapping fields, and space for readings from the sensor display or app. The locally generated prompt excludes the local key, Device ID, and IP address.

Existing device configurations carry over from alpha.2. Smart Life QR setup is still available for importing the device ID and local key. The new mapping flow has been tested with simulated responses and awaits a physical sensor test.

## 0.1.0-alpha.2

Add optional **Smart Life cloud-assisted device setup**. Scan a QR code in the Smart Life or Tuya Smart app and choose a sensor to import its Device ID, local key and product ID when available. Enter the sensor's LAN address and select its protocol and DPS mapping in Home Assistant. Cloud authorization is used only during setup.

Updating from alpha.1 preserves configured sensors. The QR option is available when adding an integration entry. The published alpha targets Home Assistant 2026.11.0 or later. Coexistence is tested with Tuya Local 2026.11.2.

## 0.1.0-alpha.1

Initial prerelease for battery-powered Tuya Wi-Fi temperature and humidity sensors with a reachable local TCP interface during their wake window. It adds a companion config entry, offline setup, read-only DPS mappings, timestamped state retention, and bounded reconnection. Standard devices remain with their existing Tuya Local entries.

Software compatibility was exercised with Home Assistant `2026.11.0` and `2026.11.3`, Tuya Local `2026.11.2`, and TinyTuya `1.21.2`. The HACS minimum is Home Assistant `2026.11.0`. [Exact Tuya Local commit and test targets](compatibility.yaml)

The intended sensor’s firmware, protocol, DPS mapping, and operation without internet access require [physical-device verification](docs/hardware-verification.md).

Before moving an existing sensor, disable its Tuya Local config entry and let Home Assistant unload it. The companion creates its own entities. Update automations and dashboards that referenced the previous entity IDs. See [installation and removal](docs/installation.md).
