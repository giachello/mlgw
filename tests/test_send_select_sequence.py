"""Sources that the gateway publishes with a sequence of select commands are sent in full."""

import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import MagicMock, call, patch

# Load the platform without integration __init__ and its unrelated dependencies.
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_mlgw_send_select_sequence_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "mlgw")]
sys.modules[PACKAGE] = package
media_player = importlib.import_module(f"{PACKAGE}.media_player")

MLN = 5

# As published in mlgwpservices.json by a gateway on firmware 2.24b. "PHONO" is the source the
# gateway's Programming > Sources page offers as "N.MUSIC A.AUX" (148+4).
SOURCES = [
    {
        "destination": 1, "format": "F0", "link": 0, "name": "N. MUSIC", "secondary": 0,
        "selectCmds": [{"cmd": 148, "format": "F0", "unit": 0}],
        "selectID": 148, "statusID": 0, "uiType": "9.0",
    },
    {
        "destination": 1, "format": "F0", "link": 0, "name": "PHONO", "secondary": 0,
        "selectCmds": [{"cmd": 148, "format": "F0", "unit": 0}, {"cmd": 4, "format": "F0", "unit": 0}],
        "selectID": 148, "selectSEQ": [148, 4], "statusID": 0, "uiType": "0.0",
    },
    {
        "destination": 0, "format": "F0", "link": 0, "name": "Odd", "secondary": 0,
        "selectCmds": [
            {"cmd": 141, "format": "F0", "unit": 0},
            {"format": "F0", "unit": 0},
            {"cmd": 7, "format": "F20", "unit": 0},
            {"cmd": 3, "unit": 0},
        ],
        "selectID": 141, "statusID": 0, "uiType": "0.0",
    },
]  # fmt: skip


def make_speaker():
    gateway = MagicMock()
    gateway._use_mllog = False
    gateway._connectedML = False
    gateway.default_source = None
    speaker = media_player.BeoSpeaker(
        MLN, "Office", 2, "Office", gateway, [s["name"] for s in SOURCES], SOURCES
    )
    speaker.schedule_update_ha_state = MagicMock()
    return speaker, gateway


class SendSelectSequenceTests(unittest.TestCase):
    def setUp(self):
        sleeper = patch("time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def test_all_commands_of_a_sequence_are_sent_in_order(self):
        speaker, gateway = make_speaker()
        speaker.select_source("PHONO")
        self.assertEqual(
            gateway.mock_calls,
            [
                call.mlgw_send_beo4_select_source(MLN, 1, 148, 0, 0),
                call.mlgw_send_beo4_cmd(MLN, 1, 4, 0, 0),
            ],
        )
        self.sleep.assert_called_once_with(0.3)

    def test_a_single_command_source_is_sent_as_before(self):
        speaker, gateway = make_speaker()
        speaker.select_source("N. MUSIC")
        self.assertEqual(
            gateway.mock_calls, [call.mlgw_send_beo4_select_source(MLN, 1, 148, 0, 0)]
        )
        self.sleep.assert_not_called()

    def test_entries_that_are_not_a_beo4_command_are_skipped(self):
        speaker, gateway = make_speaker()
        speaker.select_source("Odd")
        self.assertEqual(
            gateway.mock_calls,
            [
                call.mlgw_send_beo4_select_source(MLN, 0, 141, 0, 0),
                call.mlgw_send_beo4_cmd(MLN, 0, 3, 0, 0),
            ],
        )


if __name__ == "__main__":
    unittest.main()
