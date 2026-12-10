"""Learning each device's ML address from the gateway's Light Timeout telegrams."""

import asyncio
import importlib
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from homeassistant.core import HomeAssistant

# Load the platform without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_ml_address_learning_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "mlgw")]
sys.modules[PACKAGE] = package
media_player = importlib.import_module(f"{PACKAGE}.media_player")

# MLN -> ML address of the devices on the bus
ADDRESSES = {1: "0xc0", 2: "0x04", 3: "0x03", 4: "0x02", 5: "0x27", 6: "0x2a"}

CONFIGURATION = {
    "zones": [
        {
            "number": mln,
            "name": f"Zone {mln}",
            "products": [{"MLN": mln, "name": f"Room {mln}", "sources": []}],
        }
        for mln in ADDRESSES
    ]
}

TIMEOUT = 0.2  # ML_ID_DEVICE_TIMEOUT during the tests


class FakeGateway:
    """Answers each Light Timeout like the gateway's ML CLI connection does."""

    connectedMLGW = True
    connectedML = True
    use_mllog = True
    _connectedML = False
    _use_mllog = True
    default_source = None

    def __init__(self, hass, delays):
        self._hass = hass
        self._delays = delays  # mln -> delays (s) of the answers to one command
        self.devices = None

    def set_devices(self, devices):
        self.devices = devices

    def mlgw_send_beo4_cmd(self, mln, dest, cmd, sec_source=0x00, link=0x00):
        telegram = {
            "from_device": "MLGW",
            "to_device": ADDRESSES[mln],
            "payload_type": "MLGW_REMOTE_BEO4",
            "payload": {"command": "Light Timeout"},
        }
        for delay in self._delays(mln):
            # gateway.ml_listen hands each telegram to hass.add_job
            self._hass.loop.call_later(
                delay,
                self._hass.add_job,
                self._hass.bus.async_fire,
                media_player.MLGW_EVENT_ML_TELEGRAM,
                dict(telegram),
            )


class MlAddressLearningTests(unittest.IsolatedAsyncioTestCase):
    async def learn(self, delays):
        with tempfile.TemporaryDirectory() as config_dir:
            hass = HomeAssistant(config_dir)
            await hass.async_start()
            try:
                gateway = FakeGateway(hass, delays)
                with patch.object(media_player, "ML_ID_DEVICE_TIMEOUT", TIMEOUT):
                    await media_player.async_create_devices(
                        CONFIGURATION, gateway, lambda entities: None
                    )
                await asyncio.sleep(2 * TIMEOUT)  # late answers must change nothing
                await hass.async_block_till_done()
                return {device.mln: device._ml for device in gateway.devices}
            finally:
                await hass.async_stop(force=True)

    async def test_answers_in_quick_succession(self):
        self.assertEqual(await self.learn(lambda mln: [0.001]), ADDRESSES)

    async def test_duplicate_answer(self):
        def delays(mln):
            return [0.005, 0.010] if mln == 2 else [0.005]

        for _ in range(10):  # the duplicate races the next device's answer
            self.assertEqual(await self.learn(delays), ADDRESSES)

    async def test_device_that_does_not_answer(self):
        learned = await self.learn(lambda mln: [] if mln == 3 else [0.005])
        self.assertEqual(learned, {**ADDRESSES, **dict.fromkeys((3, 4, 5, 6))})

    async def test_slow_answer_within_timeout(self):
        learned = await self.learn(
            lambda mln: [0.75 * TIMEOUT] if mln == 3 else [0.005]
        )
        self.assertEqual(learned, ADDRESSES)

    async def test_late_answer_cannot_be_assigned_to_the_next_device(self):
        def delays(mln):
            if mln == 3:
                return [1.5 * TIMEOUT]
            if mln == 4:
                return [0.75 * TIMEOUT]
            return [0.005]

        learned = await self.learn(delays)
        self.assertEqual(learned, {**ADDRESSES, **dict.fromkeys((3, 4, 5, 6))})


if __name__ == "__main__":
    unittest.main()
