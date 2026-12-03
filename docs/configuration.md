# Configuring a sleeping sensor

From **Settings → Devices & services → Add Integration → Tuya Local Extended**, choose **Add new sleeping device**. Enter its local key using the password field. Use the device's current IPv4 address, a DHCP reservation, or a hostname that reliably resolves to an IPv4 address from Home Assistant. Select protocol **3.3**, **3.4** or **3.5** based on observed behavior. The alpha keeps the selected protocol through sleep.

## Smart Life cloud-assisted setup

1. Choose **Smart Life cloud-assisted device setup** in the integration menu. In Smart Life or Tuya Smart, find **Me → Settings → Account and Security → User Code**. Enter it exactly as shown.
2. Scan the QR code from inside the app, confirm authorization there, and submit the Home Assistant form.
3. Select the standalone sensor. The integration imports its name, Device ID, local key, and product ID when available. The local key is used without displaying it. Sleeping devices can appear even when offline.
4. Enter the sensor's local IPv4 address or hostname, choose its Tuya protocol, and continue to the profile or manual mapping. Check your router's DHCP leases for the local address.

Home Assistant needs internet access during this optional setup. The flow discards the QR challenge and account tokens after listing the devices. It does not save a cloud account, start a cloud subscription, or contact Smart Life during routine measurement collection. The setup uses the [Tuya Device Sharing SDK](https://github.com/tuya/tuya-device-sharing-sdk). If you already have the device ID and local key, choose **Add new sleeping device** for the manual flow.

## Read datapoints before mapping

In **Select a sensor mapping**, choose **Read datapoints from device**. Wake the device when Home Assistant starts listening. It tries a short local read about once per second for up to 60 seconds. A captured result shows the validated protocol, the number of attempts, and the shareable DPS values.

Select and copy the **Prompt for mapping help** to use it in an AI assistant of your choice. The prompt asks for provisional DPS and scale candidates and a quick check to verify them. Add simultaneous readings from the sensor display or app when you have them. Device IDs, local keys, addresses, and arbitrary device text are omitted or redacted. Tuya Local Extended displays the prompt locally, and you choose whether to share it.

If **Review suggested profiles** appears, choose it to use a ready-made mapping. For **TH05 Wi-Fi**, the profile maps DPS 1 × 0.1 in °C, DPS 2 × 1 in %, and DPS 3 to the battery status. The profile is also listed before capture for manual selection. A suggested match tells you which mappings fit the reported data types. Confirm the readings against your sensor before saving. [Wi-Fi TH05 datapoints](https://github.com/rospogrigio/localtuya/issues/1790)

Choose **Continue to manual mapping** to see the captured datapoint IDs and observed values under fields with compatible types. Numeric values can appear under several roles. Confirm what each datapoint means before selecting it, and enter a scale based on the display readings. You can enter an ID manually if it was missing from that reply. If the wake window is missed, choose **Read the device again** or continue with a known mapping.

## Example mapping

Suppose a local probe returns temperature DPS 12 with raw value `-56`, humidity DPS 15 with raw value `487` and battery status DPS 19 with raw value `middle`. The following mapping is illustrative and has no hardware attribution.

| Role | DPS | Scale or values | Home Assistant reading |
|---|---:|---|---|
| Temperature | 12 | Multiply by 0.1 in °C | −5.6 °C |
| Humidity | 15 | Multiply by 0.1 | 48.7% |
| Battery status | 19 | `low,middle,high` | `middle` |

Enter only confirmed datapoints. Temperature can be Celsius or Fahrenheit. Humidity and real battery percentage must decode to 0–100. An enum displays the reported label, and a low-battery binary sensor requires a genuine boolean DPS. Select **Manual DPS mapping** or use an explicit [YAML profile](device_profiles.md).

## Verification and offline setup

Choose **Test local connection** and briefly wake the sensor according to its user guide. A successful test confirms that the local response contained valid values for all selected roles. A valid partial response can update matching roles during normal operation. Setup reports timeout, reachability, local authentication, protocol, no-DPS and mapping failures separately where the wire protocol provides sufficient information. Timeouts can occur during sleep or due to network filtering. Pairing mode may change the local key.

When **Allow saving without a verified local measurement** is on, choose **Set up without a connection test** to save the mapping explicitly while offline. If a test captures values compatible with a profile, its product identity or its opt-in DPS pattern can suggest a mapping. Following offline setup, a verified response can provide suggestions the next time you **Reconfigure**. Select and confirm any mapping change yourself.

## Sleep and reconnect settings

| Setting | Default | Range or behavior |
|---|---|---|
| Maximum measurement age | 3600 seconds | Integer from 300–86400. Examples include 300, 900, 1800, 3600, 7200, 21600, 43200 and 86400. |
| Local connection timeout | 3 seconds | 0.5–10 seconds for one probe. |
| Minimum retry interval | 5 seconds | 1–600 seconds. Wake announcements can start a short series of probes, with a separate cooldown of at least 5 seconds. |
| Maximum retry delay | 60 seconds | At least the minimum and at most 3600 seconds. |
| Keep measurements during sleep | On | Preserve individually fresh values after missed or rejected probes, including ambiguous protocol errors. Confirmed authentication failures make the entities unavailable immediately. |
| Restore after restart | On | Persist verified values and their original timestamps. |
| Discovery hints | On | Accept limited broadcasts where supported. Manual address polling remains available. |
| Allow offline setup | On | Allow explicit registration before a successful connection. |
| Enable local communication | On | Applies only to this explicitly configured companion entry. |

Each measurement becomes unavailable at its own deadline, including when there are no network events. A partial response renews only the datapoints actually present and valid. The timeout does not control the device's report interval or power state. After a successful measurement the companion closes the socket and waits before polling again. It uses backoff when the connection fails and can use discovery to shorten the wait.

For a sensor with a short wake window whose announcements do not reach Home Assistant, try **Minimum retry interval** of 2 seconds and **Maximum retry delay** of 5 seconds on that device's entry. Both settings can go as low as 1 second if needed. Lower values send more connection attempts and can still miss a brief wake window. [Check natural wake behavior](troubleshooting.md#test-a-natural-wake).

Use **Configure** for sleep settings and **Reconfigure** for credentials, address, protocol and mapping. The same device ID and role keep the same companion unique ID. Reconfiguring a role's mapping creates fresh measurement availability only after the new mapping receives data.

## Diagnostics

On the device page, enable **Last local report**, **Last verified local contact**, **Connection state**, **Measurement timeout**, **Last verified address**, **Validated protocol**, **Failed attempts**, **Last communication error** or **Data stale** as needed. These diagnostic entities are disabled by default. Last report and last contact can differ. The [state machine](architecture/state-machine.md) describes the transition and expiration rules.

Use **Download diagnostics** from the companion entry to share a summary without the local key, device identifier, IP address or raw readings. [Debug logging and network checks](troubleshooting.md).
