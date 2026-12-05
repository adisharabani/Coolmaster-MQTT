"""The connection to the CoolMaster: one short TCP session per command, as the CoolMaster's ASCII
port is happiest with (and so other clients, e.g. HomeKit's plugin or Jarvis, can use it too)."""

from __future__ import annotations

import asyncio
import contextlib

from . import protocol


class CoolMaster:
    def __init__(self, host: str, port: int = 10102, timeout: float = 5.0):
        self.host, self.port, self.timeout = host, port, timeout
        self._lock = asyncio.Lock()   # one command at a time

    async def command(self, line: str) -> list[str]:
        """Send one command; return its reply lines. Raises CoolMasterError / OSError / TimeoutError."""
        async with self._lock:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
            try:
                writer.write((line + "\r\n").encode())
                await writer.drain()
                out = b""
                while True:
                    chunk = await asyncio.wait_for(reader.read(4096), self.timeout)
                    if not chunk:
                        break
                    out += chunk
                    if protocol.response_complete(out.decode(errors="replace")):
                        break
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
        return protocol.response_lines(out.decode(errors="replace"))

    async def ls(self) -> dict[str, dict[str, str]]:
        return protocol.parse_ls(await self.command("ls2"))   # ls2: tenths of a degree
