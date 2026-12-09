"""Labwc output discovery and opt-in, session-only wlr-output-management."""
import json
import os
from pathlib import Path
import re
import stat
import time

from .interface import MirrorMode
from .process import command
from .state import geometry, identity, matches, mode_value, snapshot, validate_layout
from .wlr_randr import arguments, normalize


POLL_SECONDS = 5


def labwc_session():
    desktop = {part.lower() for part in re.split("[:;]", os.environ.get("XDG_CURRENT_DESKTOP", "")) if part}
    pid = os.environ.get("LABWC_PID", "")
    if not (pid.isascii() and pid.isdigit() and 0 < int(pid) < 2**31):
        return None
    if desktop - {"labwc", "wlroots"} and "labwc" not in desktop:
        return None
    runtime, display = os.environ.get("XDG_RUNTIME_DIR"), os.environ.get("WAYLAND_DISPLAY")
    if (not runtime or not Path(runtime).is_absolute() or not display
            or Path(display).name != display or display in (".", "..") or os.environ.get("WAYLAND_SOCKET")):
        return None
    return Path(runtime) / display, pid


def kanshi_running():
    # Conservative: another instance owned by the user may already own the outputs.
    # Read only process names for this UID; never stop another manager.
    uid = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isascii() or not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid == uid and (entry / "comm").read_text().strip() == "kanshi":
                return True
        except (OSError, UnicodeError):
            continue
    return False


class LabwcReader:
    id = "labwc"
    can_edit = False
    profile_file = None
    mirror_mode: MirrorMode = "none"

    def __init__(self, socket, pid):
        self.socket = socket
        self.session_key = f"labwc:{socket}:{pid}"

    def outputs(self):
        return normalize(json.loads(command("wlr-randr", "--json")))

    def events(self):
        previous = None
        while True:
            inventory = self.outputs()
            if inventory != previous:
                print("outputs", flush=True)
                previous = inventory
            time.sleep(POLL_SECONDS)

    def mirror_view(self, detected):
        return {"status": "idle", "available": False, "targets": []}


class LabwcBackend(LabwcReader):
    can_edit = True
    can_edit_vrr = False
    persistent = False
    profile_file = "profiles-labwc.json"
    timer_env = ("LABWC_PID", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP",
                 "NOCTALIA_LABWC_EDIT", "PATH")

    def __init__(self, socket, pid):
        super().__init__(socket, pid)
        device, inode = self.socket_identity()
        # A user timer from an old compositor must not operate on a replacement socket.
        self.session_key += f":{device}:{inode}"

    def bind_runtime(self, path):
        pass

    def check_ready(self):
        pass

    def socket_identity(self):
        info = self.socket.stat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("The Labwc session socket is not owned by this user")
        return info.st_dev, info.st_ino

    def prepare_layout(self, desired, group, before, edits):
        if group:
            raise ValueError("Display duplication is unavailable on Labwc")
        for name, edit in edits.items():
            state = desired[name]
            if "vrr" in edit:
                raise ValueError("VRR edits are not available for Labwc")
            if state["enabled"]:
                if not .25 <= state["scale"] <= 10:
                    raise ValueError("Labwc scale must be between 0.25 and 10")
                state["scale"] = round(state["scale"] * 256) / 256
                mode = state["mode"]
                geometry(state, {mode: tuple(map(int, mode.split("@")[0].split("x")))})
        validate_layout(desired)

    def changed(self, before, desired):
        return [name for name, state in desired.items() if not matches({name: state}, before)]

    def validate_targets(self, detected, changes):
        for name, state in changes.items():
            output = detected[name]
            if output["enabled"] and output["current_mode"] is None:
                raise ValueError(f"Cannot safely restore the unreported current mode of {name}")
            if state["enabled"]:
                modes = {mode_value(mode) for mode in output["modes"] if mode["refresh_rate"] > 0}
                if state["mode"] not in modes or "transform" not in state:
                    raise ValueError(f"Cannot safely apply that mode or transform to {name}")

    def stage_config(self, changes, persisted, detected):
        if kanshi_running():
            raise ValueError("Kanshi is running. Pause it before editing Labwc display settings.")
        self.validate_targets(detected, changes)
        self.preview_ids = {name: identity(output) for name, output in detected.items()}
        self.preview_socket = self.socket_identity()
        return [], {"labwcSocket": ":".join(map(str, self.preview_socket))}

    def apply(self, wanted, current, touched, *, best_effort=False):
        if not touched:
            return []
        if kanshi_running():
            raise ValueError("Kanshi is managing the displays; Labwc changes were not applied")
        socket = self.socket_identity()
        if not best_effort and getattr(self, "preview_socket", socket) != socket:
            raise ValueError("The Labwc session changed during preview")
        detected = self.outputs()
        actual = snapshot(detected)
        ids = {name: identity(output) for name, output in detected.items()}
        if (set(actual) != set(current) or not matches(current, actual)
                or (not best_effort and getattr(self, "preview_ids", ids) != ids)):
            raise ValueError("Labwc displays changed before applying the layout")
        changes = {name: wanted[name] for name in touched}
        self.validate_targets(detected, changes)
        validate_layout({**actual, **wanted})
        argv = arguments(wanted, touched)
        command("wlr-randr", "--dryrun", *argv)
        fresh = self.outputs()
        if (socket != self.socket_identity() or {name: identity(output) for name, output in fresh.items()} != ids
                or not matches(actual, snapshot(fresh)) or kanshi_running()):
            raise ValueError("Labwc display state changed after the dry run")
        command("wlr-randr", *argv)
        return []

    def config_matches(self, files):
        return (files == {"labwcSocket": ":".join(map(str, self.socket_identity()))}
                and not kanshi_running())

    def persist(self, pending, record):
        if not self.config_matches(pending["files"]):
            raise ValueError("The Labwc session or output manager changed; the plugin did not keep the layout")
        return {name: pending["desired"][name] for name in pending["changed"]}

    def after_restore_files(self, pending):
        pass

    def adjust_restore(self, wanted, pending):
        pass

    def duplication(self, detected):
        return None

    def check_group(self, group, enabled):
        if group:
            raise ValueError("Display duplication is unavailable on Labwc")
        return None

    def apply_window_mirror(self, group, detected):
        raise ValueError("Display duplication is unavailable on Labwc")

    def stop_window_mirror(self):
        raise ValueError("Display duplication is unavailable on Labwc")
