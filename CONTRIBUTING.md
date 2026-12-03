# Contributing

Use Python 3.14.2 or newer within the Python 3.14 series for the Home Assistant 2026.11 test environments. Install the development dependencies in a virtual environment.

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --group dev
ruff check .
ruff format --check .
mypy --explicit-package-bases custom_components/tuya_local_extended scripts
python scripts/package_release.py
pytest
```

To run with an unmodified Tuya Local checkout, clone it outside the integration tree and check out the exact commit in [the compatibility matrix](compatibility.yaml). Install the official test framework’s `infrared` extra because upstream imports Home Assistant’s infrared component. The checkout check writes the runtime requirements for that exact upstream revision.

```sh
python -m pip install 'pytest-homeassistant[infrared]==2026.11.3'
python scripts/check_upstream.py --checkout /tmp/tuya-local \
  --requirements-file /tmp/tuya-local-extended-requirements.txt
python -m pip install -r /tmp/tuya-local-extended-requirements.txt
TUYA_LOCAL_TEST_CHECKOUT=/tmp/tuya-local python -m pytest
```

Keep external source checkouts and real credentials out of tracked files. Use fake local keys and reserved example addresses in tests. A hardware report should include the firmware, configured protocol, raw DPS types and sanitized values, and when fresh measurements arrived with and without device internet access. See the linked hardware verification procedure in the [README](README.md).

The release workflow runs CI and the compatibility matrix before publishing a release from a version tag such as `v0.1.0-alpha.1`. Set the manifest and project versions, review [the changelog](CHANGELOG.md), and rerun the release checks before pushing a tag. Build the equivalent manual-install archive locally with `python scripts/package_release.py --tag v0.1.0-alpha.1 --output-dir dist`.

If the tag push does not start the Release workflow, run **Release** from `main` in GitHub Actions and enter the existing tag. CI, compatibility tests, the archive, and the release notes use the tagged checkout. The historical Gitleaks fingerprint exceptions identify two synthetic alpha fixture keys and one assertion of Tuya’s public Home Assistant application identifier.

HACS validation checks the public GitHub repository’s description, topics, and issue tracker. Set repository topics such as `home-assistant` and `hacs` before the first publication. [HACS publishing requirements](https://hacs.xyz/docs/publish/start/)
