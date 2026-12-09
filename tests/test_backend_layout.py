import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BackendLayoutTest(unittest.TestCase):
    def test_cli_and_rollback_after_plugin_checkout_is_removed(self):
        with tempfile.TemporaryDirectory(prefix="display layout ") as temporary:
            base = Path(temporary)
            checkout = base / "plugin checkout"
            checkout.mkdir()
            shutil.copy2(ROOT / "display_manager.py", checkout)
            shutil.copytree(ROOT / "backend", checkout / "backend")
            fake_niri = base / "niri"
            fake_niri.write_text(
                '#!/bin/sh\n[ "$*" = "msg -j outputs" ] || exit 1\nprintf "{}\\n"\n'
            )
            fake_niri.chmod(0o700)
            env = {**os.environ, "XDG_RUNTIME_DIR": temporary,
                   "NIRI_SOCKET": str(base / "test socket"), "PATH": f"{base}:/usr/bin:/bin"}
            for name in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "PYTHONPATH"):
                env.pop(name, None)

            view = subprocess.check_output(
                [sys.executable, str(checkout / "display_manager.py"), "view"],
                env=env, cwd=base, text=True, timeout=10,
            )
            self.assertEqual(json.loads(view)["status"], "ready")

            stage = """
from backend.display_manager import Session
session = Session()
session.record({"id": "test", "before": {}, "identities": {}})
print(session.stage_rollback())
"""
            entry = Path(subprocess.check_output(
                [sys.executable, "-c", stage], env=env, cwd=checkout, text=True, timeout=10,
            ).strip())
            shutil.rmtree(checkout)
            rolled_back = subprocess.check_output(
                [sys.executable, str(entry), "timeout", "test"],
                env=env, cwd=base, text=True, timeout=10,
            )
            self.assertIsNone(json.loads(rolled_back))
            self.assertFalse((entry.parent.parent / "pending.json").exists())
            self.assertEqual(
                json.loads((entry.parent.parent / "status.json").read_text())["status"],
                "restored",
            )
