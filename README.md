# Tuya Local Extended

Tuya Local Extended is a Home Assistant custom integration for battery-powered Tuya Wi-Fi sensors that expose a local TCP service during their wake window. Register a sensor while it sleeps, map the temperature, humidity and battery datapoints you have identified, and keep each last valid measurement available until it expires.

The companion is distributed separately through HACS. [Tuya Local](https://github.com/make-all/tuya-local) can continue to manage switches, outlets and other standard devices. Installing Tuya Local is optional for the companion. The separate engine owns only sensors registered with it and uses a read-only subset of device profiles. LocalTuya's sleep handling informed the research. [Architecture decision](docs/architecture/ADR-001-extension-strategy.md) · [Source and license research](docs/research/).

## Alpha status

- **Implemented** · Offline and manual setup, optional Smart Life credential import, local TinyTuya TCP probes, configurable retention and expiry, restored measurements, and a separate device and entity registry lifecycle.
- **Automated compatibility** · See the [validated matrix](docs/compatibility.md) for exact Tuya Local, TinyTuya and Home Assistant versions. The compatibility check pauses the companion when the installed Tuya Local release is outside the validated version.
- **Hardware verification pending** · No particular retail sensor or firmware is claimed. The generic white temperature/humidity sensor has an unconfirmed device ID format, protocol and DPS mapping. Cloud-independent operation on that sensor is also pending.

The integration communicates directly with the sensor. Optional Smart Life setup uses the cloud once to retrieve device credentials. Ongoing measurements use the local network. Some firmware only reports through the cloud or exposes a TCP wake window too short for reliable polling. Verify fresh local measurements on the physical device and repeat with the sensor's internet access blocked before treating it as cloud-independent. A longer timeout preserves readings already received. It cannot make the sensor open a local TCP session or return fresh DPS.

## Install and configure

`0.1.0-alpha.5` retries promptly during short wake windows and lets you tune polling when wake announcements do not reach Home Assistant.

1. In HACS, add `https://github.com/maniaba/tuya-local-extended` as a custom repository of type **Integration** and select **v0.1.0-alpha.5**. For manual installation, place the release archive's `custom_components/tuya_local_extended` directory inside your Home Assistant configuration directory and restart Home Assistant. [Installation instructions](docs/installation.md).
2. Open **Settings → Devices & services → Add Integration → Tuya Local Extended**. Choose **Smart Life cloud-assisted device setup** to import credentials or **Add new sleeping device** to enter them manually. If Tuya Local already owns the sensor, first disable its entry and wait for it to unload, then choose **Transfer existing Tuya Local device**. The transfer creates new companion entities. [Migration instructions](docs/installation.md#transfer-an-existing-device).
3. Confirm the device ID and local key, then enter the IPv4 address or hostname and select the protocol. Select a profile, read the device's DPS to guide mapping, or enter known DPS IDs manually. Enter a maximum measurement age, then run **Test local connection** during a wake window or choose **Set up without a connection test**. Offline entities start unavailable until a valid reading arrives. [Configuration examples](docs/configuration.md).
4. Confirm that Home Assistant receives a changed reading with a later **Last local report** timestamp. [Hardware verification guide](docs/hardware-verification.md).

For a routed network, use a DHCP reservation and allow Home Assistant to reach the sensor's TCP port 6668 with return traffic. UDP discovery can help on a shared broadcast domain and is optional. The companion falls back to bounded unicast attempts. [Cross-VLAN troubleshooting and diagnostics](docs/troubleshooting.md).

[Custom YAML profiles](docs/device_profiles.md) let you store read-only mappings under `/config/tuya_local_extended/devices/`. [Configuration](docs/configuration.md) covers sleep timeout semantics, diagnostics, options and reconfiguration. [Installation](docs/installation.md#disable-or-remove) covers disabling and uninstalling.

## License

Tuya Local Extended is MIT licensed. Tuya Local and TinyTuya are MIT-licensed projects. The GPL-3.0 LocalTuya repositories were architectural references and their implementation code is excluded. Refer to the [upstream analysis](docs/research/upstream-analysis.md), [sleep-support analysis](docs/research/sleep-support-analysis.md) and [license](LICENSE).
