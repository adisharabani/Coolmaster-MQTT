import pytest

from coolmaster_mqtt import protocol as p

# a real `ls2` reply (with the connect prompt and the final OK)
LS_REPLY = (">L1.001 OFF 21.0C 19.9C High Cool OK   # 0\r\n"
            "L1.002 ON 22.5C 21C Low  Heat OK   - 1\r\n"
            "L1.003 OFF 18C 22C VLow Dry  E5   # 0\r\n"
            "OK\r\n>")


def test_response_complete():
    assert p.response_complete(LS_REPLY)
    assert p.response_complete("OK\r\n>")
    assert p.response_complete(">Unknown command\r\n>")
    assert not p.response_complete(">L1.001 OFF 21C 20C High Cool OK   # 0\r\n")   # OK column isn't the end
    assert not p.response_complete(">")


def test_response_lines_and_errors():
    assert p.response_lines(LS_REPLY)[0].startswith("L1.001")
    assert len(p.response_lines(LS_REPLY)) == 3
    with pytest.raises(p.CoolMasterError):
        p.response_lines(">Unknown command\r\n>")


def test_parse_ls():
    units = p.parse_ls(p.response_lines(LS_REPLY))
    assert units["L1.001"] == {"power": "off", "mode": "cool", "setpoint": "21", "temperature": "19.9",
                               "fan": "high", "fault": "OK", "filter": "1", "demand": "0"}
    assert units["L1.002"]["power"] == "on" and units["L1.002"]["setpoint"] == "22.5"
    assert units["L1.002"]["filter"] == "0" and units["L1.002"]["demand"] == "1"
    assert units["L1.003"]["fan"] == "vlow" and units["L1.003"]["fault"] == "E5"
    assert p.parse_ls(["garbage", ""]) == {}


def test_set_commands():
    assert p.set_commands("L1.001", "power", "on") == ["on L1.001"]
    assert p.set_commands("L1.001", "power", "0") == ["off L1.001"]
    assert p.set_commands("L1.001", "mode", "Heat") == ["heat L1.001"]
    assert p.set_commands("L1.001", "fan", "auto") == ["fspeed L1.001 a"]
    assert p.set_commands("L1.001", "setpoint", "23.4") == ["temp L1.001 23"]


def test_set_commands_rejects_bad_values():
    assert p.set_commands("L1.001", "power", "maybe") == []
    assert p.set_commands("L1.001", "mode", "turbo") == []
    assert p.set_commands("L1.001", "setpoint", "40") == []          # out of range
    assert p.set_commands("L1.001", "setpoint", "warm") == []
    assert p.set_commands("L1.001", "temperature", "20") == []       # read-only
    assert p.set_commands("X; reboot", "power", "on") == []          # not a unit id
