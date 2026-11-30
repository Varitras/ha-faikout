"""Shared test fixtures.

The pure tests (test_const, test_translations, test_log_hygiene and most of
test_supported_versions) need nothing but the import path. The Home
Assistant tests skip themselves without Home Assistant, so the pure suite
still runs standalone on a machine without it. With Home Assistant but no
test plugin they fail rather than skip (tests/ha_helpers.py): a lane that
lost its plugin must not pass. Each of them enables custom integrations in
its own module; this file must not import tests/ha_helpers.py, since a
nested pytest run loads it before the test plugin.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from .deprecations import REPORTS, assert_listening, import_every_module  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator


@pytest.fixture(autouse=True)
def no_deprecation_reported() -> Iterator[None]:
    """Fail a test during which Home Assistant reported the integration.

    Home Assistant raises on some deprecated calls but only logs the rest for a
    custom integration, and a logged one leaves the suite green. That is how
    `merge_connections` survived a release: the running system warned about it
    for months while every test passed.

    What arrived before the test fails it too: a deprecated constant reports
    while the tests are collected, and the first test of a run -- or of each
    xdist worker -- is where that can still fail something. Autouse here,
    above the test modules, so pytest sets it up before their fixtures and
    hass: it outlasts Home Assistant and also sees what it reports while
    stopping. Only while every other autouse fixture lives in the test
    modules; in the same file pytest orders autouse fixtures by name.
    """
    REPORTS.check("before this test, outside any test")
    yield
    REPORTS.check("during this test")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call() -> Generator[None, object, object]:
    """Fail a test that stopped the deprecation check hearing reports.

    Checked right after the test body, while its fixtures still hold:
    caplog puts the levels back at its own teardown.
    """
    result = yield
    assert_listening()
    return result


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Fail the run on what no test was there to see.

    Reports after the last test's own check, such as from a session
    fixture torn down with it, and deprecated constants in modules the
    selected tests never imported, or that do not import at all. A run that
    already failed is only told: its exit status says more about what went
    wrong, and nothing is imported over a collection error. Under xdist,
    only the controller's own imports count here.
    """
    would_pass = session.exitstatus in (
        pytest.ExitCode.OK,
        pytest.ExitCode.NO_TESTS_COLLECTED,
    )
    problems = []
    if would_pass:
        try:
            import_every_module()
        # Any import failure fails the run, whatever its type.
        except Exception as error:
            problems.append(f"importing the integration failed: {error!r}")
    problems += [record.getMessage() for record in REPORTS.take()]
    for problem in problems:
        sys.stderr.write(f"Home Assistant reported after the last test: {problem}\n")
    if problems and would_pass:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


# --- Fake transport ---------------------------------------------------------
# Stands in for HaMqttTransport/OwnMqttTransport so the whole integration can be
# set up without a broker. Tests push messages in with `feed()` and inspect the
# commands the integration published in `published`.
TEST_HOST = "testac"

# A realistic /status payload (protocol format) as sent by a live module.
STATUS_PAYLOAD = {
    "power": True,
    "mode": "H",
    "heat": True,
    "temp": 21.5,
    "home": 19.5,
    "outside": 4.0,
    "liquid": 38.0,
    "fan": "A",
    "swingv": False,
    "swingh": False,
    "powerful": False,
    "econo": False,
    "comp": 42,
    "fanrpm": 780,
    "demand": 100,
    "protocol": "S21",
}

# The bare state/<host> topic (word/app format) carries device + WiFi metadata.
META_PAYLOAD = {
    "app": "Faikin",
    "version": "v1.10",
    "build-suffix": "-S21",
    "id": "AABBCCDDEEFF",
    "rssi": -58,
    "uptime": 12345,
    "ipv4": "192.168.1.50",
}


class FakeMessage:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload


class FakeTransport:
    """Records subscriptions and publishes; lets tests inject messages."""

    def __init__(self, initial=None):
        self.subs = {}
        self.published = []
        self.connected = False
        self.stopped = False
        self.listener = None
        self.auth_failed_listener = None
        # Delivered as soon as the coordinator subscribes, so setup does not
        # sit in async_wait_first_data waiting for a device that isn't there.
        self._initial = initial or {}

    def set_connection_listener(self, listener):
        self.listener = listener

    def set_auth_failure_listener(self, listener):
        self.auth_failed_listener = listener

    async def async_connect(self):
        self.connected = True

    async def async_subscribe(self, topic, callback):
        self.subs[topic] = callback
        if topic in self._initial:
            callback(FakeMessage(topic, self._initial[topic]))

        def _unsub():
            self.subs.pop(topic, None)

        return _unsub

    async def async_publish(self, topic, payload):
        self.published.append((topic, json.loads(payload)))

    async def async_stop(self):
        self.stopped = True

    # -- test helpers --------------------------------------------------------
    def feed(self, topic, payload):
        """Deliver a message as the broker would."""
        callback = self.subs.get(topic)
        assert callback is not None, f"nothing subscribed to {topic}"
        callback(FakeMessage(topic, payload))

    @property
    def last_command(self):
        assert self.published, "no command was published"
        return self.published[-1][1]
