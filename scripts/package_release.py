"""Validate the integration metadata and build a manual-install release ZIP."""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from awesomeversion import AwesomeVersion
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "tuya_local_extended"
PROJECT_URL = "https://github.com/maniaba/tuya-local-extended"
FILE_TYPES = frozenset({".py", ".json", ".yaml", ".yml", ".png", ".md", ".txt"})
SEMVER = re.compile(
    r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-(?:alpha|beta|rc)\.[1-9]\d*)?"
)


def validate_metadata(tag: str | None) -> str:
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = manifest["version"]
    if not SEMVER.fullmatch(version) or not AwesomeVersion(version).valid:
        raise ValueError(f"Invalid version for Home Assistant and HACS: {version}")
    if Version(version) != Version(pyproject["project"]["version"]):
        raise ValueError("Manifest and pyproject versions differ")
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"Release tag must be v{version}")
    if manifest["domain"] != COMPONENT.name or not manifest["config_flow"]:
        raise ValueError(
            "Manifest does not identify the integration and its configuration flow"
        )
    if list(manifest) != [
        "domain",
        "name",
        *sorted(set(manifest) - {"domain", "name"}),
    ]:
        raise ValueError("Sort manifest keys in hassfest order")
    if (
        hacs["name"] != manifest["name"]
        or not AwesomeVersion(hacs["homeassistant"]).valid
    ):
        raise ValueError("HACS name and minimum Home Assistant version must be correct")
    if (
        not manifest["documentation"].startswith(PROJECT_URL)
        or manifest["issue_tracker"] != f"{PROJECT_URL}/issues"
    ):
        raise ValueError(
            "Repository documentation and issue tracker URLs must match origin"
        )
    for name in (
        "__init__.py",
        "config_flow.py",
        "translations/en.json",
        "brand/icon.png",
        "LICENSE",
    ):
        if not (COMPONENT / name).is_file():
            raise ValueError(f"Missing required integration file: {name}")
    return version


def package(output_dir: Path, version: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"tuya-local-extended-{version}.zip"
    files = sorted(
        path
        for path in COMPONENT.rglob("*")
        if path.is_file()
        and (path.suffix in FILE_TYPES or path.name == "LICENSE")
        and not any(part.startswith(".") for part in path.relative_to(COMPONENT).parts)
    )
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as out:
        for path in files:
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(
                    f"Release cannot include a symlink: {path.relative_to(ROOT)}"
                )
            info = ZipInfo(path.relative_to(ROOT).as_posix())
            info.external_attr = 0o100644 << 16
            out.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    try:
        version = validate_metadata(args.tag)
        if args.output_dir is not None:
            print(package(args.output_dir, version))
        else:
            print(f"Manifest and HACS metadata validated for {version}")
    except (KeyError, OSError, ValueError) as err:
        parser.exit(1, f"Release validation failed: {err}\n")


if __name__ == "__main__":
    main()
