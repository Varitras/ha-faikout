"""Helpers for the Home Assistant integration tests.

The test plugin's helpers come from here, from whichever plugin is
installed. pytest-homeassistant-custom-component ended with Home Assistant
2026.10; Home Assistant's own pytest-homeassistant follows it. While the
gating lanes still run on the old one, the look at newer releases
(.github/workflows/ha-next.yml) runs on the new one, and the two are never
installed together. Without either, importing this fails: a test guarded by
`pytest.importorskip` on the old plugin would be skipped under the new one,
and the run green without saying anything. Drop the old one once hacs.json
reaches 2026.11.
"""
import json
from datetime import timedelta
from unittest.mock import patch

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_fire_mqtt_message,  # noqa: F401 - for test_ha_mqtt.py
        async_fire_time_changed,
    )
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_mqtt_message,  # noqa: F401 - for test_ha_mqtt.py
        async_fire_time_changed,
    )

from homeassistant.util import dt as dt_util

from custom_components.faikout.const import (
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_MAC,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
    device_id_for,
    state_topic,
    status_topic,
)
from custom_components.faikout.coordinator import OFFLINE_GRACE

from .conftest import META_PAYLOAD, STATUS_PAYLOAD, TEST_HOST, FakeTransport


def make_transport(status=None, meta=None):
    """A FakeTransport that answers the initial subscriptions like a live module."""
    return FakeTransport(
        {
            status_topic(TEST_HOST): json.dumps(
                STATUS_PAYLOAD if status is None else status
            ),
            state_topic(TEST_HOST): json.dumps(
                META_PAYLOAD if meta is None else meta
            ),
        }
    )


async def outlast_grace(hass):
    """Let a loss last longer than the grace that bridges short dropouts."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OFFLINE_GRACE + 1))
    await hass.async_block_till_done()


async def setup_integration(hass, transport, options=None, mac=None, host=TEST_HOST):
    """Set up the integration with a fake transport; return the config entry."""
    device_id = device_id_for(mac, host)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: host, CONF_MAC: mac, CONF_DEVICE_ID: device_id},
        # Real-time unless a test is specifically about the throttle. The
        # shipped default coalesces, which would otherwise silently swallow the
        # per-message assertions these tests are making.
        options=options if options is not None else {CONF_UPDATE_INTERVAL: 0},
        unique_id=device_id,
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.faikout.create_transport", return_value=transport
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry
