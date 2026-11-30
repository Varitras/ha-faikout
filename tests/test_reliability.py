"""Failure paths: refused connections, failed publishes, dropped broker link.

These cover the cases where the integration used to report success while
nothing had actually happened.
"""
import json
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")

paho = pytest.importorskip("paho.mqtt.client")

from homeassistant.const import STATE_UNAVAILABLE  # noqa: E402
from homeassistant.exceptions import (  # noqa: E402
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)

from custom_components.faikout.const import status_topic  # noqa: E402
from custom_components.faikout.transport import (  # noqa: E402
    CONNECT_TIMEOUT,
    MqttConnectionRefused,
    OwnMqttTransport,
    _is_failure,
)

from .conftest import STATUS_PAYLOAD, TEST_HOST  # noqa: E402
from .ha_helpers import (  # noqa: E402
    MockConfigEntry,
    async_fire_time_changed,
    make_transport,
    outlast_grace,
    setup_integration,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load `custom_components/faikout` in these tests."""


CLIMATE = f"climate.{TEST_HOST}"


class FakeReasonCode:
    """Stand-in for paho's ReasonCode."""

    def __init__(self, value, failure=True):
        self.value = value
        self.is_failure = failure

    def __str__(self):
        return f"reason {self.value}"


def _transport(hass):
    with patch("paho.mqtt.client.Client"):
        return OwnMqttTransport(hass, "broker.invalid", 1883, "u", "p")


# --- reason code handling ----------------------------------------------------
@pytest.mark.parametrize(
    ("code", "expected"),
    [(FakeReasonCode(0, False), False), (FakeReasonCode(5), True), (0, False), (5, True)],
)
def test_is_failure_handles_reason_code_and_plain_int(code, expected):
    assert _is_failure(code) is expected


# --- connect -----------------------------------------------------------------
def _answer_connack(transport, reason_code):
    """Make the mocked client deliver a CONNACK, like a real broker would."""

    def _connect(host, port, keepalive):
        transport.hass.loop.call_soon_threadsafe(
            transport._handle_connect, reason_code
        )

    transport._client.connect.side_effect = _connect


async def test_connect_succeeds_on_accepting_broker(hass):
    transport = _transport(hass)
    _answer_connack(transport, FakeReasonCode(0, failure=False))

    await transport.async_connect()

    assert transport._connected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (4, ConfigEntryAuthFailed),
        (5, ConfigEntryAuthFailed),
        (134, ConfigEntryAuthFailed),
        (3, ConfigEntryNotReady),
    ],
)
async def test_refused_connection_raises(hass, code, expected):
    """A rejected CONNACK must fail setup, not look like success."""
    transport = _transport(hass)
    _answer_connack(transport, FakeReasonCode(code))

    with pytest.raises(expected):
        await transport.async_connect()

    assert not transport._connected


@pytest.mark.parametrize("code", [3, 5])
async def test_refusal_message_names_the_port_but_not_the_broker(hass, code):
    """Home Assistant writes this exception's text to its log on every retry
    and on reauth, so the broker address must already be masked in it. The
    port and the reason stay: they are what a user needs to fix it."""
    transport = _transport(hass)
    _answer_connack(transport, FakeReasonCode(code))

    with pytest.raises((ConfigEntryNotReady, ConfigEntryAuthFailed)) as raised:
        await transport.async_connect()

    message = str(raised.value)
    assert "broker.invalid" not in message
    assert ":1883" in message


async def test_connect_waits_for_connack(hass):
    """A silent broker must time out, not count as connected."""
    transport = _transport(hass)  # no CONNACK is ever delivered

    with (
        patch("custom_components.faikout.transport.CONNECT_TIMEOUT", 0.05),
        pytest.raises(ConfigEntryNotReady, match="CONNACK"),
    ):
        await transport.async_connect()

    assert not transport._connected
    assert CONNECT_TIMEOUT >= 1  # the shipped default is not a test value


# --- publish -----------------------------------------------------------------
async def test_failed_publish_raises(hass):
    """A publish that paho could not queue must surface to the caller."""
    transport = _transport(hass)
    transport._client.publish.return_value = type(
        "Info", (), {"rc": paho.MQTT_ERR_NO_CONN}
    )()

    with pytest.raises(HomeAssistantError, match="Could not publish"):
        await transport.async_publish("command/x/control", "{}")


async def test_successful_publish_is_silent(hass):
    transport = _transport(hass)
    transport._client.publish.return_value = type(
        "Info", (), {"rc": paho.MQTT_ERR_SUCCESS}
    )()
    await transport.async_publish("command/x/control", "{}")
    # Exactly topic and payload: paho's defaults are QoS 0 and not retained.
    transport._client.publish.assert_called_once_with("command/x/control", "{}")


async def test_service_call_reports_publish_failure(hass):
    """The whole way through: a dead link makes the service call fail."""
    transport = make_transport()

    async def _boom(topic, payload):
        raise HomeAssistantError("no connection")

    await setup_integration(hass, transport)
    transport.async_publish = _boom

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": CLIMATE, "temperature": 22},
            blocking=True,
        )


# --- broker link loss --------------------------------------------------------
async def test_entities_go_unavailable_when_broker_link_drops(hass):
    """Losing the broker must not leave stale values looking live."""
    transport = make_transport()
    entry = await setup_integration(hass, transport)
    coordinator = entry.runtime_data
    assert hass.states.get(CLIMATE).state != STATE_UNAVAILABLE

    # Go through the listener the transport was handed, not the coordinator's
    # own method: that wiring is the part that would silently break.
    assert transport.listener is not None, "coordinator never registered a listener"
    del coordinator

    transport.listener(False)
    await hass.async_block_till_done()
    await outlast_grace(hass)
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE

    transport.listener(True)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state != STATE_UNAVAILABLE


async def test_setup_releases_transport_when_subscribing_fails(hass):
    """A failure part way through async_start() must not leak the connection."""
    transport = make_transport()
    calls = {"n": 0}
    real_subscribe = transport.async_subscribe

    async def _fail_on_second(topic, callback):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("subscribe failed")
        return await real_subscribe(topic, callback)

    transport.async_subscribe = _fail_on_second

    from homeassistant.config_entries import ConfigEntryState

    from custom_components.faikout.const import CONF_DEVICE_ID, CONF_HOST, DOMAIN

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: TEST_HOST, CONF_DEVICE_ID: TEST_HOST},
        unique_id=TEST_HOST,
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.faikout.create_transport", return_value=transport
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is not ConfigEntryState.LOADED
    assert transport.connected, "precondition: the connection was established"
    assert transport.stopped, "the established connection was left open"


# --- late device metadata ----------------------------------------------------
async def test_late_metadata_updates_device_entry(hass):
    """Model/firmware arriving after entity creation must reach the registry."""
    from homeassistant.helpers import device_registry as dr

    transport = make_transport(meta={})
    entry = await setup_integration(hass, transport)

    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        ("faikout", TEST_HOST), entry.entry_id
    )
    assert device.model in (None, "Faikout")

    transport.feed(
        f"state/{TEST_HOST}",
        json.dumps(
            {"app": "Faikin", "version": "v2.0", "build-suffix": "-S21", "id": "001122334455"}
        ),
    )
    await hass.async_block_till_done()

    device = registry.async_get_device_by_identifier(
        ("faikout", TEST_HOST), entry.entry_id
    )
    assert device.model == "Faikin S21"
    assert device.sw_version == "v2.0"
    assert (dr.CONNECTION_NETWORK_MAC, "00:11:22:33:44:55") in device.connections


async def test_late_metadata_without_a_mac_updates_device_entry(hass):
    """A module that names no MAC still gets its model and firmware recorded."""
    from homeassistant.helpers import device_registry as dr

    transport = make_transport(meta={})
    entry = await setup_integration(hass, transport)
    registry = dr.async_get(hass)
    before = registry.async_get_device_by_identifier(("faikout", TEST_HOST), entry.entry_id)

    transport.feed(
        f"state/{TEST_HOST}",
        json.dumps({"app": "Faikin", "version": "v2.0", "build-suffix": "-S21"}),
    )
    await hass.async_block_till_done()

    device = registry.async_get_device_by_identifier(("faikout", TEST_HOST), entry.entry_id)
    assert device.model == "Faikin S21"
    assert device.sw_version == "v2.0"
    assert device.connections == before.connections


# --- discovery ---------------------------------------------------------------
async def test_discovery_refusal_maps_to_invalid_auth(hass):
    """Wrong credentials must say so instead of "no devices found"."""
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.faikout.const import DOMAIN

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "own_mqtt"}
    )

    with patch(
        "custom_components.faikout.config_flow.async_discover_on_broker",
        side_effect=MqttConnectionRefused(FakeReasonCode(5)),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"mqtt_host": "10.0.0.5", "mqtt_port": 1883,
             "mqtt_username": "u", "mqtt_password": "bad"},
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_subscribe_failure_asks_home_assistant_to_retry(hass):
    """HA only retries on ConfigEntryNotReady; anything else is a hard failure."""
    from homeassistant.exceptions import ConfigEntryNotReady as _NotReady

    from custom_components.faikout.coordinator import FaikoutCoordinator

    transport = make_transport()

    async def _plain_error(topic, callback):
        raise HomeAssistantError("MQTT is not enabled")

    transport.async_subscribe = _plain_error

    from custom_components.faikout.const import CONF_DEVICE_ID, CONF_HOST, DOMAIN

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: TEST_HOST, CONF_DEVICE_ID: TEST_HOST},
        unique_id=TEST_HOST,
    )
    entry.add_to_hass(hass)
    coordinator = FaikoutCoordinator(hass, entry, transport)

    with pytest.raises(_NotReady):
        await coordinator.async_start()


async def test_stop_does_not_block_the_event_loop(hass):
    """loop_stop() joins paho's thread, so it must run in an executor."""
    transport = _transport(hass)
    threads = []

    def _record():
        import threading

        threads.append(threading.current_thread().name)

    transport._client.loop_stop.side_effect = _record

    await transport.async_stop()

    assert threads, "loop_stop was never called"
    assert threads[0] != "MainThread", f"loop_stop ran on {threads[0]}"


async def test_failed_reconnect_reports_disconnected(hass):
    """A refused reconnect must report the link as down on its own."""
    transport = _transport(hass)
    seen = []
    transport.set_connection_listener(seen.append)

    transport._handle_connect(FakeReasonCode(5))

    assert seen == [False]


# --- gaps the test-quality audit found --------------------------------------
async def test_reconnect_resubscribes(hass):
    """paho drops subscriptions on reconnect; they must be restored."""
    transport = _transport(hass)
    _answer_connack(transport, FakeReasonCode(0, failure=False))
    await transport.async_connect()
    await transport.async_subscribe("state/x/status", lambda msg: None)
    transport._client.subscribe.reset_mock()

    transport._handle_connect(FakeReasonCode(0, failure=False))

    subscribed = [c.args[0] for c in transport._client.subscribe.call_args_list]
    assert "state/x/status" in subscribed


async def test_paho_message_reaches_the_callback_on_the_event_loop(hass):
    """The whole marshalling path: paho thread -> loop -> coordinator."""
    transport = _transport(hass)
    seen = []
    await transport.async_subscribe("state/x/status", seen.append)

    msg = type("M", (), {"topic": "state/x/status", "payload": b'{"temp": 21}'})()
    transport._on_message(None, None, msg)
    await hass.async_block_till_done()

    assert len(seen) == 1
    assert seen[0].topic == "state/x/status"
    assert seen[0].payload == b'{"temp": 21}'


async def test_options_change_reloads_the_entry(hass):
    """Changing the update interval must actually take effect."""
    from custom_components.faikout.const import CONF_UPDATE_INTERVAL, CONF_USE_OWN_MQTT

    first = make_transport()
    entry = await setup_integration(hass, first)
    second = make_transport()

    with patch(
        "custom_components.faikout.create_transport", return_value=second
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_UPDATE_INTERVAL: 30, CONF_USE_OWN_MQTT: False}
        )
        await hass.async_block_till_done()

    assert first.stopped, "the old transport was never torn down"
    assert entry.runtime_data._min_interval == 30


async def test_sensor_appears_when_field_shows_up_later(hass):
    """Same dynamic-add contract as switches, which was only tested there."""
    status = {k: v for k, v in STATUS_PAYLOAD.items() if k != "hum"}
    transport = make_transport(status=status)
    await setup_integration(hass, transport)

    entity_id = f"sensor.{TEST_HOST}_humidity"
    assert hass.states.get(entity_id) is None

    transport.feed(status_topic(TEST_HOST), json.dumps({"hum": 55}))
    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "55"


