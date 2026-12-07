"""The MLGW protocol connection: framing, keepalive and reconnecting."""

import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest

# connection.py has no Home Assistant imports: load it on its own.
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "_mlgw_connection_tests", ROOT / "custom_components" / "mlgw" / "connection.py"
)
connection = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = connection
_spec.loader.exec_module(connection)

SOURCE_STATUS = bytes.fromhex("01 02 08 00 01 6f 00 00 00 03 02 00")
PICT_SOUND = bytes.fromhex("01 03 0a 00 01 00 02 20 00 00 00 00 00 01")
PONG = bytes.fromhex("01 37 00 00")
PING = bytes.fromhex("01 36 00 00")


class FakeGateway:
    """A TCP server standing in for the gateway."""

    def __init__(self):
        self.received = bytearray()
        self.connections = 0
        self.writer = None
        self.connected = asyncio.Event()
        self.answer_ping = True

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def _serve(self, reader, writer):
        self.connections += 1
        self.writer = writer
        self.connected.set()
        while data := await reader.read(1024):
            self.received += data
            if self.answer_ping and data == PING:
                writer.write(PONG)

    async def send(self, data):
        self.writer.write(data)
        await self.writer.drain()

    async def drop(self):
        self.connected.clear()
        self.writer.close()

    async def stop(self):
        if self.writer is not None:
            self.writer.close()
        self.server.close()
        await self.server.wait_closed()


class ConnectionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.gateway = FakeGateway()
        self.port = await self.gateway.start()
        self.telegrams = []
        self.connects = 0
        self.conn = None
        self.task = None

    async def asyncTearDown(self):
        if self.conn is not None:
            self.conn.stop()
            await asyncio.wait_for(self.task, 2)
        await self.gateway.stop()

    async def connect(self, **kwargs):
        def on_connected():
            self.connects += 1

        kwargs.setdefault("reconnect_delays", (0.05,))
        self.conn = connection.MlgwConnection(
            "127.0.0.1", self.port, self.telegrams.append, on_connected, **kwargs
        )
        self.task = asyncio.create_task(self.conn.run())
        await asyncio.wait_for(self.gateway.connected.wait(), 2)

    async def until(self, condition):
        async with asyncio.timeout(2):
            while not condition():
                await asyncio.sleep(0.01)

    async def test_two_telegrams_in_one_read_are_both_delivered(self):
        await self.connect()
        await self.gateway.send(SOURCE_STATUS + PICT_SOUND)
        await self.until(lambda: len(self.telegrams) == 2)
        self.assertEqual(self.telegrams, [SOURCE_STATUS, PICT_SOUND])

    async def test_a_telegram_split_over_reads_is_delivered_whole(self):
        await self.connect()
        for cut in (1, 3, 4, 7):
            self.telegrams.clear()
            await self.gateway.send(SOURCE_STATUS[:cut])
            await asyncio.sleep(0.05)
            self.assertEqual(self.telegrams, [])
            await self.gateway.send(SOURCE_STATUS[cut:])
            await self.until(lambda: len(self.telegrams) == 1)
            self.assertEqual(self.telegrams, [SOURCE_STATUS])

    async def test_a_telegram_without_payload(self):
        await self.connect()
        await self.gateway.send(PONG + SOURCE_STATUS)
        await self.until(lambda: len(self.telegrams) == 2)
        self.assertEqual(self.telegrams, [PONG, SOURCE_STATUS])

    async def test_bytes_before_a_telegram_are_skipped(self):
        await self.connect()
        with self.assertLogs(connection._LOGGER, "WARNING"):
            await self.gateway.send(b"\x00\xff" + SOURCE_STATUS)
            await self.until(lambda: len(self.telegrams) == 1)
        self.assertEqual(self.telegrams, [SOURCE_STATUS])

    async def test_send_frames_the_payload(self):
        await self.connect()
        self.assertTrue(self.conn.send(0x01, bytes((4, 1, 0x60, 0, 0))))
        await self.until(lambda: len(self.gateway.received) == 9)
        self.assertEqual(
            bytes(self.gateway.received), bytes.fromhex("01 01 05 00 04 01 60 00 00")
        )

    async def test_send_without_a_connection(self):
        conn = connection.MlgwConnection("127.0.0.1", self.port, self.telegrams.append)
        self.assertFalse(conn.connected)
        self.assertFalse(conn.send(0x36))

    async def test_a_handler_error_does_not_end_the_connection(self):
        def on_telegram(telegram):
            self.telegrams.append(telegram)
            if telegram == PICT_SOUND:
                raise IndexError("boom")

        self.conn = connection.MlgwConnection("127.0.0.1", self.port, on_telegram)
        self.task = asyncio.create_task(self.conn.run())
        await asyncio.wait_for(self.gateway.connected.wait(), 2)
        with self.assertLogs(connection._LOGGER, "ERROR"):
            await self.gateway.send(PICT_SOUND + SOURCE_STATUS)
            await self.until(lambda: len(self.telegrams) == 2)
        self.assertTrue(self.conn.connected)

    async def test_reconnects_when_the_gateway_closes_the_connection(self):
        await self.connect()
        await self.until(lambda: self.connects == 1)
        with self.assertLogs(connection._LOGGER, "WARNING"):
            await self.gateway.drop()
            await self.until(lambda: not self.conn.connected)
        await asyncio.wait_for(self.gateway.connected.wait(), 2)
        await self.until(lambda: self.connects == 2)
        await self.gateway.send(SOURCE_STATUS)
        await self.until(lambda: self.telegrams == [SOURCE_STATUS])

    async def test_keeps_trying_while_the_gateway_is_away(self):
        await self.gateway.stop()
        self.conn = connection.MlgwConnection(
            "127.0.0.1", self.port, self.telegrams.append, reconnect_delays=(0.02,)
        )
        with self.assertLogs(connection._LOGGER, "WARNING"):
            self.task = asyncio.create_task(self.conn.run())
            await asyncio.sleep(0.3)  # more than ten attempts
        self.assertFalse(self.task.done())
        self.gateway = FakeGateway()
        self.gateway.server = await asyncio.start_server(
            self.gateway._serve, "127.0.0.1", self.port
        )
        await asyncio.wait_for(self.gateway.connected.wait(), 2)
        await self.until(lambda: self.conn.connected)

    async def test_pings_a_silent_gateway_and_stays_connected(self):
        await self.connect(ping_interval=0.05, response_timeout=0.5)
        await self.until(lambda: bytes(self.gateway.received).count(PING) >= 2)
        self.assertEqual(self.gateway.connections, 1)
        self.assertEqual(self.telegrams[0], PONG)

    async def test_reconnects_when_a_ping_is_not_answered(self):
        self.gateway.answer_ping = False
        with self.assertLogs(connection._LOGGER, "WARNING"):
            await self.connect(ping_interval=0.05, response_timeout=0.05)
            await self.until(lambda: self.gateway.connections >= 2)

    async def test_stop_ends_run(self):
        await self.connect()
        self.conn.stop()
        await asyncio.wait_for(self.task, 2)
        self.assertFalse(self.conn.connected)
        self.conn = None


if __name__ == "__main__":
    unittest.main()
