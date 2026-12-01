# Troubleshooting Tuya Local Extended

## The sensor is on another VLAN

Use the sensor's reserved IPv4 address in the companion's connection settings. On Proxmox, check reachability from the network used by the Home Assistant VM or container. A successful test from the Proxmox host, a desktop or OPNsense itself may follow a different route or firewall policy. A hostname also works when the Home Assistant host can resolve it to the correct IPv4 address.

For the companion's local measurements, the required LAN flow is **Home Assistant IPv4 → sensor IPv4, TCP destination port 6668**, with stateful replies. In OPNsense, the relevant pass rule normally applies inbound on the interface where traffic from the Home Assistant network enters the firewall. Scope the source to the Home Assistant address and the destination to the sensor address or an alias containing only managed sensors. Confirm routing and the sensor's default gateway if replies disappear. WAN port forwarding, a broad allow rule, and inbound TCP connections to Home Assistant are unnecessary. [OPNsense rules and state tracking](https://docs.opnsense.org/manual/firewall.html), [routing](https://docs.opnsense.org/manual/routes.html), [DHCP reservations](https://docs.opnsense.org/manual/dhcp.html).

UDP discovery is optional. The companion can listen for limited IPv4 broadcasts on UDP 6666, 6667 and 7000 where available. Such broadcast announcements normally stay on their original VLAN. Running without them uses the bounded unicast retry timer. Cross-VLAN discovery is not required for initial registration or later TCP probes. Devices that only answer active discovery may provide no wake hints to the companion. [Discovery behavior and port references](research/sleep-support-analysis.md#tinytuya-and-wire-behavior).

## Test the wake window

1. Verify the latest DHCP lease or access point client record for the address. During setup, keep the **Test local connection** action ready.
2. Wake the sensor using its documented procedure or briefly remove and reinstall the battery if the device documentation permits it. Avoid holding the pairing button unless you intend to re-pair and obtain the new local key.
3. Run the GUI connection test shortly after wake. Its result distinguishes an empty response, a profile mismatch, key/protocol ambiguities and successful mapped measurements.
4. To test only TCP reachability, use a shell on the Home Assistant network path. Pause competing local clients first and use a single short probe during an observed wake window. Substitute your own sensor address for the documentation address below. `nc` options vary with the installed implementation.

   ```sh
   nc -vz -w 2 192.0.2.33 6668
   ```

5. A refused connection indicates that the endpoint or a firewall actively rejected the attempt at that instant. A timeout can indicate normal sleep, a missed wake window, or a dropped packet. An open TCP port confirms only reachability. Use a verified local DPS response to confirm usable communication. OPNsense's firewall log can confirm whether a packet for the specific IPv4 address and port was passed or blocked. [OPNsense firewall diagnostics](https://docs.opnsense.org/manual/diagnostics_firewall.html).

To observe wake announcements, filter metadata on your own sensor VLAN by the sensor's source address. Replace `eth0` and the example address with values for your own capture point. Use the packet summary and omit payload dumps and shared capture files.

```sh
tcpdump -ni eth0 -q 'udp and src host 192.0.2.33 and (dst port 6666 or dst port 6667 or dst port 7000)'
```

## Interpret local results

| Result | Check next |
| --- | --- |
| `waiting_for_first_report` | Confirm the address and selected protocol. Try during a wake window. An offline entry creates its entities, with readings unavailable until the first valid report. |
| `sleeping` | Compare **Last local report** with the measurement timeout. If the sensor reconnects and delivers fresh data during wake, the retained values are working as configured. |
| `stale` or only one measurement is unavailable | Check for new reports and inspect the mapping for that DP. A fresh temperature sample does not renew humidity. |
| Local authentication failure | Check the saved key from pairing or the trusted source that supplied it. Re-pairing can change it. |
| Incorrect protocol or ambiguous key/protocol | Check the documented or captured protocol and the key. The alpha offers 3.3, 3.4 and 3.5. A failed negotiation may be ambiguous when firmware closes the connection before returning a useful error. |
| Verified contact, no DPS | Verify that the model responds to a local status request during wake. A working session without measurement data leaves the last report timestamp unchanged. |
| Profile mismatch | Confirm the DP IDs, raw types and scales before changing the mapping. Check temperature and humidity separately. A partial response can verify some of a profile's fields on later probes. |
| Ownership repair | Disable and unload the matching Tuya Local entry before giving the companion ownership. To reverse the handoff, disable and unload the companion entry before enabling Tuya Local. |
| Upstream compatibility repair | Compare the installed release and TinyTuya pin with the [compatibility matrix](../compatibility.yaml). The repair stops companion setup while the independently installed Tuya Local entries remain in place. |

A DHCP change can be handled by an authenticated wake probe at a discovered address where broadcast is available. Across VLANs, use the entry's **Reconfigure** action to update the address and retain the same companion registry entities. When a device works only with internet egress, verify fresh measurements with egress enabled and disabled before classifying the firmware. Cached values alone leave that question open.

## Diagnostics and logs

From **Settings → Devices & services → Tuya Local Extended**, use the entry menu to download diagnostics. The report contains connection state, validated protocol, contact and measurement timestamps, retry count, configured sleep timeout and whether the passive listener is active. It omits the local key, device ID, addresses and raw DPS. Enable individual diagnostic entities on the device page when needed. Their default state is disabled.

Use **Enable debug logging** in the integration menu, reproduce the problem in one wake window, then disable debug logging. Record the time and timezone, Home Assistant and integration versions, whether the device had internet egress, and the sanitized diagnostic outcome. Enable debugging for the companion only. Other Tuya tools can log credentials or payloads in verbose mode. Before sharing output, review it for identifying information and omit local keys, real device IDs, private addresses and unsanitized captures.
