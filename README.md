# Faikout — Home Assistant Integration

Home Assistant integration for Daikin air conditioners fitted with a
[Faikin/Faikout](https://codeberg.org/RevK/ESP32-Faikout) module (RevK firmware), over MQTT.

The module publishes its state and accepts commands on MQTT. This integration subscribes to those topics
and exposes the unit as a proper climate device, with the sensors and toggles the firmware reports.

```
Faikin/Faikout module  ──MQTT──>  broker  ──>  Home Assistant  ──>  this integration
```

## First: you may not need this at all

The firmware has **built-in Home Assistant support** and for most setups that is the better choice —
nothing to install, and it is maintained alongside the firmware itself. Try that first.

### The built-in route

1. In the module's web interface, enable its Home Assistant / MQTT auto-discovery setting, and point the
   module at your broker.
2. In Home Assistant, have the **MQTT integration** configured against that same broker, with discovery
   enabled (it is on by default).
3. The unit appears by itself under *Settings → Devices & Services → MQTT*.

The module then publishes retained discovery configs under the `homeassistant/` topic prefix. To check
whether it is actually doing so:

```bash
mosquitto_sub -h your-broker -t 'homeassistant/#' -v
```

If entries scroll past, discovery is working and you are done — you do not need this integration.

### What each route gives you

Measured against a Faikin S21 unit; your model may report fewer fields.

| | Built-in discovery | This integration |
|---|---|---|
| Climate entity | yes | yes |
| Temperatures | outside, coil, plus the AC's own values | + inlet |
| Energy | 3 counters | 3 counters, converted to kWh |
| Switches | 9 | 9 |
| Faikout-Auto toggle | **yes** | no |
| Restart button | **yes** | no |
| Diagnostics (uptime, memory, WiFi, IP, build, …) | no | **14 entities** |
| Broker separate from Home Assistant's | no | **yes** |
| Update-rate throttle | no | **yes** |

So the built-in route is *not* a subset — it exposes a Faikout-Auto switch and a restart button that this
integration does not have. Pick whichever matches what you need.

### Reasons to use this integration instead

- **A separate broker.** Home Assistant's MQTT integration connects to exactly one broker. If your Faikout
  publishes to a different one, discovery cannot reach it; this integration can open its own connection.
- **Diagnostics** as typed entities with proper device classes and units.
- **Control over the update rate**, which matters if the recorder database is growing faster than you like.

> **Do not run both.** Two sets of entities for one unit, with two entity IDs for every value, is a mess to
> undo later. Turn the firmware's discovery off before adding this integration — and if you already had it
> on, delete the MQTT device afterwards, since retained discovery configs otherwise bring it back.

## Requirements

- Home Assistant **2026.10** or newer. The configuration dialogs are built with probatio, which
  replaced voluptuous in Home Assistant; 2026.10 is the first release whose flow API is declared for
  it. A CI job pinned to exactly that version keeps the claim honest.
- Either Home Assistant's **MQTT integration** pointed at the broker your Faikout publishes to, **or** the
  broker's connection details so this integration can connect on its own.

## Installation

### HACS
1. HACS → ⋮ → *Custom repositories* → add this repository as an **Integration**.
2. Install **Faikout** and restart Home Assistant.
3. *Settings → Devices & Services → Add Integration →* **Faikout**.

### Manual
Copy `custom_components/faikout` into your Home Assistant `config/custom_components/` directory and
restart.

## Setup

The config flow first asks **how** Home Assistant should reach the module:

| Choice | Use when |
|---|---|
| **Home Assistant's MQTT integration** | your Faikout publishes to the broker HA is already connected to |
| **Your own MQTT broker** | the Faikout lives on a different broker than HA's MQTT client |

Either way the integration then listens briefly on `state/+` and offers the modules it found. You can also
type the hostname by hand — it is the middle part of the topics, the `GuestAC` in `state/GuestAC`.

#### TLS

With your own MQTT broker, the connection can be encrypted. Two switches, because they are not the same decision:

- **Use TLS** — encrypts the connection. The port moves to 8883 unless you set a different one. The one
  exception is 8883's counterpart: a deliberately entered `1883` cannot be told apart from the untouched
  default, so TLS on port 1883 specifically is not configurable.
- **Do not verify the certificate** — accepts any certificate the broker presents.

Brokers commonly ship with a self-signed demo certificate (EMQX's, for instance, is issued to
`CN=localhost` by an untrusted root) which no client will accept on its own. The second switch exists for
that case, but be clear about what it costs: the traffic is still encrypted, yet an attacker on your
network who impersonates the broker cannot be detected — and they would receive your credentials. It
protects against someone passively listening, not against someone actively interfering.

For a connection you can actually trust, replace the broker's certificate with one from your own CA (or a
publicly trusted one if the broker has a DNS name), issued to the name you connect to, and leave
verification on.