async def test_throttle_keeps_only_the_latest_of_several_updates(hass):
    """Two messages inside one window must not schedule two flushes."""
    import datetime

    from homeassistant.util import dt as dt_util

    from custom_components.faikout.const import CONF_UPDATE_INTERVAL

    transport = make_transport()
    entry = await setup_integration(hass, transport, options={CONF_UPDATE_INTERVAL: 60})
    # The end state alone cannot tell one flush from two: count them.
    pushes = []
    entry.runtime_data.async_add_listener(lambda: pushes.append(None))

    transport.feed(status_topic(TEST_HOST), json.dumps({"temp": 24}))
    transport.feed(status_topic(TEST_HOST), json.dumps({"temp": 25}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 21.5
    assert not pushes

    async_fire_time_changed(hass, dt_util.utcnow() + datetime.timedelta(seconds=61))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 25
    assert len(pushes) == 1


async def test_discover_on_broker_collects_macs_and_cleans_up(hass):
    """The threaded discovery itself, which the flow tests always mock away."""
    from custom_components.faikout import transport as transport_module

    created = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            created["client"] = self
            self.stopped = False
            self.disconnected = False

        def username_pw_set(self, *args):
            pass

        def connect(self, host, port, keepalive):
            self.on_connect(self, None, None, FakeReasonCode(0, failure=False))
            self.on_message(
                self,
                None,
                type("M", (), {"topic": "state/GuestAC", "payload": '{"id": "AABBCCDDEEFF"}'})(),
            )

        def subscribe(self, *args):
            pass

        def loop_start(self):
            pass

        def loop_stop(self):
            self.stopped = True

        def disconnect(self):
            self.disconnected = True

    with patch.object(paho, "Client", FakeClient):
        hosts = await transport_module.async_discover_on_broker(
            hass, "broker.invalid", 1883, None, None, 0
        )

    assert hosts == {"GuestAC": "AABBCCDDEEFF"}
    assert created["client"].stopped, "network thread left running"
    assert created["client"].disconnected, "connection left open"


async def test_discover_on_broker_refusal_is_reported(hass):
    """A refused CONNACK must not look like 'connected, nothing found'."""
    from custom_components.faikout import transport as transport_module

    class RefusingClient:
        def __init__(self, *args, **kwargs):
            pass

        def username_pw_set(self, *args):
            pass

        def connect(self, host, port, keepalive):
            self.on_connect(self, None, None, FakeReasonCode(5))

        def subscribe(self, *args):
            pass

        def loop_start(self):
            pass

        def loop_stop(self):
            pass

        def disconnect(self):
            pass

    with patch.object(paho, "Client", RefusingClient), pytest.raises(MqttConnectionRefused):
        await transport_module.async_discover_on_broker(
            hass, "broker.invalid", 1883, "u", "bad", 0
        )


async def test_discovery_timeout_does_not_name_the_broker(hass):
    """The message travels with the exception to whatever logs it later; a
    silent broker must not put its address into it."""
    from custom_components.faikout import transport as transport_module

    class SilentClient:
        def __init__(self, *args, **kwargs):
            pass

        def username_pw_set(self, *args):
            pass

        def connect(self, host, port, keepalive):
            pass  # never answers

        def subscribe(self, *args):
            pass

        def loop_start(self):
            pass

        def loop_stop(self):
            pass

        def disconnect(self):
            pass

    with (
        patch.object(paho, "Client", SilentClient),
        patch("custom_components.faikout.transport.CONNECT_TIMEOUT", 0.05),
        pytest.raises(OSError) as raised,
    ):
        await transport_module.async_discover_on_broker(
            hass, "broker.invalid", 1883, "u", "p", 0
        )

    assert "broker.invalid" not in str(raised.value)
    assert ":1883" in str(raised.value)


async def test_tls_failure_message_does_not_repeat_the_library_text(hass):
    """A certificate check spells out the hostname it rejected. Home Assistant
    logs this exception's text on every retry, so only the kind of failure may
    travel, never what the library said."""
    import ssl

    transport = _tls_transport(hass)
    transport._client.tls_set.side_effect = ssl.SSLCertVerificationError(
        "hostname 'broker.invalid' doesn't match 'localhost'"
    )

    with pytest.raises(ConfigEntryNotReady) as raised:
        await transport.async_connect()

    message = str(raised.value)
    assert "broker.invalid" not in message
    assert "SSLCertVerificationError" in message


async def test_first_state_is_not_delayed_by_the_throttle(hass):
    """The throttle must not hold back the very first value after a restart."""
    from custom_components.faikout.const import CONF_UPDATE_INTERVAL

    transport = make_transport()
    await setup_integration(hass, transport, options={CONF_UPDATE_INTERVAL: 3600})

    assert hass.states.get(CLIMATE).attributes["temperature"] == 21.5


async def test_going_offline_is_not_delayed_by_the_throttle(hass):
    """Past the grace, availability must not wait for the interval as well."""
    from homeassistant.const import STATE_UNAVAILABLE as _UNAVAILABLE

    from custom_components.faikout.const import CONF_UPDATE_INTERVAL, state_topic

    transport = make_transport()
    await setup_integration(hass, transport, options={CONF_UPDATE_INTERVAL: 3600})
    assert hass.states.get(CLIMATE).state != _UNAVAILABLE

    transport.feed(state_topic(TEST_HOST), "false")
    await hass.async_block_till_done()
    await outlast_grace(hass)

    assert hass.states.get(CLIMATE).state == _UNAVAILABLE


# --- TLS ---------------------------------------------------------------------
def _tls_transport(hass, tls=True, insecure=False):
    with patch("paho.mqtt.client.Client"):
        return OwnMqttTransport(
            hass, "broker.invalid", 8883, "u", "p", tls, insecure
        )


async def test_tls_is_armed_before_connecting(hass):
    transport = _tls_transport(hass)
    _answer_connack(transport, FakeReasonCode(0, failure=False))

    await transport.async_connect()

    assert transport._client.tls_set.called
    # Verification stays on unless explicitly disabled.
    assert not transport._client.tls_insecure_set.called
    assert transport._client.tls_set.call_args.kwargs == {}


async def test_insecure_turns_off_both_checks(hass):
    """Chain and hostname both have to go, or a self-signed cert still fails."""
    import ssl

    transport = _tls_transport(hass, insecure=True)
    _answer_connack(transport, FakeReasonCode(0, failure=False))

    await transport.async_connect()

    assert transport._client.tls_set.call_args.kwargs["cert_reqs"] == ssl.CERT_NONE
    transport._client.tls_insecure_set.assert_called_once_with(True)


async def test_no_tls_leaves_the_client_untouched(hass):
    transport = _tls_transport(hass, tls=False)
    _answer_connack(transport, FakeReasonCode(0, failure=False))

    await transport.async_connect()

    assert not transport._client.tls_set.called


async def test_tls_setup_runs_off_the_event_loop(hass):
    """tls_set() reads the CA bundle from disk."""
    import threading

    transport = _tls_transport(hass)
    _answer_connack(transport, FakeReasonCode(0, failure=False))
    threads = []
    transport._client.tls_set.side_effect = lambda *a, **k: threads.append(
        threading.current_thread().name
    )

    await transport.async_connect()

    assert threads and threads[0] != "MainThread", f"tls_set ran on {threads}"


async def test_transport_selection_passes_tls_options(hass):
    """The stored options must actually reach the client."""
    from custom_components.faikout.const import (
        CONF_MQTT_HOST,
        CONF_MQTT_PORT,
        CONF_MQTT_TLS,
        CONF_MQTT_TLS_INSECURE,
        CONF_USE_OWN_MQTT,
    )
    from custom_components.faikout.transport import create_transport

    entry = MockConfigEntry(
        domain="faikout",
        data={"host": TEST_HOST},
        options={
            CONF_USE_OWN_MQTT: True,
            CONF_MQTT_HOST: "10.0.0.5",
            CONF_MQTT_PORT: 1883,
            CONF_MQTT_TLS: True,
            CONF_MQTT_TLS_INSECURE: True,
        },
    )
    with patch("paho.mqtt.client.Client"):
        transport = create_transport(hass, entry)

    assert transport._tls is True
    assert transport._tls_insecure is True
    assert transport._port == 8883, "the plaintext default was not moved to TLS"


async def test_tls_setup_failure_stays_retryable(hass):
    """A missing CA bundle must not drop the entry into SETUP_ERROR."""
    transport = _tls_transport(hass)
    transport._client.tls_set.side_effect = OSError("no CA bundle")

    with pytest.raises(ConfigEntryNotReady, match="TLS"):
        await transport.async_connect()


async def test_credentials_revoked_while_running_asks_for_reauth(hass):
    """paho reconnects on its own, so nothing else would notice."""
    transport = _transport(hass)
    _answer_connack(transport, FakeReasonCode(0, failure=False))
    await transport.async_connect()

    asked = []
    transport.set_auth_failure_listener(lambda: asked.append(True))

    # paho's own reconnect gets rejected with "not authorised"
    transport._handle_connect(FakeReasonCode(5))

    assert asked == [True]


async def test_initial_auth_failure_does_not_ask_for_reauth_twice(hass):
    """Setup already raises ConfigEntryAuthFailed; HA starts reauth from that."""
    transport = _transport(hass)
    asked = []
    transport.set_auth_failure_listener(lambda: asked.append(True))
    _answer_connack(transport, FakeReasonCode(5))

    with pytest.raises(ConfigEntryAuthFailed):
        await transport.async_connect()

    assert asked == []


async def test_out_of_band_flush_cancels_a_pending_timer(hass):
    """An availability flush makes an armed throttle timer redundant."""
    import datetime

    from homeassistant.util import dt as dt_util

    from custom_components.faikout.const import CONF_UPDATE_INTERVAL, state_topic

    transport = make_transport()
    entry = await setup_integration(hass, transport, options={CONF_UPDATE_INTERVAL: 3600})
    coordinator = entry.runtime_data
    pushes = []
    coordinator.async_add_listener(lambda: pushes.append(None))

    transport.feed(status_topic(TEST_HOST), json.dumps({"temp": 26}))
    await hass.async_block_till_done()
    assert coordinator._flush_unsub is not None, "precondition: a timer is armed"

    transport.feed(state_topic(TEST_HOST), "false")
    await hass.async_block_till_done()
    await outlast_grace(hass)
    assert coordinator._flush_unsub is None, "the stale timer was left armed"
    assert len(pushes) == 1, "the availability change was not pushed when the grace ran out"

    # And it really does not fire later.
    async_fire_time_changed(hass, dt_util.utcnow() + datetime.timedelta(seconds=3601))
    await hass.async_block_till_done()
    assert len(pushes) == 1, "the cancelled timer still pushed"


async def test_a_failed_publish_through_home_assistant_does_not_name_the_host(hass):
    """Home Assistant's own publish error quotes the topic, hostname included.

    Passed on as it was, a script engine logged it at ERROR with the host in
    clear text.
    """
    from custom_components.faikout.transport import HaMqttTransport

    async def _refuse(hass, topic, payload):
        raise HomeAssistantError(f'Cannot publish to topic "{topic}"')

    transport = HaMqttTransport(hass)
    with (
        patch("custom_components.faikout.transport.mqtt.async_publish", _refuse),
        pytest.raises(HomeAssistantError) as raised,
    ):
        await transport.async_publish("command/SecretHostXYZ/control", "{}")

    assert "SecretHostXYZ" not in str(raised.value)
    assert raised.value.translation_key == "publish_failed"


async def test_a_failed_command_tells_the_ui_what_happened(hass):
    """The UI translates by key; without one it can only show the English text."""
    transport = make_transport()

    async def _boom(topic, payload):
        raise RuntimeError("socket gone")

    await setup_integration(hass, transport)
    transport.async_publish = _boom

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            "climate", "turn_off", {"entity_id": CLIMATE}, blocking=True
        )

    assert raised.value.translation_key == "send_failed"
    assert TEST_HOST not in str(raised.value)


@pytest.mark.parametrize("step", ["tls", "connect"])
async def test_a_setup_failure_does_not_carry_the_broker_in_its_cause(hass, step):
    """Home Assistant logs a failed setup's traceback at debug level.

    The message was masked, but the chained cause was the library's own text:
    a certificate issued for another name spells out the broker it rejected.
    """
    import traceback

    leak = OSError("certificate is not valid for 'secret-broker.lan'")
    transport = _tls_transport(hass)
    if step == "tls":
        transport._client.tls_set.side_effect = leak
    else:
        transport._client.connect.side_effect = leak

    with pytest.raises(ConfigEntryNotReady) as raised:
        await transport.async_connect()

    logged = "".join(traceback.format_exception(raised.value))
    assert "secret-broker" not in logged

