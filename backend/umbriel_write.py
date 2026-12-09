"""Opt-in Umbriel editing through wlr-output-management and a managed TOML include."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from .config_editor import atomic, read
from .process import command
from .state import geometry, identity, matches, mode_value, snapshot, validate_layout
from .umbriel import UmbrielBackend, read_reply

try:
    import tomllib
except ImportError:  # Python 3.10 still supports session-only updates.
    tomllib = None

MARKER = "# Managed by Noctalia Display Manager (Umbriel)"
MANAGED_KEYS = {"enabled", "mode", "position", "scale", "transform"}


def writable_session(path):
    runtime, display = os.environ.get("XDG_RUNTIME_DIR"), os.environ.get("WAYLAND_DISPLAY")
    if not runtime or not display or Path(display).name != display or os.environ.get("WAYLAND_SOCKET"):
        return False
    # Both protocols must address the same session; never guess for a custom socket.
    expected = Path(runtime) / f"umbriel-{display}.sock"
    return os.environ.get("NOCTALIA_UMBRIEL_EDIT") == "1" and Path(path) == expected


def arguments(layout, names):
    args = []
    for name in names:
        state = layout[name]
        args.extend(("--output", name, "--on" if state["enabled"] else "--off"))
        if state["enabled"]:
            args.extend(("--mode", state["mode"] + "Hz", "--pos", f"{state['x']},{state['y']}",
                         "--scale", str(state["scale"]), "--transform", state["transform"]))
    return args


def policy(state):
    result = {"enabled": state["enabled"]}
    if state["enabled"]:
        result.update(mode=state["mode"], position=[state["x"], state["y"]],
                      scale=state["scale"], transform=state["transform"])
    return result


def load_managed(path):
    if tomllib is None:
        raise ValueError("Saving Umbriel configuration requires Python 3.11 or newer")
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise ValueError("Choose an existing dedicated Umbriel TOML include, not a symlink")
    source = read(path)
    if source.splitlines()[:1] != [MARKER]:
        raise ValueError("The Umbriel include is not marked as managed by Noctalia Display Manager")
    data = tomllib.loads(source)
    output = data.get("output", {})
    if set(data) - {"output"} or not isinstance(output, dict):
        raise ValueError("The managed Umbriel include may contain only output settings")
    for fields in output.values():
        if not isinstance(fields, dict) or set(fields) - MANAGED_KEYS:
            raise ValueError("The managed Umbriel include contains unrelated settings")
    return source, output


def render_managed(output):
    lines = [MARKER]
    for name, fields in sorted(output.items()):
        lines.extend(("", "[output." + json.dumps(name, ensure_ascii=False) + "]"))
        for key, value in fields.items():
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False, allow_nan=False)}")
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)
    return text


class UmbrielWritableBackend(UmbrielBackend):
    can_edit = True
    profile_file = "profiles-umbriel.json"
    can_edit_vrr = False
    timer_env = ("NOCTALIA_UMBRIEL_EDIT", "NOCTALIA_UMBRIEL_MANAGED_FILE", "UMBRIEL_SOCKET",
                 "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "PATH")

    def __init__(self, path):
        super().__init__(path)
        configured = os.environ.get("NOCTALIA_UMBRIEL_MANAGED_FILE")
        self.managed = Path(configured) if configured else None
        self.persistent = self.managed is not None
        if self.managed and (not self.managed.is_absolute() or self.managed.suffix != ".toml"
                             or self.managed.name == "config.toml"):
            raise ValueError("Set NOCTALIA_UMBRIEL_MANAGED_FILE to a dedicated absolute .toml include")

    def bind_runtime(self, path):
        pass

    def check_ready(self):
        pass

    def prepare_layout(self, desired, group, before, edits):
        if group:
            raise ValueError("Display duplication is unavailable on Umbriel")
        for name, edit in edits.items():
            state = desired[name]
            prior = before[name]
            if "vrr" in edit and edit["vrr"] != prior.get("vrr"):
                raise ValueError("Umbriel adaptive sync is read-only")
            if state["enabled"]:
                if not .25 <= state["scale"] <= 4:
                    raise ValueError("Umbriel scale must be between 0.25 and 4")
                # The Wayland protocol uses 24.8 fixed-point scale.
                state["scale"] = round(state["scale"] * 256) / 256
                modes = {state["mode"]: tuple(map(int, state["mode"].split("@", 1)[0].split("x")))}
                geometry(state, modes)
        validate_layout(desired)

    def changed(self, before, desired):
        return [name for name, state in desired.items() if not matches({name: state}, before)]

    def validate_targets(self, desired, touched, detected, *, restoring=False):
        if not restoring and touched and any(o["enabled"] and not o["powered"] for o in detected.values()):
            raise ValueError("Wake the connected displays before changing the Umbriel layout")
        for name in touched:
            state = desired[name]
            output = detected[name]
            if output["enabled"] and output["current_mode"] is None:
                raise ValueError(f"Cannot reliably restore the current mode of {name}")
            if state["enabled"]:
                supported = {mode_value(mode) for mode in output["modes"] if mode["refresh_rate"] > 0}
                if state["mode"] not in supported:
                    raise ValueError(f"Cannot safely apply an unreported mode on {name}")

    def apply(self, wanted, current, touched, *, best_effort=False):
        if not touched:
            return []
        detected = self.outputs()
        observed = snapshot(detected)
        if set(observed) != set(current) or not matches(current, observed):
            raise ValueError("Umbriel outputs changed before applying the layout")
        self.validate_targets(wanted, touched, detected, restoring=best_effort)
        merged = {**observed, **wanted}
        validate_layout(merged)
        argv = arguments(wanted, touched)
        command("wlr-randr", "--dryrun", *argv)
        command("wlr-randr", *argv)
        return []

    def managed_candidate(self, changes):
        source, prior = load_managed(self.managed)
        updated = {**prior, **{name: policy(state) for name, state in changes.items()}}
        candidate = render_managed(updated)
        with tempfile.TemporaryDirectory(prefix="noctalia-umbriel-") as temporary:
            path = Path(temporary) / "display.toml"
            path.write_text(candidate, encoding="utf-8")
            result = json.loads(command("umbriel", "config", "validate", "-c", str(path), "--json"))
            if result.get("valid") is not True or result.get("diagnostics"):
                raise ValueError("Umbriel refused the proposed managed configuration")
        return source, candidate

    def stage_config(self, changes, persisted, detected):
        if not shutil.which("wlr-randr"):
            raise ValueError("Install wlr-randr before editing Umbriel displays")
        self.validate_targets(snapshot(detected), changes, detected)
        self.validate_targets(changes, changes, detected)
        if not self.managed or not changes:
            return [], {}
        source, _ = self.managed_candidate(changes)
        return [], {str(self.managed): hashlib.sha256(source.encode()).hexdigest()}

    def config_matches(self, files):
        if not self.managed:
            return not files
        source, _ = load_managed(self.managed)
        return files == {str(self.managed): hashlib.sha256(source.encode()).hexdigest()}

    def config_value(self, name, key, *, timeout=.25):
        selector = "output." + json.dumps(name, ensure_ascii=False) + "." + key
        with self.request({"cmd": "config-get", "args": [selector]}, timeout=timeout) as (_, stream):
            response = read_reply(stream)
            value = response.get("ok") if response else None
            if not isinstance(value, dict) or value.get("override") or "value" not in value:
                raise ValueError(f"Umbriel configuration is overridden or unreadable: {selector}")
            return value["value"]

    def persist(self, pending, record):
        changes = {name: pending["desired"][name] for name in pending["changed"]}
        if not self.managed:
            return changes  # Explicitly session-only.
        if not self.config_matches(pending["files"]):
            raise ValueError("The Umbriel managed file changed during preview")
        source, candidate = self.managed_candidate(changes)
        if pending["files"] != {str(self.managed): hashlib.sha256(source.encode()).hexdigest()}:
            raise ValueError("The Umbriel managed file changed during validation")
        mode = self.managed.stat().st_mode & 0o777
        backup = self.managed.with_name(f".{self.managed.name}.display-manager-{pending['id']}.bak")
        if backup.exists() or backup.is_symlink():
            raise ValueError("Umbriel backup destination already exists")
        atomic(backup, source, mode)
        record({str(self.managed): {"backup": str(backup), "new": candidate, "permissions": mode}})
        if self.managed.is_symlink() or read(self.managed) != source:
            raise ValueError("The Umbriel managed file changed before saving")
        atomic(self.managed, candidate, mode)
        deadline = time.monotonic() + 2
        for _ in range(8):
            time.sleep(.15)
            try:
                effective = all(time.monotonic() < deadline and
                                self.config_value(name, key, timeout=min(.25, max(.01, deadline - time.monotonic()))) == value
                                for name, state in changes.items() for key, value in policy(state).items())
            except (ValueError, OSError):
                effective = False
            if effective:
                detected = self.outputs()
                if ({name: identity(output) for name, output in detected.items()} == pending["identities"]
                        and matches(pending["desired"], snapshot(detected))):
                    return changes
            if time.monotonic() >= deadline:
                break
        raise ValueError("Umbriel did not load the include or another setting takes precedence")

    def after_restore_files(self, pending):
        if pending.get("writes"):
            time.sleep(.35)

    def adjust_restore(self, wanted, pending):
        pass

    def duplication(self, detected):
        return None

    def check_group(self, group, enabled):
        if group:
            raise ValueError("Display duplication is unavailable on Umbriel")
        return None

    def apply_window_mirror(self, group, detected):
        raise ValueError("Display duplication is unavailable on Umbriel")

    def stop_window_mirror(self):
        raise ValueError("Display duplication is unavailable on Umbriel")
