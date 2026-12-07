"""The TCP connection to the gateway's MLGW protocol port (normally 9000).

This module has no Home Assistant imports, so that it can be tested against a plain socket.

A telegram on this port is framed as described in the MLGW Protocol specification:

    byte 0   0x01, start of header
    byte 1   message type
    byte 2   length of the payload, 0-255
    byte 3   spare, 0x00
    byte 4.. the payload

TCP is a byte stream: one read can return several telegrams, or part of one. The reader
here takes telegrams off the stream one at a time by their length, whatever the reads
return.
"""

import asyncio
from collections.abc import Callable
import logging

_LOGGER = logging.getLogger(__name__)

SOH = 0x01
HEADER_LEN = 4
MSG_PING = 0x36

# Seconds without anything from the gateway before it is pinged.
PING_INTERVAL = 600
# Seconds the gateway gets to answer a ping, or to finish a telegram it has started.
RESPONSE_TIMEOUT = 30
CONNECT_TIMEOUT = 10
# Seconds to wait before each attempt to connect again; the last one repeats.
RECONNECT_DELAYS = (5, 10, 30, 60)


def encode_telegram(msg_type: int, payload=b"") -> bytes:
    """Frame a payload as a telegram."""
    payload = bytes(payload)
    if len(payload) > 0xFF:
        raise ValueError("MLGW payload is longer than 255 bytes")
    return bytes((SOH, msg_type, len(payload), 0x00)) + payload


async def read_telegram(reader: asyncio.StreamReader, timeout: float | None) -> bytes:
    """Read one whole telegram, header included.

    Waits up to `timeout` seconds for the telegram to start (None: forever) and raises
    TimeoutError if none does. Bytes that cannot start a telegram are skipped.
    Raises asyncio.IncompleteReadError when the gateway closes the connection.
    """
    skipped = 0
    while True:
        async with asyncio.timeout(timeout):
            first = await reader.readexactly(1)
        if first[0] == SOH:
            break
        skipped += 1
    if skipped:
        _LOGGER.warning("MLGW: skipped %d bytes that were not a telegram", skipped)
    # A telegram that has started is sent in one go, so the rest follows at once.
    try:
        async with asyncio.timeout(RESPONSE_TIMEOUT):
            rest = await reader.readexactly(HEADER_LEN - 1)
            payload = await reader.readexactly(rest[1])
    except TimeoutError:
        raise ConnectionError("the gateway did not finish a telegram") from None
    return first + rest + payload


class MlgwConnection:
    """Keeps a connection to the gateway open and hands over what arrives on it.

    Everything here runs on the event loop; `send` must be called from it.

    on_telegram: called with each telegram received, header included.
    on_connected: called each time a connection has been made.
    """

    def __init__(
        self,
        host: str,
        port: int,
        on_telegram: Callable[[bytes], None],
        on_connected: Callable[[], None] | None = None,
        *,
        ping_interval: float = PING_INTERVAL,
        response_timeout: float = RESPONSE_TIMEOUT,
        reconnect_delays: tuple[float, ...] = RECONNECT_DELAYS,
    ) -> None:
        self._host = host
        self._port = port
        self._on_telegram = on_telegram
        self._on_connected = on_connected
        self._ping_interval = ping_interval
        self._response_timeout = response_timeout
        self._reconnect_delays = reconnect_delays
        self._writer: asyncio.StreamWriter | None = None
        self._stopping = False

    @property
    def connected(self) -> bool:
        """True while there is a connection to the gateway."""
        return self._writer is not None

    def send(self, msg_type: int, payload=b"") -> bool:
        """Send a telegram. Returns False if there is no connection to send it on."""
        if self._writer is None:
            return False
        self._writer.write(encode_telegram(msg_type, payload))
        return True

    def stop(self) -> None:
        """Close the connection and make `run` return."""
        self._stopping = True
        self._close()

    async def run(self) -> None:
        """Connect, listen, and connect again when the connection is lost, until stopped."""
        failures = 0
        while not self._stopping:
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    reader, self._writer = await asyncio.open_connection(
                        self._host, self._port
                    )
            except OSError as ex:  # includes TimeoutError
                _LOGGER.log(
                    logging.WARNING if failures == 0 else logging.DEBUG,
                    "MLGW: cannot connect to %s port %s: %s",
                    self._host,
                    self._port,
                    str(ex) or type(ex).__name__,
                )
            else:
                if self._stopping:
                    # stop() was called while the connection was being made.
                    self._close()
                    break
                _LOGGER.debug("MLGW: connected to %s port %s", self._host, self._port)
                failures = 0
                try:
                    if self._on_connected is not None:
                        self._on_connected()
                    await self._listen(reader)
                except (OSError, asyncio.IncompleteReadError) as ex:
                    if not self._stopping:
                        _LOGGER.warning(
                            "MLGW: connection to %s lost: %s",
                            self._host,
                            str(ex) or type(ex).__name__,
                        )
                finally:
                    self._close()
            if self._stopping:
                break
            delay = self._reconnect_delays[
                min(failures, len(self._reconnect_delays) - 1)
            ]
            failures += 1
            await asyncio.sleep(delay)

    async def _listen(self, reader: asyncio.StreamReader) -> None:
        """Hand over telegrams as they arrive, and ping the gateway when it is silent."""
        awaiting_pong = False
        while True:
            try:
                telegram = await read_telegram(
                    reader,
                    self._response_timeout if awaiting_pong else self._ping_interval,
                )
            except TimeoutError:
                if awaiting_pong:
                    raise TimeoutError("no answer to ping") from None
                self.send(MSG_PING)
                awaiting_pong = True
                continue
            awaiting_pong = False
            try:
                self._on_telegram(telegram)
            except Exception:  # noqa: BLE001 - a bad telegram must not end the connection
                _LOGGER.exception("MLGW: error handling telegram %s", telegram.hex(" "))

    def _close(self) -> None:
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
