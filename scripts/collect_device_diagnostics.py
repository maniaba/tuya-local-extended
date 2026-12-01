"""Query a device once and summarize only verified local DPS."""

from __future__ import annotations

import argparse
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.tuya_local_extended.const import PROTOCOLS  # noqa: E402
from custom_components.tuya_local_extended.low_power.transport import probe  # noqa: E402
from custom_components.tuya_local_extended.models import Settings, ValidationError  # noqa: E402


def _printable_value(value: object, settings: Settings, show_values: bool) -> object:
    if not show_values or type(value) not in (int, float, bool, str):
        return type(value).__name__
    if isinstance(value, str) and any(
        secret in value
        for secret in (settings.local_key, settings.device_id, settings.host)
    ):
        return "[redacted]"
    return value


def main() -> int:
    """Read credentials interactively and print a sanitized one-shot result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", required=True, choices=PROTOCOLS)
    parser.add_argument(
        "--show-values",
        action="store_true",
        help="Include readings for private inspection.",
    )
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("An interactive terminal is required for entering credentials.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            host = input("Device IPv4 address or hostname: ").strip()
            device_id = input("Tuya device ID: ").strip()
            key = getpass("Tuya local key: ")
        settings = Settings.from_dict(
            {
                "device_id": device_id,
                "host": host,
                "local_key": key,
                "protocol": args.protocol,
                # The transport returns the source DPS independently of the mapping.
                "mappings": {"temperature": {"dp": 1}},
            }
        )
    except ValidationError as error:
        parser.error(str(error))
    except GetPassWarning:
        parser.error("The terminal cannot safely hide the local key.")
    result = probe(settings, settings.host)
    report = {
        "locally_verified": result.authenticated,
        "protocol": result.protocol,
        "error": result.error,
        "datapoints": {
            dp: _printable_value(value, settings, args.show_values)
            for dp, value in result.values.items()
            if type(dp) is str and dp.isascii() and dp.isdecimal() and len(dp) <= 3
        },
    }
    print(json.dumps(report, indent=2))
    return 0 if result.authenticated and result.values else 1


if __name__ == "__main__":
    raise SystemExit(main())
