# Low-power device state and measurement freshness

The config flow can save a standalone sensor entry before its first successful local measurement. A verified setup query, when one is available, supplies the actual sample timestamp to the new entry. Otherwise the first measurement must arrive through the runtime manager. Every enabled entry has one scheduled probe and one independent availability timer. The two timers share the Home Assistant event loop.

| Current condition or event | Next state | Measurement behavior |
| --- | --- | --- |
| New enabled entry with no usable cache | `waiting_for_first_report` | Measurements start unavailable. |
| First probe begins | `connecting` | Measurements stay unavailable pending a valid result. |
| Local response supplies one or more valid mapped DPS | `awake` | Update verified local contact and each accepted DPS timestamp. Retain the original timestamps of omitted DPS. Clear the failure count and error. |
| Verified local contact supplies no usable measurement, including a rejected status request after session verification | `waiting_for_first_report`, `sleeping` or `stale` | Record local contact where the protocol permits verification. Record `no_dps` or `profile_mismatch`. Measurement timestamps stay as they were. |
| Timeout, refused or interrupted connection | `waiting_for_first_report`, `sleeping` or `stale` | With no measurement history, continue waiting. If at least one cached measurement is fresh, retain it when **Keep measurements during sleep** is enabled. If every cached measurement has expired, mark the measurements unavailable. |
| All previously visible DPS expire | `stale` | The independent timer publishes unavailability even when no network activity occurs. A single DP can become unavailable while another remains fresh. |
| Verified recovery with mapped DPS | `awake` | Only reported DPS become fresh. A dry or partial response lets other DPS age normally. |
| Authentication failure | `authentication_error` | Measurements become unavailable. Historical values keep their timestamps. Periodic retries use the configured maximum delay. |
| Protocol or ambiguous key/version rejection | `unsupported_protocol` | Keep fresh cached measurements until they expire when **Keep measurements during sleep** is enabled. The error category still distinguishes `protocol` and `key_or_protocol`. The preset protocol remains fixed while retrying. Later timeouts preserve this error until a verified local contact or reconfiguration. |
| Communication disabled in options | `disabled` | Measurements are unavailable and the manager starts no probes. |
| Tuya Local still owns this physical device ID | `ownership_conflict` | Probes pause, pending results are discarded and a repair issue identifies the handoff. A completed upstream unload releases the reservation and the manager resumes. |
| Restart or reload restores compatible samples | `sleeping` or `stale` | Reconstruct freshness from their original timestamps. With no valid cache, wait for the first report. |

`awake` records the last verified measurement event. The integration closes its TCP socket after each bounded probe, so the diagnostic state does not indicate an open socket. `sleeping` is an inference from a recent sample followed by a missed or empty probe. The same symptom can result from an address change or a network outage.

## Independent freshness by datapoint

When a measurement passes its configured type, scale and range checks, the cache updates that DP's raw value and report time. A mapped temperature and humidity last observed at different times have different deadlines. A partial or invalid report preserves unrelated readings and their deadlines. UDP announcements, DNS results, a TCP handshake and a verified Tuya session without usable DPS do not update measurement timestamps.

**Maximum measurement age** (`sleep_timeout`) applies from each DP's previous valid report. It defaults to 3,600 seconds. During one Home Assistant process, the age and scheduled deadline use monotonic time, so adjusting the wall clock does not extend a measurement's lifetime. When an entity's value and availability are unchanged, its manager notification does not write another entity state. A newly measured identical value still updates the cache timestamp and deadline.

**Keep measurements during sleep** controls visibility after a missed or empty probe. **Restore measurements after restart** controls storage and restoration. The Home Assistant store saves timezone-aware UTC times, the mapped raw values, mapping fingerprints and separately recorded contact metadata. On restart the original UTC sample age becomes a new monotonic deadline. Future-dated or invalid timestamps and incompatible mappings are skipped, and expired historical samples remain unavailable. A correct host clock matters when reconciling age between processes. The store contains no local key.

## Discovery, retry and unload

A matching announcement can replace a pending retry delay with a prompt connection attempt. If a probe is already running, the manager can queue the hint and act on it while the five-second wake window remains. It tries up to three probes in that window and stops once it accepts a mapped reading. Duplicate hints share the same window. A new hint can start another window after the larger of five seconds and the configured minimum retry interval. An announced address is a candidate until the selected local protocol verifies it.

If a verified connection receives a rejected status response, the probe can still process a separate authenticated report on the same socket within its existing timeout. The rejected response supplies no measurements. Without a wake hint, failed attempts back off with bounded jitter. One shared semaphore limits simultaneous executor jobs across devices. Each manager guards its own probe slot and waits for a bounded transaction to finish on unload.

The [lifecycle tests](../../tests/integration/test_lifecycle.py) exercise the scheduled deadline, partial recovery over unicast, wake hint coalescing, availability after restoration, offline migration, and ownership transitions through Home Assistant's real config-entry and entity APIs. See the [extension decision](ADR-001-extension-strategy.md) for owner handoff and the [protocol investigation](../research/sleep-support-analysis.md) for the verification differences between Tuya 3.3, 3.4 and 3.5.
