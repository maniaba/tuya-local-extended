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
        """
schema_version: 1
id: invalid_toggle
name: Invalid suggestion toggle
suggest_by_mapping: 1
mappings: {humidity: {dp: 2}}
""",
    ],
)
def test_invalid_profile_is_reported_and_skipped(tmp_path, contents):
    (tmp_path / "invalid.yaml").write_text(contents)
    profiles, errors = load_profiles(tmp_path)
    assert set(profiles) == {"example_thermometer", "th05_wifi"}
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
    assert profile.suggests("test_product", {"1": -21, "3": 50})
    assert not profile.suggests(None, {"1": -21, "3": 50})
    assert not profile.suggests("other", {"1": -21, "3": 50})


def test_opted_in_profile_with_product_ids_suggests_only_if_compatible(tmp_path):
    (tmp_path / "profile.yaml").write_text("""
schema_version: 1
id: example_opt_in
name: Example device with suggestions
product_ids: [test_product]
suggest_by_mapping: true
mappings:
  temperature: {dp: 1, scale: 0.1}
  humidity: {dp: 3}
""")
    profiles, errors = load_profiles(tmp_path)
    assert not errors
    profile = profiles["example_opt_in"]
    sample = {"1": -21, "3": 50}
    assert profile.suggests("test_product", sample)
    assert profile.suggests(None, sample)
    assert not profile.suggests("other", sample)


def test_bundled_th05_offers_a_read_only_mapping_from_all_three_dps(tmp_path):
    profiles, errors = load_profiles(tmp_path)
    assert not errors
    profile = profiles["th05_wifi"]
    sample = {"1": 268, "2": 20, "3": "middle", "10": 400, "15": "loweralarm"}

    assert profile.suggests(None, sample)
    assert profile.suggests("unknown_product", sample)
    assert not profile.matches("unknown_product", sample)
    assert not profiles["example_thermometer"].suggests(None, sample)
    assert {
        mapping.kind: mapping.decode(sample[mapping.dp]) for mapping in profile.mappings
    } == {
        "temperature": 26.8,
        "humidity": 20,
        "battery_status": "middle",
    }


@pytest.mark.parametrize(
    "sample",
    [
        {"1": 268, "2": 20},
        {"1": 268, "2": 20, "3": 50},
        {"1": 268, "2": 20, "3": "loweralarm"},
        {"1": 268, "2": 200, "3": "middle"},
        {"1": True, "2": 20, "3": "middle"},
    ],
)
def test_bundled_th05_does_not_suggest_incomplete_or_invalid_samples(tmp_path, sample):
    profiles, errors = load_profiles(tmp_path)
    assert not errors
    assert not profiles["th05_wifi"].suggests(None, sample)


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
    assert set(profiles) == {"th05_wifi"}
    assert errors == (
        "example_thermometer (duplicate_profile_id)",
        "link.yaml (profile_not_regular_file)",
    )
