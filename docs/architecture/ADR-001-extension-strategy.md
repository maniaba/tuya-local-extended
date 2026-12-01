# ADR 001 · Standalone companion for sleeping Tuya Wi-Fi sensors

**Status:** Accepted for `0.1.0-alpha.1`.

## Context

Tuya Local Extended needs to register a sleeping sensor while it is offline, maintain the original measurement timestamps through expected sleep and Home Assistant restarts, and recover during a short LAN wake window. Users should be able to keep updating the original HACS integration and operate their standard Tuya devices through it. The architecture diagram supplied with the project has two HACS integration domains and a compatibility layer between them.

The stable Tuya Local `2026.11.2` release and the inspected `main` use commit `9f3493f0a76384c6d2b1297bab41ac5c8cb550b8`. Its setup rejects an offline device before forwarding any entity platforms. Its configuration flow also tests a temporary device before type selection. Its receive loop resets state under exhausted retries and on termination, and its availability contract can count some nonmeasurement responses as contact. The [source investigation](../research/upstream-analysis.md) records the exact functions and call sites.

## Considered approaches

### A. Supported runtime extension

Home Assistant has supported config-entry, entity and device APIs. Tuya Local's existing service handles IR remotes. The searched upstream hooks offer no supported third-party way to inject a device manager, bypass the initial refresh, or register a different availability policy. Its discovery scan sends results to its own discovery flow. Using Home Assistant APIs to implement a separate integration is feasible, while extending upstream device behavior through those APIs is unavailable. [Upstream services](https://github.com/make-all/tuya-local/blob/9f3493f0a76384c6d2b1297bab41ac5c8cb550b8/custom_components/tuya_local/services.py#L30-L41), [discovery scan](https://github.com/make-all/tuya-local/blob/9f3493f0a76384c6d2b1297bab41ac5c8cb550b8/custom_components/tuya_local/discovery.py#L182-L252).

### B. Version-specific runtime patching

Patching a live device's cache or availability could change the symptom after successful setup. It cannot make an unloaded or never-configured device available because upstream constructs and probes the device before forwarding any platforms. A complete approach would need to alter both setup and `create_test_device()`/profile selection, then alter polling, cache and availability, account for imported references, coordinate reloads, and restore behavior during unload. For instance, the integration module binds `setup_device` directly and the config flow separately binds `TuyaLocalDevice` directly. A manifest dependency does not guarantee an interception point before the other domain's entries initialize. A patch at that breadth would create a maintenance surface comparable to a fork and could affect usable devices during setup or reload. [Entry lifecycle](https://github.com/make-all/tuya-local/blob/9f3493f0a76384c6d2b1297bab41ac5c8cb550b8/custom_components/tuya_local/__init__.py#L1056-L1142), [flow testing](https://github.com/make-all/tuya-local/blob/9f3493f0a76384c6d2b1297bab41ac5c8cb550b8/custom_components/tuya_local/config_flow.py#L664-L729), [Home Assistant manifest semantics](https://contributors.home-assistant.io/core/integrations/manifest/#dependencies).

### C. Companion device engine

The companion owns only devices explicitly registered under `tuya_local_extended`. It controls the complete lifecycle of each registration, including offline creation, a bounded read-only TinyTuya status transaction, a timestamped cache, availability expiry, reload and unloading. A dedicated registry handles the subset of functionality appropriate for standalone read-only measurement profiles. An authenticated transport result can update eligible DPS. An unauthenticated UDP hint can schedule a probe, while the retry timer supports routed subnets and quiet devices. The [sleep support investigation](../research/sleep-support-analysis.md) details LAN behavior, the scope of LocalTuya's reference implementation and the encryption/version limits of the transport.

## Decision

Adopt approach C. The separate config entry installs and works without Tuya Local. Tuya Local remains independently installed and managed for its own devices. Both integrations require TinyTuya 1.21.2 for the validated coexistence target. The adapter reads Home Assistant's upstream manifest and the upstream config entry schema. It never imports runtime device, profile or entity objects, writes upstream files or config entries, or applies patches.

| Runtime surface | Contract used |
|---|---|
| Installed manifest | Home Assistant loader supplies the upstream version and requirements. The adapter checks the exact known version and TinyTuya pin. |
| Config-entry ownership | Home Assistant provides `async_entries`, `disabled_by`, `state`, and its config-entry change signal. The adapter checks the physical `device_id`, including IDs used by active upstream gateway children. |
| Optional import | A user first disables and unloads the upstream entry. The extension reads the verified connection fields of a standalone config entry, merging options over data as upstream does. The user then confirms the companion profile or manual mapping. |
| Local communication | TinyTuya is a runtime library dependency. The companion uses its pinned `Device` API with a scoped subclass that checks frame integrity and enforces socket deadlines. The subclass uses private TinyTuya socket, receive, codec and session-negotiation hooks. It is confined to companion instances. The companion runs the transaction via Home Assistant's executor and owns its sockets. |
| Discovery | Upstream exposes only scheduled private scanners. The extension uses its own optional passive hints and can operate from manually configured addresses. |

The existing device flow imports a disabled entry into a new owner. That owner has its own registry identifier and unique IDs. An imported device's previous entity IDs, registry configuration and automations require manual migration. To switch back cleanly, first disable the companion entry and let Home Assistant finish unloading it, then re-enable the upstream entry. No supported Home Assistant API makes independently initiated ownership changes atomic. If the upstream entry is re-enabled or added while a bounded companion executor job is already running, the companion stops scheduling and ignores its job result, but a brief overlap while the connection closes is possible. [Core disable API](https://github.com/home-assistant/core/blob/92da9f154079459b9e547126f9bd9fce726de16a/homeassistant/config_entries.py#L2696-L2731), [registry identity](https://github.com/home-assistant/core/blob/92da9f154079459b9e547126f9bd9fce726de16a/homeassistant/helpers/entity_registry.py#L1419-L1428).

## Validation and maintenance

[The coexistence test](../../tests/compatibility/test_upstream_coexistence.py) exercises a standard switch with an unmodified upstream checkout. [The lifecycle tests](../../tests/integration/test_lifecycle.py) use fake credentials and mocked local transport to verify offline setup, ownership handoff, per-DP freshness, reload and diagnostics, and that an incompatible upstream leaves upstream ownership untouched. [The transport tests](../../tests/unit/test_transport.py) cover the local response contract with the pinned library. The [compatibility matrix](../../compatibility.yaml) records precise tested release and source refs. Future upstream release checks should review manifest requirements, config-entry field names and gateway identity, discovery socket behavior, and any supported API for in-place extension. A TinyTuya upgrade also requires retesting framing, negotiation, socket closure and credential handling in the subclass.

The alpha covers a read-only Wi-Fi device with a usable local TCP wake window. Firmware requiring egress to report cannot be classified as cloud-independent without physical testing. Discovery packets and successful socket connections alone do not verify fresh measurements. The independently implemented engine contains no upstream or reference integration source.