> **Without TLS this mode is LAN only.** Plain MQTT sends the broker credentials and all control traffic
> in the clear. Never use it across the internet unencrypted.

### Options

Reachable later via *Configure* on the integration entry:

- **Update interval** — how often incoming changes are pushed to the entities. Defaults to 10 seconds.
  The module reports on every change, which for a running unit is more often than most people need and
  writes a recorder row each time. The newest value is never lost, only delayed to the end of the window.
  Set `0` to pass every message straight through. Availability changes always bypass this; a loss
  still waits out the one-minute grace described under [Entities](#entities).
- **Use a separate MQTT client** — switch an existing entry between the two transports, with the broker details and
  the TLS switches described above. The form never shows the stored password: leave the field blank to
  keep it, type a new one to replace it, or tick **Remove the stored password** to drop it while keeping
  the username. Clearing the username removes both.

## Entities

| Platform | What |
|---|---|
| **Climate** | power, mode (heat/cool/heat_cool/dry/fan only), target temperature, fan speed, swing |
| **Number** | demand — the output limit in percent, 30 to 100 in steps of 5 |
| **Sensors** | room / outside / inlet / coil temperature, humidity, power, energy (total, heating, cooling), compressor frequency, fan speed |
| **Diagnostics** | uptime, MQTT uptime, free memory, free SPI RAM, flash size, WiFi SSID/BSSID/channel/signal, IP address, reset reason, firmware build, protocol, last report |
| **Switches** | powerful, economy, streamer, quiet (outdoor), comfort, sensor mode, LED, vertical/horizontal swing |

The climate controls follow the unit rather than one hardware variant. Fan steps and the setpoint
resolution come from the protocol it reports — S21 has five steps and 0.5 °C, CN_WIRED three steps and
1 °C, X50A and Altherma_S 0.1 °C. Vertical and horizontal swing are separate controls, each offered
only when the unit actually reports that axis.

The current activity (heating, cooling, idle) is derived, since no Faikin protocol reports it directly.
Only S21 sends a compressor frequency, which is what tells idle apart from working; on CN_WIRED and
X50A the activity follows the selected mode, so a unit resting at its setpoint still reads as heating
or cooling. In `heat_cool` the direction cannot be determined at all and the activity stays unknown.

Entities are only created for the fields your module actually reports, and appear automatically when a
field turns up for the first time. Some diagnostics are disabled by default — enable them in the entity
settings if you want them.

When the module goes away or the broker connection drops, the entities turn *Unavailable* once that
has lasted a minute; shorter dropouts are bridged and the last values stay. Coming back shows at once.
Switching the unit off at the breaker therefore takes up to about two minutes to show: the broker
notices the module is gone within 45 seconds (one and a half times its 30-second keepalive). A lost
link between the module and the indoor unit is handled the same way when the module reports it, but
the firmware hardly ever does: S21, X50A and Altherma_S never signal it, and CN_WIRED only in rare
cases. If only the indoor unit loses power, the last values usually stay.

## What ends up in the log

Home Assistant logs are the usual attachment to a bug report, so this integration keeps the names that
identify your installation out of everything it writes: module host names, the broker address and the
MQTT topics carrying them appear as a short stable digest (`state/#3204c9cb/status`), rejected values
are described by field and type rather than reproduced, and a module going away (for longer than the
minute above) or coming back is one line each way at info level.

What is outside its control is naming. The config entry, the device and every entity id are derived
from the module host you chose, and Home Assistant uses those names in its own messages - setup and
retry lines name the entry, and warnings about a slow or misbehaving entity name the entity id. Rename
the entry and the device if the host should not appear there either.

## Known limitations

- **The LED switch is disabled by default.** On S21 units a LED-only command does not trigger a frame to
  the indoor unit, so the new value only takes effect alongside the next real change. That makes it
  unreliable as a standalone switch.
- **TLS has no way to pin a specific certificate.** It either verifies against the usual trust stores or
  not at all; there is no field for a custom CA file.
- **A wrong hostname is not rejected.** The hostname is only checked for characters that would break an
  MQTT topic, not against the broker — a module that is merely switched off at the time would otherwise be
  impossible to add. So a typo produces a device that stays *Unavailable* forever, with only a warning in
  the log. If a freshly added device never becomes available, check the hostname first: it is the middle
  part of the topics, and `mosquitto_sub -h your-broker -t 'state/+' -v` shows the ones that exist.
- **The device's auto mode is `heat_cool`, not `auto`.** Home Assistant reserves `auto` for a schedule
  or learned behaviour that also takes the temperature control away from the user, which is not what
  this mode does. The firmware's own discovery publishes `heat_cool` as well.
- **Some limits cannot be read from the device.** The temperature range and whether the device's own
  auto mode exists are firmware settings (`t.min`, `t.max`, `no.auto`), but the module does not publish
  them over MQTT, so the integration offers 16–32 °C and `heat_cool` regardless. The same applies to the fan step count,
  which the `fantype` setting can change independently of the protocol; the level the unit currently
  reports is always selectable even when it falls outside the protocol's usual set.
- **Faikout-Auto is not exposed** (target range, external reference, schedules). Use the module's own web
  interface for that.
- Two modules with the same hostname on different brokers are told apart by their MAC address, which is
  read during discovery. A hostname typed by hand has no MAC to read, so in that case the hostname alone
  identifies the device.

## Development

The device↔Home Assistant logic lives in `const.py` and imports no Home Assistant code, so it is unit
tested standalone. On top of that, the config flow, coordinator and entities are tested against a real
Home Assistant core with a fake MQTT transport, and the default transport through Home Assistant's own
MQTT integration — no broker required.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-test.txt
# for the full suite, on Home Assistant 2026.10:
pip install pytest-homeassistant-custom-component "habluetooth<10"
pytest -q
```

`check.sh` runs everything a change has to pass — ruff, mypy, the tests with a coverage floor and
vulture — and needs those tools in the same environment:

```bash
pip install -r requirements-ci.txt
PYTHON=.venv/bin/python ./check.sh
```

For Home Assistant 2026.11 and newer, install Home Assistant's own test plugin instead, with the
version of the Home Assistant it should test (`pip install "pytest-homeassistant[bluetooth]==<version>"`),
and the packages Home Assistant's MQTT integration needs; `.github/workflows/ha-next.yml` shows how to
find them. Never install both plugins in one environment.

The Home Assistant tests are Linux/macOS only — HA's test machinery imports `fcntl`; use WSL2 on
Windows. Without Home Assistant installed they skip themselves, so the pure suite still runs anywhere.
With Home Assistant but without a working test plugin they fail rather than skip.

CI runs `check.sh` against the current and the minimum supported Home Assistant, plus `hassfest` and
the HACS validation. A separate weekly run tests the newest Home Assistant release, betas included;
it warns about upcoming breakage but never blocks a change.

## Credits

The [ESP32-Faikout](https://codeberg.org/RevK/ESP32-Faikout) firmware and hardware are by RevK. This
integration is an independent Home Assistant client for it and is not affiliated with that project or
with Daikin.

## License

MIT — see [LICENSE](LICENSE).
