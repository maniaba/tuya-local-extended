"""Use Home Assistant's official custom-integrations test harness."""

import pytest


@pytest.fixture(autouse=True)
def _enable_custom_components(enable_custom_integrations):
    pass
