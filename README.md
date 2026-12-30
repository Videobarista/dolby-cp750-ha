# Dolby CP750 for Home Assistant

⭐ **Using or liking this integration? Give it a star on [GitHub](https://github.com/Videobarista/dolby-cp750-ha)**, it helps others find it.

[![Release](https://img.shields.io/github/v/release/Videobarista/dolby-cp750-ha?display_name=tag)](https://github.com/Videobarista/dolby-cp750-ha/releases)
[![Ruff](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/ruff.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/ruff.yml)
[![Hassfest](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/hassfest.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/hassfest.yml)
[![Marketplace validation](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/hacs.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/hacs.yml)
[![CodeQL](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/codeql.yml)
[![Tests](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/tests.yml)
[![Local only](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/local-only.yml/badge.svg?branch=main)](https://github.com/Videobarista/dolby-cp750-ha/actions/workflows/local-only.yml)
[![IoT class](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FVideobarista%2Fdolby-cp750-ha%2Fmain%2Fcustom_components%2Fdolby_cp750%2Fmanifest.json&query=%24.iot_class&label=IoT%20class&color=41BDF5)](#local-only)
[![Quality scale: Gold (aligned)](https://img.shields.io/badge/quality%20scale-gold%20(aligned)-ffd700.svg)](#quality-scale)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

<!-- ha-marketplace:exclude-start -->
[![Open in the Home Assistant Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Videobarista&repository=dolby-cp750-ha&category=integration)
<!-- ha-marketplace:exclude-end -->

> **Note:** this is version 1.4.1, built from the Dolby documentation; it still has to be tested on a real CP750 (waiting for unit).

Control a **Dolby CP750** digital cinema processor from Home Assistant: fader, mute,
input selection, decode modes and fader presets over the CP750's ASCII control
protocol, plus signal status, bitstream format, output relays and meters over SNMP.
Everything stays on your own network: no cloud, no vendor software in between.

> This is an independent community project. It is **not affiliated with, endorsed by,
> sponsored by or supported by** Dolby Laboratories. See [Disclaimer](#disclaimer).

## Supported devices

- **Dolby CP750** digital cinema processor, with any firmware that has the ASCII control
  protocol on TCP port 61408 and the `DOLBY-CP750-MIB` SNMP agent. The integration was built
  from the manual and the release notes of firmware 1.2.8.3.
- Other Dolby cinema processors are not supported.
- One entry controls one CP750. Add an entry per auditorium.

## Entities

| Entity | Type | Description |
| --- | --- | --- |
| *(device name)* | Media player | Fader as volume, mute, input as source. Shows **off** while the unit does not answer. Volume, mute and source controls are only offered while the unit reports their value. |
| Fader | Number | 0.0 to 10.0 in steps of 0.1, the scale of the front panel (7.0 is reference level), up to the maximum set in the options |
| Fader level | Sensor | The fader as output level in dB: 7.0 is 0 dB, 4.0 is −10 dB, 10.0 is +10 dB |
| Mute | Switch | |
| Input | Select | Digital 1–4, Analog, Non-sync, Microphone |
| Previous input | Button | Switches back to the input that was active before (`input_mode last`) |
| Power-on input | Select (config) | Input after power-up, or last used |
| PCM decode mode Digital 1 | Select (config) | Auto, Discrete (5.1), Dolby Surround 7.1, Pro Logic, Pro Logic II, Surround EX |
| Connection | Binary sensor (diagnostic) | On while the unit answers on its control port |

Disabled by default (enable them under the device when you need them):

| Entity | Type | Description |
| --- | --- | --- |
| PCM decode mode Digital 2–4, Analog | Select (config) | As above, for the other inputs |
| Dolby Digital decode mode Digital 1–4 | Select (config) | Two-channel decode mode for Dolby Digital bitstreams |
| Non-sync format | Select (config) | 60 Nonsync, 61, 70 Mono CS, 71 Mono C, 73 Pro Logic LCR, 74 Pro Logic without subwoofer, 75 Pro Logic with subwoofer |
| Processing mode Digital 1–4, PCM processing mode | Select (config) | Minimum latency, mute or silent switch |
| Dialnorm Digital 1–4 | Switch (config) | Dolby Digital dialogue normalization per input; unavailable without a Dolby Digital signal |
| Surround boost, Surround boost Analog | Switch (config) | |
| Subwoofer filter | Number (config) | 50–100 Hz |
| Fader preset *input* | Number (config) | Fader level an input starts at, per input |
| Fader preset *input* enabled | Switch (config) | Whether that preset is used |
| Delay *input* | Number (config) | Global delay per input, 0–170 ms |
| Surround delay | Number (config) | 0–150 ms |

With SNMP enabled (the default):

| Entity | Type | Description |
| --- | --- | --- |
| Digital 1–4 signal | Sensor (enum) | Valid, invalid or not available (`cp750DigitalInputValid1-4`) |
| Bitstream format | Sensor (enum) | PCM, Dolby Digital, Dolby E or not available |
| Active decode mode | Sensor (enum) | Decode mode on the current signal path |
| Output relays | Binary sensor | On while the output relays are engaged |
| Last restart | Sensor (timestamp, diagnostic) | Derived from the SNMP agent's uptime |
| Meter L, C, R, LFE, Ls, Rs, Le, Re | Sensor (disabled by default) | Meter reading per channel, 0–60 according to the MIB |

The device shows the firmware version and serial number of the unit.

## How data is updated

- **Control** uses the ASCII protocol on TCP port **61408** (CP750 manual, section 7.2).
  The integration keeps one connection open, because the CP750 allows 20 TCP sessions and
  drops the oldest one when a 21st connects. It closes that session with `exit` when the
  entry is unloaded or reloaded, when Home Assistant stops, and before it reconnects after
  an error, so it never holds more than one. Fader, mute and input are read every 5 seconds
  (adjustable); settings such as presets, delays and decode modes are read once a minute.
  Only the settings of enabled entities are read.
- **Status** comes from the CP750 SNMP agent (UDP port 161, community `public` by default),
  using the objects of `DOLBY-CP750-MIB`. SNMP v2c is tried first, then v1.
- **Switched off is normal.** A unit that does not answer is shown as off and is picked up
  again as soon as it answers; going offline and coming back are each logged once at info
  level. Controls used while the unit is off are skipped quietly. The CP750 has no power
  command, so the integration cannot switch it on or off. Use a switched outlet for that.
- **Line endings.** The manual does not say how a command line must end. While you add the
  unit, the integration tries LF, CRLF and CR and keeps the one the unit answers to. Replies
  ending in CR, LF or CRLF are all understood.
- If a parameter does not answer twice in a row (older firmware), the entities that use it
  become unavailable and one warning is logged.
- **The CP750 does not push changes**, so a change made on the front panel shows up at the
  next poll.
- **Unknown stays unknown.** A control (number, select, switch) is unavailable while the unit
  reports no value it can show, such as `n_a` for dialnorm without a Dolby Digital signal or a
  fader value outside 0–10.0, and sensors show unknown. Nothing is filled in by Home Assistant,
  so no control starts from a guessed value, and the integration only sends what the unit
  reported or what you asked for.

## Fader protection

Home Assistant never sets the fader above the maximum from the options, and an increase of
more than 1.0 goes up in steps of 1.0, so a volume slider dragged to the top does not hit the
room at once. Lowering the fader is never delayed. This covers the media player, the Fader
entity, volume up, automations and fader commands sent with `send_command`, not the front
panel. When the input changes, the CP750 itself decides the level (fader presets); the
integration does not correct it. If the unit reports a fader value Home Assistant cannot
read, the fader is not moved and you get an error instead.

## Actions

### `dolby_cp750.send_command`

Sends one line of the ASCII protocol and returns the reply lines. Use it to test commands,
or for settings that have no entity.

```yaml
action: dolby_cp750.send_command
data:
  config_entry_id: 0123456789abcdef0123456789abcdef
  command: cp750.sys.fader ?
response_variable: reply
```

`reply.lines` then holds for example `["cp750.sys.fader 70"]`. `status` returns every
parameter, `help` the command list. The integration refreshes its state after the command.

Safeguards:

- Only Home Assistant administrators can run the action: Home Assistant itself refuses it
  for every other user. Automations and scripts can still use it.
- A command is one line of at most 256 printable ASCII characters.
- `cp750.sys.fader`, `cp750.ctrl.fader_delta` and the fader presets keep to the fader
  protection: the maximum level from the options and the ramp.
- Commands that reset the settings (`cp750.ctrl.default_params`), restart the unit
  (`cp750.ctrl.reboot`), erase its log (`cp750.ctrl.log_erase`), change its network settings
  (`cp750.sys.ip_setting`) or unlock the full command set (`cp750.sys.full_ascii_ctrl`) are
  refused unless you add `allow_destructive: true`. Asking for their value with `?` is always
  allowed.

### Example: Dolby Surround 7.1 for a feature

```yaml
action: select.select_option
target:
  entity_id: select.dolby_cp750_pcm_decode_mode_digital_1
data:
  option: 4_discrete_sur
```

## Use cases

- **Start of show:** one button or a cue from your show automation puts the CP750 on the
  cinema server input at reference level (7.0), so every show starts the same.
- **Lobby or booth dashboard:** see at a glance per auditorium whether sound is on, which
  input and format are playing and at what level, without walking into the booth.
- **Signal watch:** get a notification when the digital input of a running show loses its
  signal, before the audience complains.
- **Safe volume for staff:** a maximum fader level and ramping keep a dashboard slider or a
  mistyped automation from blasting the room.
- **Events and hires:** recall the microphone input or the non-sync input for a talk or
  walk-in music, and back to the server for the film.

## Examples

### Start of show: server input at reference level

```yaml
automation:
  - alias: "Auditorium 1: sound ready for the show"
    triggers:
      - trigger: state
        entity_id: input_boolean.show_auditorium_1
        to: "on"
    actions:
      - action: select.select_option
        target:
          entity_id: select.dolby_cp750_input
        data:
          option: dig_1
      - action: number.set_value
        target:
          entity_id: number.dolby_cp750_fader
        data:
          value: 7.0
      - action: switch.turn_off
        target:
          entity_id: switch.dolby_cp750_mute
```

### Notify when the show input loses its signal

```yaml
automation:
  - alias: "Auditorium 1: digital input lost"
    triggers:
      - trigger: state
        entity_id: sensor.dolby_cp750_digital_1_signal
        from: valid
        for: "00:00:05"
    conditions:
      - condition: state
        entity_id: select.dolby_cp750_input
        state: dig_1
    actions:
      - action: notify.notify
        data:
          message: "Auditorium 1: the CP750 lost the signal on Digital 1."
```

### Walk-in music on the non-sync input, quieter

```yaml
script:
  walk_in_music:
    sequence:
      - action: media_player.select_source
        target:
          entity_id: media_player.dolby_cp750
        data:
          source: Non-sync
      - action: media_player.volume_set
        target:
          entity_id: media_player.dolby_cp750
        data:
          volume_level: 0.5
```

The media player volume is the fader divided by 10: `0.5` is fader 5.0, `0.7` is reference
level.

## Security

The CP750 has no login on its control port, and SNMP v1/v2c sends everything in plain text.
Anyone who can reach TCP port 61408 can change the fader, reset the unit or load new
firmware, so the network around the unit is the real protection:

- Put the CP750 in a separate projection/AV VLAN, away from office, guest and Wi-Fi networks.
- Allow TCP 61408 to the CP750 only from Home Assistant, the cinema server or TMS that sends
  cues, and the laptop with the Dolby setup software (preferably only during maintenance).
- Allow UDP 161 to the CP750 only from Home Assistant. The integration opens no ports itself:
  it only connects out to TCP 61408 and UDP 161.
- Do not give the CP750 internet access.
- The CP750 accepts 20 control sessions and drops the oldest when a 21st connects; the
  integration uses one.
- Only while the "Add integration" form opens, the integration looks for units on Home
  Assistant's own private network (TCP 61408, at most 512 addresses, never public ones).
- Only Home Assistant administrators can run `dolby_cp750.send_command`, the action that
  sends raw commands to the unit; Home Assistant refuses it for every other user. Automations
  and scripts can still use it.

Within the integration, everything the unit sends is treated as untrusted, for the case that
something else on the network answers instead of the CP750:

- Replies are reduced to printable ASCII, a reply line may be at most 64 KB and a raw reply
  at most 256 KB; SNMP numbers, OIDs and lengths are checked against what SNMP allows.
- A fader value outside 0–10.0 is ignored, so it cannot steer the fader protection.
- A serial number that is not a short printable token is not used as the unique ID.
- Logs show only the last four characters of a serial number. Diagnostics redact the
  address, serial number, SNMP community, network settings, asset tag and MAC addresses.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

<!-- ha-marketplace:exclude-start -->
## Installation

### Home Assistant Marketplace

Dolby CP750 is not in the Marketplace catalog yet, so you add it by its link:

1. Go to **Settings → Marketplace** and select **Add from link** (upper right).
2. Enter `Videobarista/dolby-cp750-ha` and select **Add**. If you are asked for the type,
   choose **Integration**.
3. Open **Dolby CP750**, select **Install** and restart Home Assistant.

Or use the "Open in the Home Assistant Marketplace" button above. Adding a repository by its
link needs a GitHub connection in the Marketplace.

### Manual

Copy `custom_components/dolby_cp750` to the `custom_components` folder of your Home
Assistant configuration and restart.
<!-- ha-marketplace:exclude-end -->

## Configuration

**Settings → Devices & services → Add integration → Dolby CP750**

The CP750 has a fixed address and does not announce itself on the network, so Home Assistant
cannot discover it by itself. Instead, when you open the form, the integration searches Home
Assistant's own network for CP750 units on the control port and lists them with their
firmware version. Pick yours, or type the address if it is not listed (for example when the
CP750 is in another network than Home Assistant). Without a unit found, Dolby's factory
address `192.168.1.136` is filled in.

| Field | Description |
| --- | --- |
| Host | A CP750 from the list, or its IP address or host name |
| Port | TCP port of the ASCII control protocol: 61408 |
| Use SNMP | Read signal status, bitstream format, decode mode, relays and meters (UDP 161) |
| SNMP community | Read community, usually `public` |

The unit must be switched on and reachable while you add it. Use **Reconfigure** on the
integration entry to change the address or the SNMP settings later; that also checks the
line ending again.

**Options**

| Option | Default | Description |
| --- | --- | --- |
| Polling interval | 5 s | How often fader, mute and input are read (2–60 seconds) |
| Maximum fader level | 10.0 | Home Assistant never sets the fader or a fader preset higher |
| Ramp large fader increases | on | Raise the fader in steps of 1.0 instead of one jump |

## Known limitations

- The SNMP object IDs come from `DOLBY-CP750-MIB`, combined with Dolby's enterprise number
  6729 and `DOLBY-PRODUCTS-MIB` (`cp750Root` is `1.3.6.1.4.1.6729.2.1.1.1.2`). The
  diagnostics download contains an SNMP walk of the Dolby subtree, which shows what a unit
  really reports.
- The MIB does not say in which unit the meters are; they are shown as plain numbers.
- Dolby's release notes for firmware 1.2.8.3 mention that switching to Non-sync while it is
  set to format 71 (Mono C) can distort the audio until the CP750 is restarted.
- The CP750 also has a "full command set" (EQ, room calibration, more status) that an older
  edition of the manual describes. It is not part of this integration because its details
  differ between editions of the manual; `send_command` can be used to explore it.
- Only one CP750 can be found per address, and only in Home Assistant's own network; a unit
  in another network or VLAN has to be added by its address.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| *Cannot connect* while adding | The CP750 is on, the address is right, and TCP port 61408 is allowed from Home Assistant (VLAN, firewall). |
| *Not a CP750* while adding | Something else answers on that address and port. Check the address; the CP750 uses port 61408. |
| *SNMP does not answer* while adding | SNMP is reachable on UDP 161 and the community is right, or switch SNMP off; control works without it. |
| The unit is not in the list | It is in another network than Home Assistant, or it was off. Type its address. |
| Everything shows unavailable, the player shows off | The unit is off or unreachable; it comes back by itself. Check **Connection** (diagnostic). |
| A repair says a different CP750 answers | The address now leads to another unit (another serial number). Use **Reconfigure** to enter the right address. |
| One entity stays unavailable | The firmware does not answer that parameter (see the warning in the log; reload the entry after a firmware update), or the setting does not apply right now, such as dialnorm without a Dolby Digital signal. |
| The player has no volume, mute or source control | The unit reports a fader, mute or input value the integration cannot read. The control comes back with the next readable value. |
| The fader does not go higher | The maximum fader level in the options. Increases above 1.0 go up in steps. |
| SNMP entities are unavailable, controls work | SNMP stopped answering: check the community, UDP 161 and that SNMP is on in the CP750. |

For a closer look, enable debug logging on the integration page (**Enable debug logging**),
reproduce the problem and disable it again to download the log, or download the diagnostics
from the device page. Both leave out the address, serial number, SNMP community, network
settings, asset tag and MAC addresses (serial numbers in the log show only their last four
characters). Please attach them to an [issue](https://github.com/Videobarista/dolby-cp750-ha/issues).

## Local only

The integration only talks to your CP750: TCP port 61408 and UDP port 161 at the address you
configured and, while the "Add integration" form opens, the search on Home Assistant's own
private network. It needs no internet, cloud account or vendor software, opens no ports and
has no Python requirements. The **Local only** workflow checks this on every change with
[`scripts/check_local_only.py`](scripts/check_local_only.py) (manifest, including the
connectivity `network` that the Marketplace filters on, imports, listeners and hard-coded
addresses), and the tests record every connection the integration tries to open.

## Removal

1. Go to **Settings → Devices & services** and open **Dolby CP750**.
2. Open the menu (three dots) next to the entry and choose **Delete**.
3. To remove the files as well: go to **Settings → Marketplace**, open **Dolby CP750**, open
   the menu (three dots) and choose **Uninstall**, or delete `custom_components/dolby_cp750`
   for a manual installation. Restart Home Assistant afterwards.

Nothing is changed on the CP750 itself.

## Quality scale

This integration is aligned with the **Gold** tier (and so Bronze and Silver) of the
[Home Assistant integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
Home Assistant only grades integrations that ship with Home Assistant itself, so this is a
self-assessment, not an official rating. The status per rule, with the reason for every
exemption (for example discovery: the CP750 cannot announce itself), is recorded in
[`quality_scale.yaml`](custom_components/dolby_cp750/quality_scale.yaml).

## Development

The tests use Home Assistant's own test package (`pytest-homeassistant`, on the same version
as Home Assistant) and run on every push, with coverage. They talk to an in-memory CP750 and SNMP agent that follow the
manual and the MIB. `tests/test_fuzz.py` also feeds the reply parser and the SNMP decoder a
few thousand random and mutated inputs with a fixed seed, so every run is the same and takes
a few seconds. To run them locally (Python 3.14):

```bash
pip install -r requirements_test.txt
pytest --cov --cov-report=term-missing
```

## Credits

- Protocol: *Dolby CP750 Digital Cinema Processor Manual*, section 7.2 (ASCII control) and
  the `DOLBY-CP750-MIB`.
- Real-world behaviour of the ASCII protocol (line endings, `status` output, session limit)
  was checked against [cp750-java](https://github.com/Cybso/cp750-java) by Roland Tapken,
  the library behind the openHAB DolbyCP binding.

## Disclaimer

This is an independent community project. It is not affiliated with, endorsed by, sponsored
by or supported by Dolby Laboratories. Dolby is a trademark of Dolby Laboratories. The icon
and logo are generic drawings made for this project; they are not Dolby logos. Use it at your
own risk: you are responsible for the sound level in your auditorium.

## License

[MIT](LICENSE)
