"""Loading the service's configuration. Minimal on purpose: how to reach the CoolMaster and the broker,
and (optionally) names for the units.

YAML shape:

    coolmaster: 192.168.1.102
    port: 10102              # optional
    poll: 15                 # seconds between polls (optional, default 15)
    min_temp: 16             # setpoint writes outside this range are ignored (optional)
    max_temp: 32
    mqtt:
      host: 127.0.0.1
      port: 1883
      prefix: coolmaster     # topic root (default "coolmaster")
      username: ...          # optional
      password: ...          # optional
      client_id: coolmaster-mqtt
    names:                   # optional: what each unit is called
      L1.001: Amit
      L1.002: Kitchen
    units:                   # optional: leave out to follow every unit `ls` reports
      - L1.001
      - { id: L1.002, name: Kitchen }   # a name can be given here too

The CoolMaster only knows unit numbers, so names live here. A unit's name is published retained on
<prefix>/<uid>/$config ({"name": ...}) and in the $structure catalog. When `units` is given, only
those units are followed; `names` alone doesn't limit anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .protocol import UID_RE


class ConfigError(ValueError):
    pass


@dataclass
class Unit:
    id: str
    name: str = ""


@dataclass
class MqttConfig:
    host: str = "127.0.0.1"
    port: int = 1883
    prefix: str = "coolmaster"
    username: str | None = None
    password: str | None = None
    client_id: str = "coolmaster-mqtt"


@dataclass
class Config:
    coolmaster: str
    mqtt: MqttConfig
    port: int = 10102
    poll: float = 15.0
    min_temp: float = 16
    max_temp: float = 32
    units: list[Unit] = field(default_factory=list)
    unit_names: dict[str, str] = field(default_factory=dict)   # the `names:` section

    @property
    def names(self) -> dict[str, str]:
        """uid → name, for the units that have one (`names:`, or a name in `units:`, which wins)."""
        return {**self.unit_names, **{u.id: u.name for u in self.units if u.name}}

    @property
    def followed(self) -> set[str]:
        """The units to follow; empty = every unit the CoolMaster reports."""
        return {u.id for u in self.units}


def _str(v) -> str:
    return str(v).strip()


def parse_config(data: dict) -> Config:
    if not data.get("coolmaster"):
        raise ConfigError("missing required setting: coolmaster")
    m = data.get("mqtt") or {}
    mqtt = MqttConfig(
        host=_str(m.get("host", "127.0.0.1")), port=int(m.get("port", 1883)),
        prefix=_str(m.get("prefix", "coolmaster")).rstrip("/") or "coolmaster",
        username=(_str(m["username"]) if m.get("username") else None),
        password=(str(m["password"]) if m.get("password") else None),
        client_id=_str(m.get("client_id", "coolmaster-mqtt")))
    units = []
    for u in data.get("units") or []:
        uid = _str(u.get("id", "")) if isinstance(u, dict) else _str(u)
        if not UID_RE.match(uid):
            raise ConfigError(f"unit id must look like L1.001 (got {uid!r})")
        units.append(Unit(id=uid, name=_str(u.get("name", "")) if isinstance(u, dict) else ""))
    ids = [u.id for u in units]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ConfigError(f"unit ids must be unique; repeated: {', '.join(dupes)}")
    names = data.get("names") or {}
    if not isinstance(names, dict):
        raise ConfigError("names must be a mapping of unit id to name (L1.001: Kitchen)")
    unit_names = {}
    for uid, name in names.items():
        if not UID_RE.match(_str(uid)):
            raise ConfigError(f"unit id must look like L1.001 (got {uid!r} in names)")
        if name is not None and _str(name):
            unit_names[_str(uid)] = _str(name)
    poll = float(data.get("poll", 15))
    if poll < 1:
        raise ConfigError("poll must be at least 1 second")
    return Config(coolmaster=_str(data["coolmaster"]), port=int(data.get("port", 10102)), poll=poll,
                  min_temp=float(data.get("min_temp", 16)), max_temp=float(data.get("max_temp", 32)),
                  mqtt=mqtt, units=units, unit_names=unit_names)


def load_config(path: str | Path) -> Config:
    data = yaml.safe_load(Path(path).read_text()) or {}
    if not isinstance(data, dict):
        raise ConfigError("the config file must be a YAML mapping")
    return parse_config(data)
