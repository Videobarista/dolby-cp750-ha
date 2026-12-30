# Security Policy

## Supported versions

Only the latest release receives fixes.

| Version | Supported |
| ------- | --------- |
| 1.4.x   | Yes       |
| < 1.4   | No        |

## Reporting a vulnerability

Please report security issues privately through GitHub:
**Security** tab of this repository → **Report a vulnerability**.
Do not open a public issue for security problems.

You can expect a first reply within a week.

## Deployment notes

- The CP750 ASCII control port (TCP 61408) has no authentication: anyone who can reach it
  can change the fader, reset the unit or load new firmware. Keep the CP750 in a separate
  projection VLAN and allow port 61408 only from Home Assistant, the cinema server and the
  setup laptop. See the Security section of the README for the full network advice.
- SNMP v1/v2c sends the community string in clear text. The integration only reads (GET and
  GETNEXT, never SET); allow UDP 161 only from Home Assistant.
- The integration opens no ports and needs no internet access. Only while the "Add
  integration" form opens does it look for units on Home Assistant's own private network
  (TCP 61408, at most 512 addresses); the Local only workflow checks this on every change.
- The `dolby_cp750.send_command` action is an admin action: Home Assistant itself refuses it
  for every user who is not an administrator (automations and scripts can still use it). Commands that reset, restart or re-address the unit need
  `allow_destructive: true`, and fader commands keep to the fader protection.
- Diagnostics downloads redact the address, serial number, SNMP community, network settings,
  asset tag and MAC addresses.
