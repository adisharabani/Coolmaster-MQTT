import json

import pytest

from coolmaster_mqtt.bridge import Bridge
from coolmaster_mqtt.config import ConfigError, parse_config

UNIT = {"power": "off", "mode": "cool", "setpoint": "21", "temperature": "20", "fan": "high",
        "fault": "OK", "filter": "0", "demand": "0"}


def _bridge(**extra):
    return Bridge(parse_config({"coolmaster": "cm", **extra}))


def test_changes_publish_everything_first_then_only_diffs():
    b = _bridge()
    first = b.changes({"L1.001": UNIT})
    assert ("coolmaster/L1.001/power", "off") in first and len(first) == 8
    b.published = {"L1.001": dict(UNIT)}
    assert b.changes({"L1.001": {**UNIT, "power": "on", "temperature": "21"}}) == [
        ("coolmaster/L1.001/power", "on"), ("coolmaster/L1.001/temperature", "21")]
    assert b.changes({"L1.001": UNIT}) == []


def test_configured_units_limit_what_is_followed():
    b = _bridge(units=[{"id": "L1.002", "name": "Kitchen AC"}])
    assert b.changes({"L1.001": UNIT}) == []
    assert b.set_commands("coolmaster/L1.001/power/set", "on") == []
    assert b.set_commands("coolmaster/L1.002/power/set", "on") == ["on L1.002"]


def test_set_commands_topics():
    b = _bridge()
    b.published = {"L1.001": dict(UNIT)}
    assert b.set_commands("coolmaster/L1.001/setpoint/set", "24") == ["temp L1.001 24"]
    assert b.set_commands("coolmaster/L1.001/mode/set", "dry") == ["dry L1.001"]
    assert b.set_commands("coolmaster/L1.001/temperature/set", "24") == []   # read-only
    assert b.set_commands("coolmaster/L1.009/power/set", "on") == []         # unit the CoolMaster lacks
    assert b.set_commands("coolmaster/L1.001/power", "on") == []             # not /set
    assert b.set_commands("other/L1.001/power/set", "on") == []


def test_setpoint_range_from_config():
    b = _bridge(min_temp=18, max_temp=26)
    assert b.set_commands("coolmaster/L1.001/setpoint/set", "17") == []
    assert b.set_commands("coolmaster/L1.001/setpoint/set", "26") == ["temp L1.001 26"]


def test_structure():
    b = _bridge(units=[{"id": "L1.001", "name": "Amit AC"}, {"id": "L1.002"}])
    s = json.loads(b.structure({"L1.001", "L1.002", "L1.003"}))
    assert [u["id"] for u in s["units"]] == ["L1.001", "L1.002"]     # L1.003 isn't followed
    assert s["units"][0]["name"] == "Amit AC" and "name" not in s["units"][1]
    assert "setpoint" in s["units"][0]["writable"] and "temperature" not in s["units"][0]["writable"]
    assert "cool" in s["modes"] and "auto" in s["fans"]


def test_config_validation():
    with pytest.raises(ConfigError):
        parse_config({})
    with pytest.raises(ConfigError):
        parse_config({"coolmaster": "cm", "units": [{"id": "bedroom"}]})
    with pytest.raises(ConfigError):
        parse_config({"coolmaster": "cm", "units": ["L1.001", "L1.001"]})
    cfg = parse_config({"coolmaster": "cm", "mqtt": {"prefix": "ac/"}, "units": ["L1.001"]})
    assert cfg.mqtt.prefix == "ac" and cfg.port == 10102 and cfg.poll == 15 and cfg.units[0].id == "L1.001"
