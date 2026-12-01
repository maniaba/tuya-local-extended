"""Profile parsing and explicit resolution."""

import pytest

from custom_components.tuya_local_extended.profiles.loader import load_profiles


@pytest.mark.parametrize(
    "contents",
    [
        "a: !!python/object/apply:builtins.print [test]",
        "schema_version: 2\nmappings: {}",
        "name: a\nname: b",
        "loop: &loop [*loop]",
        "schema_version: true",
        "schema_version: 1\nid: keep\nname: reserved\nmappings: {humidity: {dp: 2}}",
    ],
)
def test_invalid_profile_is_reported_and_skipped(tmp_path, contents):
    (tmp_path / "invalid.yaml").write_text(contents)
    profiles, errors = load_profiles(tmp_path)
    assert list(profiles) == ["example_thermometer"]
    assert "invalid.yaml" in errors[0]


def test_product_and_values_must_both_match(tmp_path):
    (tmp_path / "profile.yaml").write_text("""
schema_version: 1
id: example_product
name: Example device
product_ids: [test_product]
mappings:
  temperature: {dp: 1, scale: 0.1}
  humidity: {dp: 3}
""")
    profiles, errors = load_profiles(tmp_path)
    assert not errors
    profile = profiles["example_product"]
    assert profile.matches("test_product", {"1": -21, "3": 50})
    assert not profile.matches("test_product", {"1": -21, "3": 150})
    assert not profile.matches("other", {"1": -21, "3": 50})


def test_duplicate_bundled_id_and_symlink_are_rejected(tmp_path):
    path = tmp_path / "duplicate.yaml"
    path.write_text("""
schema_version: 1
id: example_thermometer
name: Invalid duplicate
mappings: {temperature: {dp: 1}}
""")
    (tmp_path / "link.yaml").symlink_to(path)
    profiles, errors = load_profiles(tmp_path)
    assert not profiles
    assert errors == (
        "example_thermometer (duplicate_profile_id)",
        "link.yaml (profile_not_regular_file)",
    )
