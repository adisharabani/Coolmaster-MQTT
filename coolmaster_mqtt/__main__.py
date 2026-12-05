"""Entry point: `python -m coolmaster_mqtt -c /path/to/config.yaml` (or the `coolmaster-mqtt` script)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .bridge import Bridge
from .config import ConfigError, load_config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="coolmaster-mqtt", description="Bridge a CoolMasterNet to MQTT.")
    ap.add_argument("-c", "--config", required=True, help="path to the YAML config file")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        cfg = load_config(args.config)
    except (OSError, ConfigError) as e:
        print(f"coolmaster-mqtt: {e}", file=sys.stderr)
        return 2
    logging.getLogger("coolmaster-mqtt").info(
        "CoolMaster %s:%d, polling every %ss, broker %s:%d, %s", cfg.coolmaster, cfg.port, cfg.poll,
        cfg.mqtt.host, cfg.mqtt.port, f"{len(cfg.units)} unit(s)" if cfg.units else "all units")
    try:
        asyncio.run(Bridge(cfg).run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
