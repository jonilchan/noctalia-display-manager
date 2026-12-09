"""Run one fullscreen output mirror per display manager session."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from config_editor import atomic, read


def find_mirror():
    binary = shutil.which("wl-mirror")
    if binary:
        return binary
    fallback = Path.home() / ".local/bin/wl-mirror"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def enabled(detected, name):
    return name in detected and detected[name].get("logical") is not None


class Mirror:
    def __init__(self, session_path, command):
        self.state_path = session_path / "mirror.json"
        self.command = command

    def state(self):
        return json.loads(read(self.state_path)) if self.state_path.exists() else {"status": "idle"}

    def save(self, state):
        atomic(self.state_path, json.dumps(state))

    def running(self, unit):
        try:
            return self.command("systemctl", "--user", "is-active", unit).strip() == "active"
        except ValueError:
            return False

    def stop(self, state, status="idle"):
        if state.get("unit") and self.running(state["unit"]):
            self.command("systemctl", "--user", "stop", state["unit"])
        self.save({"status": status})

    def view(self, detected):
        state = self.state()
        unit = state.get("unit")
        if unit and not all(enabled(detected, state[key]) for key in ("source", "target")):
            self.stop(state, "disconnected")
            state = self.state()
        elif unit and not self.running(unit):
            state = {"status": "ended"}
            self.save(state)
        return {key: value for key, value in state.items() if key != "unit"} | {"available": find_mirror() is not None}

    def window_location(self, title):
        windows = json.loads(self.command("niri", "msg", "-j", "windows"))
        window = next((item for item in windows if item.get("title") == title), None)
        if not window:
            return None, None
        workspaces = json.loads(self.command("niri", "msg", "-j", "workspaces"))
        output = next((item.get("output") for item in workspaces if item["id"] == window.get("workspace_id")), None)
        return window["id"], output

    def start(self, source, target, detected):
        if source == target or not all(enabled(detected, name) for name in (source, target)):
            raise ValueError("Select two different enabled displays")
        if self.view(detected)["status"] == "running":
            raise ValueError("Stop the current mirror first")
        binary = find_mirror()
        if not binary:
            raise ValueError("wl-mirror is not installed")
        wayland_display = os.environ.get("WAYLAND_DISPLAY")
        if not wayland_display:
            raise ValueError("No Wayland display is available to wl-mirror")

        token = uuid.uuid4().hex
        unit = f"noctalia-display-mirror-{token}.service"
        title = f"Noctalia Display Manager Mirror {token}"
        state = {"status": "running", "source": source, "target": target, "unit": unit}
        self.save(state)
        try:
            self.command(
                "systemd-run", "--user", "--quiet", "--collect", f"--unit={unit}",
                "--property=Type=exec", "--property=TimeoutStopSec=3s",
                f"--setenv=WAYLAND_DISPLAY={wayland_display}",
                f"--setenv=XDG_RUNTIME_DIR={os.environ['XDG_RUNTIME_DIR']}",
                binary, "--scaling", "fit", "--fullscreen-output", target, "--title", title, source,
            )
            deadline = time.monotonic() + 3
            moved = False
            while time.monotonic() < deadline and self.running(unit):
                window_id, output = self.window_location(title)
                if output == target:
                    return
                if window_id is not None and output and not moved:
                    self.command("niri", "msg", "action", "move-window-to-monitor", "--id", str(window_id), target)
                    moved = True
                time.sleep(.10)
            raise ValueError("wl-mirror did not open on the selected target display")
        except (OSError, ValueError, subprocess.SubprocessError):
            self.stop(state)
            raise
