"""Sources the gateway publishes without their status ID."""

import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import MagicMock

from homeassistant.components.media_player import MediaPlayerEntityFeature

# Load the platform without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_missing_status_id_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "mlgw")]
sys.modules[PACKAGE] = package
media_player = importlib.import_module(f"{PACKAGE}.media_player")


def source(name, status_id, *cmds, fmt="F0"):
    return {
        "name": name,
        "statusID": status_id,
        "selectID": cmds[0],
        "format": fmt,
        "destination": 1,
        "secondary": 0,
        "link": 0,
        "selectCmds": [{"cmd": c, "format": fmt, "unit": 0} for c in cmds],
    }


class MissingStatusIdTests(unittest.TestCase):
    def test_status_id_follows_from_the_source_key(self):
        n_music = source("N. MUSIC", 0, 148)  # as published by firmware 2.24b
        self.assertEqual(media_player.with_status_id(n_music)["statusID"], 0x7A)
        self.assertEqual(n_music["statusID"], 0, "the gateway's configuration is not changed")
        no_commands = {**n_music, "selectCmds": None}
        self.assertEqual(media_player.with_status_id(no_commands)["statusID"], 0x7A)

    def test_sources_left_alone(self):
        for case, info in (
            ("has a status ID", source("CD", 0x8D, 146)),
            ("command sequence (N.MUSIC A.AUX)", source("PHONO", 0, 148, 4)),
            ("JOIN is not a bus source", source("Join", 0, 151)),
            ("BeoRemote One source", source("DVD", 0, 206, fmt="F20")),
            ("BeoRemote One source on a Beo4 key", source("TV", 0, 128, fmt="F20")),
            ("no select command", {"name": "X", "statusID": None, "selectID": None, "selectCmds": []}),
        ):
            with self.subTest(case):
                self.assertIs(media_player.with_status_id(info), info)

    def test_bus_reports_reach_the_source(self):
        gateway = MagicMock()
        gateway._use_mllog = False
        gateway._connectedML = False
        gateway.default_source = None
        sources = [source("CD", 0x8D, 146), source("N. MUSIC", 0, 148)]
        speaker = media_player.BeoSpeaker(
            1, "Room", 1, "Room", gateway, [s["name"] for s in sources], sources
        )
        speaker.schedule_update_ha_state = MagicMock()
        speaker.set_source(0x7A)
        self.assertEqual(speaker.source, "N. MUSIC")
        speaker._playing = False
        speaker.set_source_info(0x7A, 0)  # the source reports that it plays
        self.assertTrue(speaker._playing)
        self.assertIsNone(speaker.media_title, 'N.MUSIC reports track 0: no "Track 0" title')
        self.assertTrue(speaker.supported_features & MediaPlayerEntityFeature.PAUSE)


if __name__ == "__main__":
    unittest.main()
