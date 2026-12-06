"""A bus source ID that is not in the source table must not break the listener."""

import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import MagicMock

# Load the platform without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_unknown_source_tests"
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
    },
    {
        # a manually configured name without a Beo4 command
        "name": "MYSTERY",
        "statusID": None,
        "selectID": None,
        "format": "F0",
        "destination": 1,
        "secondary": 0,
        "link": 0,
        "selectCmds": [{"cmd": None, "format": "F0"}],
    },
]


def make_speaker():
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
        4, "Kitchen", 1, "Kitchen", gateway, [s["name"] for s in SOURCES], SOURCES
    )
    speaker.schedule_update_ha_state = MagicMock()
    speaker.set_ml("0x4")
    return speaker, listeners[0]


class UnknownSourceTests(unittest.TestCase):
    def test_status_id_to_select_id(self):
        self.assertEqual(media_player.statusID_to_selectID(0x8D), 0x92)
        self.assertIsNone(media_player.statusID_to_selectID(0x8E))

    def test_goto_source_with_unknown_id_is_handled(self):
        speaker, listener = make_speaker()
        speaker.set_source(0x8D)
        event = MagicMock()
        event.data = {
            "from_device": "0x4",
            "to_device": "AUDIO_MASTER",
            "payload_type": "GOTO_SOURCE",
            "payload": {
                "source": "UNKNOWN (type=0x8e)",
                "sourceID": 0x8E,
                "channel_track": 0,
            },
        }
        listener(event)  # raised AttributeError before
        self.assertEqual(speaker.source, "CD")

    def test_unknown_id_does_not_select_a_source_without_command(self):
        speaker, _ = make_speaker()
        speaker.set_source(0x8E)
        self.assertIsNone(speaker.source)


if __name__ == "__main__":
    unittest.main()
