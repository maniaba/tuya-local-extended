# Custom read-only YAML profiles

Place a profile under `/config/tuya_local_extended/devices/`, one `.yaml` or `.yml` file per profile. Bundled examples are in the integration's own `devices/` directory. Choose the profile from the setup or reconfiguration form. The companion loads and checks these files through Home Assistant's executor. Profiles are local to the companion and use their own versioned schema.

```yaml
schema_version: 1
id: example_garden_sensor
name: Example garden sensor (confirm the DPS on hardware)
# Optional exact product IDs. Omit when unknown.
product_ids: [example_product]
mappings:
  temperature:
    dp: 12
    scale: 0.1
    unit: "°C"
  humidity:
    dp: 15
    scale: 0.1
  battery_status:
    dp: 19
    choices: ["low", "middle", "high"]
```

Supported roles are `temperature`, `humidity`, `battery` (percentage), `battery_status` (enum) and `low_battery` (boolean). Include at least one role. DPS IDs must be distinct integers from 1 to 255. Numeric scales are positive multipliers, with 1 as the default. Temperature accepts `°C` and `°F`. Battery labels must be distinct. Read-only profiles have no operation, write, transform expression, range remapping, entity service, composite datapoint or arbitrary code support.

The loader enforces schema version 1, bounded file size and count, and rejects aliases, duplicate YAML keys, duplicate profile IDs and symlink files. An invalid file is skipped with a reason in the profile chooser. A duplicate ID makes that ID unavailable in both directories. The profile is snapshotted into entry data upon confirmation, so a profile edit only takes effect after the user selects it again. A known different product ID filters out a profile. A profile may opt in to suggestions using `suggest_by_mapping: true`. It becomes a candidate when a verified response contains all of its mapped DPS with valid types and values. A candidate match requires user confirmation and can fit several related models.

Tuya Local uses its own shipped YAML schema and directory independently. An identical name or ID in Tuya Local does not affect companion resolution. Translate the known read-only measurements to the companion schema, respecting the upstream source and profile attribution if you reuse licensed material. Never infer a mapping from a label or enclosure alone. [Upstream profile loader analysis](research/upstream-analysis.md).
