import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mirror import Mirror


ENABLED = {"logical": {"x": 0, "y": 0}}
OUTPUTS = {"eDP-1": ENABLED, "HDMI-A-1": ENABLED}


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls = []
        self.active = False
        self.target = "eDP-1"
        self.title = None
        self.mirror = Mirror(Path(self.temp.name), self.run_command)

    def run_command(self, *args):
        self.calls.append(args)
        if args[0] == "systemd-run":
            self.active = True
            self.title = args[args.index("--title") + 1]
        elif args[0] == "systemctl":
            if args[2] == "stop":
                self.active = False
            elif self.active:
                return "active\n"
            else:
                raise ValueError("inactive")
        elif args == ("niri", "msg", "-j", "windows"):
            return json.dumps([{"id": 1, "title": "Other window", "workspace_id": 7},
                               {"id": 42, "title": self.title, "workspace_id": 7}])
        elif args == ("niri", "msg", "-j", "workspaces"):
            return json.dumps([{"id": 7, "output": self.target}])
        elif args[:4] == ("niri", "msg", "action", "move-window-to-monitor"):
            self.target = args[-1]

    def start(self):
        with patch("mirror.find_mirror", return_value="/test/wl-mirror"), patch.dict(
            "os.environ", {"WAYLAND_DISPLAY": "wayland-test", "XDG_RUNTIME_DIR": self.temp.name},
        ):
            self.mirror.start("eDP-1", "HDMI-A-1", OUTPUTS)

    def test_starts_fitted_fullscreen_on_target_and_can_stop(self):
        self.start()
        launch = next(args for args in self.calls if args[0] == "systemd-run")
        self.assertIn("--setenv=WAYLAND_DISPLAY=wayland-test", launch)
        self.assertIn("--scaling", launch)
        self.assertEqual(launch[launch.index("--scaling") + 1], "fit")
        self.assertEqual(launch[launch.index("--fullscreen-output") + 1], "HDMI-A-1")
        self.assertEqual(launch[-1], "eDP-1")
        self.assertIn(("niri", "msg", "action", "move-window-to-monitor", "--id", "42", "HDMI-A-1"), self.calls)
        self.assertEqual(self.mirror.view(OUTPUTS)["status"], "running")
        self.mirror.stop(self.mirror.state())
        self.assertFalse(self.active)
        self.assertEqual(self.mirror.view(OUTPUTS)["status"], "idle")

    def test_stops_only_managed_unit_if_target_turns_off(self):
        self.start()
        unit = self.mirror.state()["unit"]
        self.assertEqual(self.mirror.view({"eDP-1": ENABLED, "HDMI-A-1": {"logical": None}})["status"], "disconnected")
        self.assertEqual(self.calls[-1], ("systemctl", "--user", "stop", unit))

    def test_failed_placement_stops_the_transient_process(self):
        with patch("mirror.time.monotonic", side_effect=[0, 4]):
            with self.assertRaisesRegex(ValueError, "did not open on the selected target"):
                self.start()
        self.assertFalse(self.active)
        self.assertEqual(self.mirror.state()["status"], "idle")

    def test_closed_window_updates_status(self):
        self.start()
        self.active = False
        self.assertEqual(self.mirror.view(OUTPUTS)["status"], "ended")

    def test_invalid_or_unavailable_mirror_does_not_start(self):
        with self.assertRaisesRegex(ValueError, "different enabled displays"):
            self.mirror.start("eDP-1", "eDP-1", OUTPUTS)
        with self.assertRaisesRegex(ValueError, "different enabled displays"):
            self.mirror.start("eDP-1", "HDMI-A-1", {"eDP-1": ENABLED})
        with patch("mirror.find_mirror", return_value=None):
            with self.assertRaisesRegex(ValueError, "not installed"):
                self.mirror.start("eDP-1", "HDMI-A-1", OUTPUTS)
            self.assertFalse(self.mirror.view(OUTPUTS)["available"])
        self.assertEqual(self.calls, [])
