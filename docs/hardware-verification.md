# Hardware verification for a battery Wi-Fi sensor

Track the sensor's model, product ID or a private product-ID reference, firmware version, Home Assistant version, extension release and test date before starting. Use only hardware and networks you administer. Keep the device ID, local key, exact network addresses and raw captures private.

## Identify the device and its local reports

1. Pair normally through the vendor app if required. Retrieve the device ID and local key securely from an existing configuration or vendor tooling. Re-pairing can change the key.
2. Identify its address in DHCP and assign a reservation. From the Home Assistant subnet, check that the reserved IP is reachable during a vendor-documented wake or a normal report. Use the [reachability procedure](troubleshooting.md).
3. Observe supported discovery ports, where applicable, and record only port, timing and whether an announcement matches your sensor. Run the companion's **Test local connection** during the wake window. Choose a known protocol when available or try individual supported versions with separate wake attempts. Keep other local controllers disconnected from this sensor while testing.
4. Identify the DPS roles by observing local data over a temperature or humidity change. When no known mapping is available, use the [sanitized probe utility](#sanitized-probe-utility) with the companion sensor entry disabled. Record sanitized DPS IDs, type and scale, and keep exact values private if they reveal ambient conditions. The candidate DPS 1 temperature, DPS 2 humidity and DPS 3 battery status are unconfirmed.
5. Register the confirmed mapping in the companion. Watch **Last local report** and the actual entity values. Check that initially unknown values become available only after a valid report.

## Test sleep, restart and internet isolation

| Scenario | Check and evidence |
|---|---|
| Baseline with internet | Produce a safe temperature or humidity change. Record the local report time and corresponding changed measurement. |
| Home Assistant without Tuya Cloud access | Keep the LAN path and confirm Home Assistant still receives a new measurement after a change. |
| Expected sleep | Let the sensor sleep. Check that the last values stay visible until their measurement deadlines and that their report times are retained. |
| Home Assistant restart while the sensor sleeps | Restore allowed cached values with their previous timestamps. Repeat after their deadlines and check that they remain unavailable. |
| Timeout without traffic | Wait past the configured maximum measurement age. Check that the mapped entities go unavailable even if the network is silent. Wake again and observe recovery on a genuine report. |
| Block the sensor's internet access | Keep Wi-Fi, local addressing and the Home Assistant TCP path available. Record how the device behaves on the first wake after the change. |
| Device restart with internet blocked | Restart the device as the vendor describes and wait for the next natural or supported manual wake. |
| Measurement change without internet | Produce a second changed measurement after blocking egress and after a sensor restart. Check that the companion shows a later local report timestamp and the new value. |
| Routed operation | Disable discovery in the extension, then verify a fresh report from the reserved address over the configured VLAN route. |

Record a scenario as **Passed**, **Failed**, or **Not run**, including the observed protocol, timing and error category. Mark the model **Hardware verified** only after a genuine local report. Mark it **Cloud-independent verified** after a later changed measurement reaches Home Assistant with the sensor's internet access blocked. Cache retention, a TCP port opening or a discovery hint alone cannot pass either test.

## Sanitized probe utility

Run `scripts/collect_device_diagnostics.py` from a development checkout with the project's dependencies installed. Enter credentials at its prompts, with the local key hidden. It reports the verification outcome and DPS IDs/types without reporting raw values by default. If needed, use `--show-values` from a private terminal and review the output before sharing. Stop the companion's communication for the sensor and wait for any active attempt to finish before running a separate probe.
