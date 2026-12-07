"""The gateway reconnects both connections after the MLGW restarts."""

import asyncio
import importlib
from pathlib import Path
import sys
import tempfile
import time
from types import ModuleType
import unittest
from unittest.mock import patch

from homeassistant.core import HomeAssistant

# Load the gateway without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_reconnect_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "mlgw")]
sys.modules[PACKAGE] = package
gateway_module = importlib.import_module(f"{PACKAGE}.gateway")


class FakeMlgw:
    """The MLGW protocol port and the ML CLI (telnet) of a gateway."""

    def __init__(self):
        self.servers = []
        self.writers = set()
        self.ports = None
        self.connects = {"mlgw": 0, "cli": 0}

    async def _mlgw(self, reader, writer):
        self.connects["mlgw"] += 1
        self.writers.add(writer)
        try:
            while data := await reader.read(256):
                if data[1:2] == b"\x36":  # ping -> login required
                    writer.write(b"\x01\x31\x04\x00FAIL")
                elif data[1:2] == b"\x30":  # login -> OK
                    writer.write(b"\x01\x31\x02\x00OK")
                await writer.drain()
        except OSError:
            pass

    async def _cli(self, reader, writer):
        self.connects["cli"] += 1
        self.writers.add(writer)
        try:
            writer.write(b"login: ")
            await reader.readline()
            writer.write(b"\r\nMLGW >")
            while await reader.read(256):
                pass
        except OSError:
            pass

    async def start(self):
        ports = self.ports or (0, 0)
        self.servers = [
            await asyncio.start_server(self._mlgw, "127.0.0.1", ports[0], reuse_address=True),
            await asyncio.start_server(self._cli, "127.0.0.1", ports[1], reuse_address=True),
        ]
        self.ports = tuple(s.sockets[0].getsockname()[1] for s in self.servers)

    async def stop(self):
        """Close the listening sockets and every connection, like a restart does."""
        for server in self.servers:
            server.close()
        for writer in list(self.writers):
            writer.close()
        self.writers.clear()
        for server in self.servers:
            await server.wait_closed()


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake = FakeMlgw()
        await self.fake.start()
        open_connection = gateway_module.telnetlib3.open_connection
        cli_port = self.fake.ports[1]
        patches = [
            # the ML CLI is on port 23 of the gateway: send it to the fake's port
            patch.object(
                gateway_module.telnetlib3,
                "open_connection",
                lambda host, *a, **k: open_connection(host, cli_port, **k),
            ),
            patch.object(gateway_module, "RETRY_DELAY_MIN", 0.2),
            patch.object(gateway_module, "RETRY_DELAY_MAX", 0.4),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.config_dir = tempfile.TemporaryDirectory()
        self.hass = HomeAssistant(self.config_dir.name)
        await self.hass.async_start()
        self.gateway = await gateway_module.create_mlgw_gateway(
            self.hass,
            "127.0.0.1",
            "admin",
            "password",
            {"port": self.fake.ports[0], "zones": []},
            True,
        )
        self.assertIsNotNone(self.gateway)

    async def asyncTearDown(self):
        self.gateway.stopped.set()
        await self.fake.stop()
        await self.hass.async_stop(force=True)
        self.config_dir.cleanup()

    async def wait_for_reconnect(self, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if (
                self.fake.connects == {"mlgw": 2, "cli": 2}
                and self.gateway.connectedMLGW
                and self.gateway.connectedML
            ):
                return True
            await asyncio.sleep(0.1)
        return False

    async def test_reconnects_after_a_restart(self):
        await self.fake.stop()
        await asyncio.sleep(0.5)
        await self.fake.start()
        self.assertTrue(await self.wait_for_reconnect(5), self.fake.connects)

    async def test_keeps_trying_during_a_longer_outage(self):
        await self.fake.stop()
        await asyncio.sleep(3)  # several attempts fail meanwhile
        self.assertFalse(self.gateway.connectedMLGW)
        self.assertFalse(self.gateway.connectedML)
        await self.fake.start()
        self.assertTrue(await self.wait_for_reconnect(5), self.fake.connects)


if __name__ == "__main__":
    unittest.main()
