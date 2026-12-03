"""Build a shareable sample and prompt from local Tuya datapoints."""

import json
import re

from .const import PROTOCOLS
from .models import is_finite_number

DpsValue = bool | float | int | str

_DP_ID = re.compile(r"[1-9][0-9]{0,2}")
_MAX_SHAREABLE_NUMBER = 10**12
_REDACTED = "[redacted]"
_SAFE_ENUMS = frozenset(
    {
        "alarm",
        "cancel",
        "charging",
        "critical",
        "empty",
        "full",
        "high",
        "low",
        "loweralarm",
        "medium",
        "middle",
        "none",
        "normal",
        "ok",
        "upperalarm",
    }
)


def sanitize_datapoints(
    values: dict[str, object], *, secrets: tuple[str, ...]
) -> dict[str, DpsValue]:
    """Retain scalar observations while omitting identifiers and arbitrary text."""
    blocked = tuple(secret.casefold() for secret in secrets if secret)
    sanitized: dict[str, DpsValue] = {}
    for dp, value in values.items():
        if type(dp) is not str or not _DP_ID.fullmatch(dp) or int(dp) > 255:
            continue
        if type(value) is str:
            folded = value.casefold()
            sanitized[dp] = (
                value
                if value.isascii()
                and folded in _SAFE_ENUMS
                and not any(secret in folded for secret in blocked)
                else _REDACTED
            )
        elif type(value) is bool:
            sanitized[dp] = value
        elif (
            is_finite_number(value)
            and abs(value) <= _MAX_SHAREABLE_NUMBER
            and not any(secret in str(value).casefold() for secret in blocked)
        ):
            sanitized[dp] = value
    return sanitized


def mapping_prompt(
    protocol: str,
    datapoints: dict[str, DpsValue],
    *,
    product_id: str | None = None,
) -> str:
    """Format an offline analysis prompt without echoing an unverified product ID."""
    verified_protocol = protocol if protocol in PROTOCOLS else "[unknown]"
    # A supplied product ID can look exactly like a local key or a device ID.
    # Only the user can confirm its provenance before sharing it.
    private_values = (product_id,) if product_id else ()
    sanitized = sanitize_datapoints(dict(datapoints), secrets=private_values)
    sample = json.dumps(
        {dp: sanitized[dp] for dp in sorted(sanitized, key=int)}, indent=2
    )
    return f"""Help me identify a read-only sensor mapping for Tuya Local Extended in Home Assistant.

- Sensor manufacturer and model: [fill in if known]
- Tuya product ID from product documentation: [optional, fill in only if verified]
- Local protocol: {verified_protocol}
- Display or app temperature at capture time and its unit: [fill in]
- Display or app humidity at capture time: [fill in]
- Display or app battery percentage or status, if shown: [fill in]
- If available, a second sanitized snapshot after changing only temperature or humidity: [paste here with its corresponding display readings]

Sanitized DPS from one local capture:

```json
{sample}
```

Identify only the roles and scales supported by these observations. Datapoint numbers, a single snapshot, and familiar enum words may be ambiguous. A redacted string carries no evidence about its value. For each field, cite the observation that confirms it or leave it blank and explain what additional observation would disambiguate it. Never guess a datapoint or scale.

Use these exact fields from **Manual DPS mapping**:

- Temperature DPS, Temperature scale, Temperature unit (°C or °F)
- Humidity DPS, Humidity scale (% after scaling)
- Battery percentage DPS, Battery percentage scale (0–100 after scaling)
- Battery status DPS, Battery states (comma separate)
- Low battery boolean DPS

A numeric measurement equals the raw value multiplied by its scale. Keep a reported battery enum as an enum. Use a low-battery mapping only for a real boolean datapoint. Omit any role whose data type or meaning is unconfirmed.

Work from the provided observations only. Do not make outbound requests, run device commands, change settings, or transmit this sample. Do not request device IDs, local keys, network addresses, or raw captures."""
