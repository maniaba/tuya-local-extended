"""Load explicitly selected, versioned profiles from two fixed directories."""

from collections.abc import Hashable
from dataclasses import dataclass
from itertools import islice
import os
from pathlib import Path
import re
import stat
from typing import Any

import yaml
from yaml.events import AliasEvent
from yaml.nodes import MappingNode, Node

from ..models import Mapping, ValidationError, parse_mappings

_PROFILE_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_PRODUCT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_BYTES = 64 * 1024
MAX_FILES = 128
BUNDLED = Path(__file__).resolve().parent.parent / "devices"


class _ProfileLoader(yaml.SafeLoader):
    def compose_node(self, parent: Node | None, index: int) -> Node | None:
        if self.check_event(AliasEvent):
            raise ValidationError("aliases_not_supported")
        return super().compose_node(parent, index)

    def construct_mapping(
        self, node: MappingNode, deep: bool = False
    ) -> dict[Hashable, Any]:
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ValidationError("duplicate_yaml_key")
        return mapping


@dataclass(frozen=True, slots=True)
class Profile:
    """A version 1 companion profile."""

    id: str
    name: str
    products: tuple[str, ...]
    mappings: tuple[Mapping, ...]
    suggest_by_mapping: bool = False

    def matches(self, product_id: str | None, values: dict[str, object]) -> bool:
        """Check the exact product ID and the mapped datapoint values."""
        return bool(product_id and product_id in self.products) and self._values_match(
            values
        )

    def suggests(self, product_id: str | None, values: dict[str, object]) -> bool:
        """Check whether to offer this mapping for explicit confirmation."""
        if self.suggest_by_mapping and (not product_id or not self.products):
            return self._values_match(values)
        return self.matches(product_id, values)

    def _values_match(self, values: dict[str, object]) -> bool:
        return all(
            mapping.decode(values.get(mapping.dp)) is not None
            for mapping in self.mappings
        )


def _read(path: Path) -> Profile:
    if path.is_symlink() or not path.is_file():
        raise ValidationError("profile_not_regular_file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValidationError("profile_not_regular_file")
        contents = handle.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES:
        raise ValidationError("profile_too_large")
    data = yaml.load(contents, Loader=_ProfileLoader)
    if not isinstance(data, dict) or set(data) - {
        "schema_version",
        "id",
        "name",
        "product_ids",
        "suggest_by_mapping",
        "mappings",
    }:
        raise ValidationError("invalid_profile_schema")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValidationError("unsupported_profile_version")
    profile_id = data.get("id")
    name = data.get("name")
    products = data.get("product_ids", [])
    suggest_by_mapping = data.get("suggest_by_mapping", False)
    if (
        not isinstance(profile_id, str)
        or not _PROFILE_ID.fullmatch(profile_id)
        or profile_id in ("manual", "keep")
        or not isinstance(name, str)
        or not 1 <= len(name) <= 120
        or type(suggest_by_mapping) is not bool
        or not isinstance(products, list)
        or len(products) > 64
        or any(
            not isinstance(product, str) or not _PRODUCT_ID.fullmatch(product)
            for product in products
        )
        or len(set(products)) != len(products)
    ):
        raise ValidationError("invalid_profile_schema")
    return Profile(
        profile_id,
        name,
        tuple(products),
        parse_mappings(data.get("mappings")),
        suggest_by_mapping,
    )


def load_profiles(external: Path) -> tuple[dict[str, Profile], tuple[str, ...]]:
    """Return accepted profiles and bounded validation issues for both folders."""
    profiles: dict[str, Profile] = {}
    errors: list[str] = []
    duplicates: set[str] = set()
    for directory in (BUNDLED, external):
        try:
            if directory.is_symlink() or (
                directory == external and directory.parent.is_symlink()
            ):
                errors.append("profile_directory_symlink")
                continue
            paths = sorted(
                islice(
                    (
                        path
                        for path in directory.iterdir()
                        if path.suffix in (".yaml", ".yml")
                    ),
                    MAX_FILES + 1,
                )
            )
        except FileNotFoundError:
            continue
        except OSError:
            errors.append("profile_directory_unreadable")
            continue
        if len(paths) > MAX_FILES:
            errors.append("too_many_profiles")
        for path in paths[:MAX_FILES]:
            try:
                profile = _read(path)
            except ValidationError as error:
                errors.append(f"{path.name} ({error})")
                continue
            except OSError, ValueError, yaml.YAMLError, RecursionError:
                errors.append(f"{path.name} (invalid_yaml)")
                continue
            if profile.id in profiles or profile.id in duplicates:
                profiles.pop(profile.id, None)
                duplicates.add(profile.id)
                errors.append(f"{profile.id} (duplicate_profile_id)")
                continue
            profiles[profile.id] = profile
    return profiles, tuple(errors)
