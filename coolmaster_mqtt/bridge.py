"""Bridges the CoolMaster and MQTT. Topic layout under the configured prefix (default `coolmaster`),
modelled on our HomeKit-over-MQTT and lutron-mqtt services — retained current values, a `/set`
topic to write, a retained `$status` with a last-will, and a retained `$structure` catalog:

    coolmaster/<uid>/power          "on" / "off"                          (retained)  /set
    coolmaster/<uid>/mode           cool | heat | fan | dry | auto        (retained)  /set
    coolmaster/<uid>/setpoint       target temperature                    (retained)  /set
    coolmaster/<uid>/fan            low | med | high | top | auto | vlow  (retained)  /set
    coolmaster/<uid>/temperature    room temperature                      (retained)
    coolmaster/<uid>/fault          "OK", or the unit's fault code        (retained)
    coolmaster/<uid>/filter         "1" when the filter needs cleaning    (retained)
    coolmaster/<uid>/demand         "1" while the unit is calling         (retained)
    coolmaster/<uid>/$config        JSON {"name": "Kitchen"}: the unit's name from this service's
                                    config (retained; absent for a unit without a name)
    coolmaster/$status              "online" / "offline"                  (retained, last-will)
    coolmaster/$structure           JSON: the units, their names and attributes (retained)

The CoolMaster doesn't push changes, so the bridge polls `ls` and publishes only what changed; after a
write it polls again at once, so what's published is always what the CoolMaster reports. `$status`
goes offline only after several polls in a row fail (a single busy moment isn't an outage).

The CoolMaster only knows unit numbers; names come from the config (`names:`). A `$config` left on the
broker for a unit that no longer has that name is corrected or cleared when the bridge connects.

The mapping (changes, set_commands, structure, unit_config) is pure so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import json
import logging

import aiomqtt

from . import protocol
from .config import Config
from .coolmaster import CoolMaster

log = logging.getLogger("bridge")

FAILS_BEFORE_OFFLINE = 3


class Bridge:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.prefix = cfg.mqtt.prefix
        self.status_topic = f"{self.prefix}/{protocol.STATUS}"
        self.structure_topic = f"{self.prefix}/{protocol.STRUCTURE}"
        self.cm = CoolMaster(cfg.coolmaster, cfg.port)
        self.published: dict[str, dict[str, str]] = {}   # what the broker has, per unit
        self._writes: asyncio.Queue = asyncio.Queue()
        self._poll_now = asyncio.Event()

    # ------------------------------------------------------------------ pure mapping
    def follows(self, uid: str) -> bool:
        return not self.cfg.units or uid in self.cfg.followed

    def unit_config(self, uid: str) -> str:
        """What `<prefix>/<uid>/$config` should hold: the unit's name as JSON, or "" (no message)."""
        name = self.cfg.names.get(uid) if self.follows(uid) else None
        return json.dumps({"name": name}, ensure_ascii=False) if name else ""

    def config_fix(self, topic: str, payload: str) -> tuple[str, str] | None:
        """A `<prefix>/<uid>/$config` on the broker that isn't what the config says → the (topic,
        payload) that puts it right ("" clears it). None when it's right, or not such a topic."""
        head, tail = self.prefix + "/", "/" + protocol.CONFIG
        if not topic.startswith(head) or not topic.endswith(tail):
            return None
        uid = topic[len(head):-len(tail)]
        if "/" in uid:
            return None
        want = self.unit_config(uid)
        return None if payload == want else (topic, want)

    def changes(self, units: dict[str, dict[str, str]]) -> list[tuple[str, str]]:
        """New `ls` state → the (topic, payload) messages for whatever differs from what's published."""
        out = []
        for uid, attrs in sorted(units.items()):
            if not self.follows(uid):
                continue
            old = self.published.get(uid, {})
            for attr in protocol.ATTRIBUTES:
                if attr in attrs and old.get(attr) != attrs[attr]:
                    out.append((f"{self.prefix}/{uid}/{attr}", attrs[attr]))
        return out

    def set_commands(self, topic: str, payload: str) -> list[str]:
        """A `<prefix>/<uid>/<attribute>/set` message → the command(s) to send (empty if not ours)."""
        head = self.prefix + "/"
        if not topic.startswith(head) or not topic.endswith("/set"):
            return []
        parts = topic[len(head):-len("/set")].split("/")
        if len(parts) != 2 or parts[1] not in protocol.WRITABLE or not self.follows(parts[0]):
            return []
        if self.published and parts[0] not in self.published:
            return []   # a unit the CoolMaster doesn't have
        return protocol.set_commands(parts[0], parts[1], payload, self.cfg.min_temp, self.cfg.max_temp)

    def structure(self, uids) -> str:
        names = self.cfg.names
        units = []
        for uid in sorted(u for u in uids if self.follows(u)):
            entry = {"id": uid}
            if names.get(uid):
                entry["name"] = names[uid]
            entry["writable"] = list(protocol.WRITABLE)
            entry["attributes"] = list(protocol.ATTRIBUTES)
            units.append(entry)
        return json.dumps({"units": units, "modes": list(protocol.MODES), "fans": list(protocol.FANS),
                           "min_temp": self.cfg.min_temp, "max_temp": self.cfg.max_temp}, ensure_ascii=False)

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        delay = 1
        loop = asyncio.get_running_loop()
        while True:
            began = loop.time()
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # a session always ends with an error (the broker went away), so the wait starts over when
                # it had been up for a while: back within a second or two of a broker restart, not 30 s later
                if loop.time() - began > 60:
                    delay = 1
                log.warning("broker connection: %s; retrying in %ss", e, delay)
            else:
                delay = 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _session(self) -> None:
        m = self.cfg.mqtt
        will = aiomqtt.Will(self.status_topic, "offline", qos=1, retain=True)
        async with aiomqtt.Client(m.host, m.port, username=m.username, password=m.password,
                                  identifier=m.client_id, will=will) as client:
            log.info("connected to broker %s:%d (prefix %s)", m.host, m.port, self.prefix)
            self.published = {}            # a new session republishes everything
            await client.subscribe(f"{self.prefix}/+/+/set", qos=1)
            await client.subscribe(f"{self.prefix}/+/{protocol.CONFIG}", qos=1)   # names left from before
            tasks = [asyncio.create_task(self._poller(client)), asyncio.create_task(self._writer())]
            try:
                async for msg in client.messages:
                    payload = msg.payload.decode(errors="replace") if isinstance(msg.payload, (bytes, bytearray)) else str(msg.payload or "")
                    fix = self.config_fix(str(msg.topic), payload)
                    if fix:
                        await client.publish(fix[0], fix[1], qos=1, retain=True)
                        log.info("%s %s", "corrected" if fix[1] else "cleared", fix[0])
                        continue
                    if str(msg.topic).endswith("/" + protocol.CONFIG):
                        continue
                    commands = self.set_commands(str(msg.topic), payload)
                    if commands:
                        self._writes.put_nowait(commands)
                    elif str(msg.topic).endswith("/set"):
                        log.warning("ignored %s = %r", msg.topic, payload)
            finally:
                for t in tasks:
                    t.cancel()

    async def _poller(self, client: aiomqtt.Client) -> None:
        fails, online, known = 0, None, None
        while True:
            try:
                units = await self.cm.ls()
                fails = 0
                if set(units) != known:
                    known = set(units)
                    await client.publish(self.structure_topic, self.structure(known), qos=1, retain=True)
                    for uid in sorted(known):
                        if self.unit_config(uid):
                            await client.publish(f"{self.prefix}/{uid}/{protocol.CONFIG}", self.unit_config(uid),
                                                 qos=1, retain=True)
                    log.info("CoolMaster reports %d unit(s)", len(known))
                for topic, payload in self.changes(units):
                    await client.publish(topic, payload, qos=1, retain=True)
                self.published = {u: dict(a) for u, a in units.items() if self.follows(u)}
                if online is not True:
                    online = True
                    await client.publish(self.status_topic, "online", qos=1, retain=True)
            except (OSError, asyncio.TimeoutError, protocol.CoolMasterError) as e:
                fails += 1
                log.warning("poll failed (%d): %s", fails, e)
                if fails >= FAILS_BEFORE_OFFLINE and online is not False:
                    online = False
                    await client.publish(self.status_topic, "offline", qos=1, retain=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("poll cycle failed")   # e.g. a publish during a broker hiccup; keep polling
            self._poll_now.clear()
            try:
                await asyncio.wait_for(self._poll_now.wait(), self.cfg.poll)
            except asyncio.TimeoutError:
                pass

    async def _writer(self) -> None:
        while True:
            commands = await self._writes.get()
            for cmd in commands:
                try:
                    await self.cm.command(cmd)
                    log.info("sent %s", cmd)
                except Exception as e:
                    log.warning("%s failed: %s", cmd, e)
            self._poll_now.set()   # publish the confirmed state right away
