"""The CoolMasterNet ASCII protocol (TCP, port 10102), as pure functions so they can be tested without
a CoolMaster or a broker: parsing `ls`, recognising the end of a reply, and turning MQTT writes into
commands. The socket and MQTT I/O live in coolmaster.py and bridge.py.

Protocol reference:
  on connect the CoolMaster prints a ">" prompt; each command is a line, and its reply ends with a
  line "OK" (or "Unknown command" / "Error ...") followed by a new ">" prompt.

  ls2                   one line per indoor unit (`ls` is the same in whole degrees):
                        L1.001 OFF 21.0C 19.9C High Cool OK   # 0
                        uid, power, setpoint, room temperature, fan, mode, fault code ("OK" when
                        none), filter ("#" = needs cleaning, "-" = fine), demand (0/1)
  on <uid> / off <uid>  power
  cool|heat|fan|dry|auto <uid>   mode
  temp <uid> <t>        setpoint
  fspeed <uid> l|m|h|t|a|v       fan speed (low, med, high, top, auto, very low)

The CoolMaster never pushes changes on this port, so the bridge polls `ls2`.
"""

from __future__ import annotations

import re

STATUS = "$status"        # retained <prefix>/$status: "online" / "offline"
STRUCTURE = "$structure"  # retained <prefix>/$structure: JSON catalog of the units
CONFIG = "$config"        # retained <prefix>/<uid>/$config: JSON {"name": ...}, for a unit named in the config

UID_RE = re.compile(r"^L\d\.\d{3}$")
LS_RE = re.compile(
    r"^(L\d\.\d{3})\s+(ON|OFF)\s+(-?[\d.]+)([CF])\s+(-?[\d.]+)([CF])\s+(\S+)\s+(\S+)\s+(\S+)"
    r"(?:\s+(\S+))?(?:\s+(\S+))?")

MODES = ("cool", "heat", "fan", "dry", "auto")
FANS = {"low": "l", "med": "m", "high": "h", "top": "t", "auto": "a", "vlow": "v"}
WRITABLE = ("power", "mode", "setpoint", "fan")
ATTRIBUTES = ("power", "mode", "setpoint", "temperature", "fan", "fault", "filter", "demand")

_DONE_RE = re.compile(r"(^|\n)[>\s]*(OK|Unknown command|Error.*)\s*\r?\n>?\s*$")


class CoolMasterError(Exception):
    pass


def format_num(text) -> str:
    """'21' / '21.0' / 21.5 → '21' / '21' / '21.5'."""
    try:
        n = float(text)
    except (TypeError, ValueError):
        return str(text)
    return str(int(n)) if n.is_integer() else f"{n:g}"


def response_complete(text: str) -> bool:
    """Has the reply to a command fully arrived (its OK / error line, then the prompt)?"""
    return bool(_DONE_RE.search(text))


def response_lines(text: str) -> list[str]:
    """A complete reply → its content lines (without prompts and the final OK); raises on an error."""
    lines = [ln.strip().lstrip(">").strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines or lines[-1] != "OK":
        raise CoolMasterError(f"CoolMaster said: {' / '.join(lines[-2:]) or 'nothing'}")
    return lines[:-1]


def parse_ls(lines: list[str]) -> dict[str, dict[str, str]]:
    """`ls` lines → {uid: {attribute: value}}, every value a string as it will be published."""
    units = {}
    for line in lines:
        m = LS_RE.match(line.strip())
        if not m:
            continue
        uid, power, sp, _, temp, _, fan, mode, fault, filt, demand = m.groups()
        units[uid] = {
            "power": "on" if power == "ON" else "off",
            "mode": mode.lower(),
            "setpoint": format_num(sp),
            "temperature": format_num(temp),
            "fan": fan.lower(),
            "fault": fault,
            "filter": "1" if filt == "#" else "0",
            "demand": demand if demand is not None else "0",
        }
    return units


def set_commands(uid: str, attribute: str, payload: str, min_temp: float = 16, max_temp: float = 32) -> list[str]:
    """A write to one attribute → the command(s) to send; [] if the value isn't valid."""
    if not UID_RE.match(uid):
        return []
    v = (payload or "").strip().lower()
    if attribute == "power":
        if v in ("on", "1", "true"):
            return [f"on {uid}"]
        if v in ("off", "0", "false"):
            return [f"off {uid}"]
    elif attribute == "mode":
        if v in MODES:
            return [f"{v} {uid}"]
    elif attribute == "fan":
        if v in FANS:
            return [f"fspeed {uid} {FANS[v]}"]
    elif attribute == "setpoint":
        try:
            t = float(v)
        except ValueError:
            return []
        if min_temp <= t <= max_temp:
            return [f"temp {uid} {int(round(t))}"]
    return []
