"""Resolve CI targets and validate an exact Tuya Local checkout."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import yaml
from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "custom_components" / "tuya_local_extended" / "manifest.json"
UPSTREAM_REPOSITORY = "make-all/tuya-local"
COMMIT_RE = re.compile(r"[a-f0-9]{40}")
TAG_RE = re.compile(r"[vV]?\d+\.\d+\.\d+(?:-rel)?")


def read_matrix() -> dict[str, Any]:
    data = yaml.safe_load((ROOT / "compatibility.yaml").read_text(encoding="utf-8"))
    if (
        data["schema_version"] != 1
        or data["upstream"]["repository"] != UPSTREAM_REPOSITORY
    ):
        raise ValueError("Invalid compatibility matrix schema or upstream repository")
    return data


def matrix_targets() -> list[dict[str, str | bool]]:
    matrix = read_matrix()
    targets = [
        {
            "ref": f"refs/tags/{row['tag']}",
            "commit": row["commit"],
            "ha": version,
            "experimental": False,
        }
        for row in matrix["supported_versions"]
        for version in row["home_assistant"]
    ]
    return targets + [
        {
            "ref": row["ref"],
            "commit": row["observed_commit"]
            if row["ref"].startswith("refs/tags/")
            else "",
            "ha": version,
            "experimental": True,
        }
        for row in matrix["experimental_versions"]
        for version in row["home_assistant"]
    ]


def latest_release() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "tuya-local-extended-ci",
    }
    if token := os.getenv("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{UPSTREAM_REPOSITORY}/releases/latest"
    with urlopen(Request(url, headers=headers), timeout=15) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not TAG_RE.fullmatch(tag):
        raise ValueError("Unexpected upstream stable release metadata")

    ref = f"refs/tags/{tag}"
    remote = f"https://github.com/{UPSTREAM_REPOSITORY}.git"
    result = subprocess.check_output(
        ["git", "ls-remote", remote, ref, f"{ref}^{{}}"], text=True, timeout=30
    )
    refs = dict(line.split("\t")[::-1] for line in result.splitlines())
    commit = refs.get(f"{ref}^{{}}") or refs.get(ref)
    if commit is None or not COMMIT_RE.fullmatch(commit):
        raise ValueError(f"Could not resolve {ref} to an exact commit")

    matrix = read_matrix()
    known = any(
        row["tag"] == tag and row["commit"] == commit
        for row in matrix["supported_versions"]
    )
    latest_ha = max(matrix["home_assistant_targets"], key=Version)
    return {
        "tag": tag,
        "ref": ref,
        "commit": commit,
        "ha": latest_ha,
        "known": str(known).lower(),
    }


def check_checkout(
    path: Path, expected_commit: str, requirements_file: Path | None
) -> None:
    actual_commit = subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", "HEAD"], text=True, timeout=15
    ).strip()
    print(f"Upstream commit: {actual_commit}")
    if expected_commit and actual_commit != expected_commit:
        raise ValueError(f"Expected {expected_commit}, got {actual_commit}")

    upstream = path / "custom_components" / "tuya_local"
    manifest = json.loads((upstream / "manifest.json").read_text(encoding="utf-8"))
    extension = json.loads(EXTENSION.read_text(encoding="utf-8"))
    print(f"Tuya Local version: {manifest['version']}")
    if manifest.get("domain") != "tuya_local" or not manifest.get("config_flow"):
        raise ValueError("Tuya Local manifest identity or config-flow contract changed")
    requirements = [Requirement(line) for line in manifest["requirements"]]
    if any(req.url or req.marker for req in requirements):
        raise ValueError(
            "Review new URL or conditional upstream dependencies before testing"
        )
    allowed = {"tinytuya", "tuya-device-sharing-sdk"}
    if {req.name for req in requirements} != allowed:
        raise ValueError("Tuya Local introduced different runtime dependencies")
    upstream_tinytuya = next(req for req in requirements if req.name == "tinytuya")
    companion_tinytuya = Requirement(extension["requirements"][0])
    if upstream_tinytuya != companion_tinytuya:
        raise ValueError(
            f"Shared TinyTuya constraint differs: {upstream_tinytuya} versus {companion_tinytuya}"
        )
    if requirements_file is not None:
        requirements_file.write_text(
            "\n".join(map(str, requirements)) + "\n", encoding="utf-8"
        )


def write_outputs(values: dict[str, str], output: Path | None) -> None:
    if output is None:
        print(json.dumps(values, indent=2))
    else:
        with output.open("a", encoding="utf-8") as file:
            for key, value in values.items():
                file.write(f"{key}={value}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--latest", action="store_true")
    action.add_argument("--matrix", action="store_true")
    action.add_argument("--checkout", type=Path)
    parser.add_argument("--expected-commit", default="")
    parser.add_argument("--requirements-file", type=Path)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()

    try:
        if args.matrix:
            matrix = json.dumps({"include": matrix_targets()})
            write_outputs({"matrix": matrix}, args.github_output)
        elif args.latest:
            write_outputs(latest_release(), args.github_output)
        else:
            check_checkout(args.checkout, args.expected_commit, args.requirements_file)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as err:
        parser.exit(1, f"Tuya Local compatibility check failed: {err}\n")


if __name__ == "__main__":
    main()
