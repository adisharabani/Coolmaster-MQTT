# coolmaster-mqtt

A small, standalone service that bridges a **CoolMasterNet** (CoolAutomation) AC gateway to **MQTT**.
It talks to the CoolMaster's ASCII port (TCP 10102), publishes each indoor unit's state as retained
MQTT messages, accepts writes on `/set` topics, and keeps an `online`/`offline` status so a stale
retained value isn't trusted when the CoolMaster or the service is down.

It is agnostic to whatever consumes the topics, and uses one short TCP session per command, so other
clients (e.g. a HomeKit plugin) can keep using the CoolMaster alongside it.

## Topics

Under the configured prefix (default `coolmaster`); `<uid>` is the CoolMaster's unit id, e.g. `L1.001`:

| Topic | Meaning | Retained |
|---|---|---|
| `coolmaster/<uid>/power` | `on` / `off` (write with `/set`: `on`/`off`/`1`/`0`/`true`/`false`) | yes |
| `coolmaster/<uid>/mode` | `cool` `heat` `fan` `dry` `auto` (writable) | yes |
| `coolmaster/<uid>/setpoint` | target temperature (writable, within `min_temp`..`max_temp`) | yes |
| `coolmaster/<uid>/fan` | `low` `med` `high` `top` `auto` `vlow` (writable) | yes |
| `coolmaster/<uid>/temperature` | room temperature | yes |
| `coolmaster/<uid>/fault` | `OK`, or the unit's fault code | yes |
| `coolmaster/<uid>/filter` | `1` when the filter needs cleaning | yes |
| `coolmaster/<uid>/demand` | `1` while the unit is calling | yes |
| `coolmaster/<uid>/$config` | JSON `{"name": "Kitchen"}`: the unit's name from the config (absent for a unit without one) | yes |
| `coolmaster/$status` | `online` / `offline` (also the MQTT last-will) | yes |
| `coolmaster/$structure` | JSON catalog: the units (with names, if configured), modes, fan speeds, setpoint range | yes |

Write a value by publishing to the attribute's topic plus `/set`, e.g. `coolmaster/L1.001/setpoint/set`
→ `23`. The CoolMaster doesn't push changes, so the service polls `ls2` (tenths of a degree; every 15 s by default, `poll:` in the config),
publishes only what changed, and polls again right after a write — what's published is always what
the CoolMaster reports. `$status` turns `offline` after three failed polls in a row.

## Configure

Copy `config.example.yaml`. Only `coolmaster` (its address) is required. Without a `units` list every
unit the CoolMaster reports is followed; with one, only those units.

The CoolMaster only knows unit numbers (its own `props` name table is usually empty), so names are
set here, under `names:` (`L1.001: Kitchen`). Each is published on `coolmaster/<uid>/$config` and in
`$structure`; change the config and restart the service, and a name that was removed is cleared from
the broker.

## Run

```bash
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python -m coolmaster_mqtt -c config.yaml        # -v for debug logging
```

To run it as a service, `infra/install.sh` sets up a `coolmaster-mqtt` system user, a venv in
`/opt/coolmaster-mqtt`, `/etc/coolmaster-mqtt.yaml` (from the example the first time — fill it in),
and the systemd unit (`systemd/coolmaster-mqtt.service`), then enables and starts it. Safe to re-run.

## Develop / test

```bash
pip install -r requirements.txt pytest
pytest -q
```

The `ls2` parsing, reply handling, command building and MQTT topic mapping are unit-tested without a
CoolMaster or a broker.
