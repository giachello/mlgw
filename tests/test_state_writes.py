"""State changes made by bus telegrams must be written to Home Assistant."""

import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import MagicMock

from homeassistant.const import STATE_OFF, STATE_PLAYING

# Load the platform without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_state_write_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "mlgw")]
sys.modules[PACKAGE] = package
media_player = importlib.import_module(f"{PACKAGE}.media_player")

SOURCES = [
    {
        "name": "CD",
        "statusID": 0x8D,
        "selectID": 0x92,
        "format": "F0",
        "destination": 1,
        "secondary": 0,
        "link": 0,
        "selectCmds": [{"cmd": 0x92, "format": "F0"}],
    }
]


def make_speaker(added=True):
    """A BeoSpeaker on ML node 0x4 and the listener it registered."""
    gateway = MagicMock()
    gateway._use_mllog = True
    gateway.default_source = None
    listeners = []

    def listen(_event_type, callback):
        listeners.append(callback)
        return lambda: None

    gateway._hass.bus.async_listen = listen
    speaker = media_player.BeoSpeaker(
        4, "Kitchen", 1, "Kitchen", gateway, ["CD"], SOURCES
    )
    speaker.schedule_update_ha_state = MagicMock()
    speaker.hass = object() if added else None
    speaker.set_ml("0x4")
    return speaker, listeners[0]


def telegram(**data):
    event = MagicMock()
    event.data = data
    return event


def writes(speaker):
    return speaker.schedule_update_ha_state.call_count


class StateWriteTests(unittest.TestCase):
    def playing_speaker(self):
        speaker, listener = make_speaker()
        speaker.set_state(STATE_PLAYING)
        speaker.set_source(0x8D)
        speaker.schedule_update_ha_state.reset_mock()
        return speaker, listener

    def test_release_from_the_device_is_written(self):
        speaker, listener = self.playing_speaker()
        listener(telegram(from_device="0x4", to_device="AUDIO_MASTER", payload_type="RELEASE", payload={}))
        self.assertEqual(speaker.state, STATE_OFF)
        self.assertEqual(writes(speaker), 1)

    def test_goto_source_for_a_source_the_entity_does_not_list_is_written(self):
        speaker, listener = make_speaker()
        listener(
            telegram(
                from_device="0x4",
                to_device="AUDIO_MASTER",
                payload_type="GOTO_SOURCE",
                payload={"source": "RADIO", "sourceID": 0x6F, "channel_track": 1},
            )
        )
        self.assertEqual(speaker.state, STATE_PLAYING)
        self.assertGreaterEqual(writes(speaker), 1)

    def test_beo4_stop_and_go_are_written(self):
        speaker, listener = self.playing_speaker()
        key = {"from_device": "0x4", "to_device": "AUDIO_MASTER", "payload_type": "BEO4_KEY"}
        listener(telegram(**key, payload={"sourceID": 0x8D, "command": "Stop"}))
        self.assertEqual(writes(speaker), 1)
        listener(telegram(**key, payload={"sourceID": 0x8D, "command": "Go / Play"}))
        self.assertEqual(writes(speaker), 2)

    def test_a_telegram_that_changes_nothing_is_not_written(self):
        speaker, listener = self.playing_speaker()
        listener(telegram(from_device="0x3", to_device="ALL", payload_type="CLOCK", payload={}))
        self.assertEqual(writes(speaker), 0)

    def test_set_state_from_the_gateway_is_written(self):
        speaker, _ = self.playing_speaker()
        speaker.set_state(STATE_OFF)
        self.assertEqual(writes(speaker), 1)

    def test_nothing_is_written_before_the_entity_is_added(self):
        speaker, listener = make_speaker(added=False)
        speaker.set_state(STATE_PLAYING)
        speaker.set_source(0x8D)
        speaker.set_source_info(0x8D, 3)
        listener(telegram(from_device="0x4", to_device="AUDIO_MASTER", payload_type="RELEASE", payload={}))
        self.assertEqual(writes(speaker), 0)


if __name__ == "__main__":
    unittest.main()
