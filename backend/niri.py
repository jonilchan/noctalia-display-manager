"""Niri IPC, KDL persistence and window-based duplication."""
import hashlib
import json
import os
import subprocess
import time

from .config_editor import Config, root_config
from .interface import MirrorMode
from .mirror import Mirror
from .niri_config_evidence import can_verify, config_events, confirm_reload, journal_path, reload_current
from .process import command
from .state import matches, snapshot, validate_layout


def outputs():
    return json.loads(command("niri", "msg", "-j", "outputs"))


def output_command(name, *args):
    command("niri", "msg", "output", name, *map(str, args))


def apply_states(wanted, current, touched, *, best_effort=False, record_step=None):
    failures = []

    def apply(name, *args):
        try:
            if record_step:
                # Record before IPC. A killed helper or lost reply can still have
                # applied the command; undo it only if readback matches the recorded value.
                fields = {"x": args[-2], "y": args[-1]} if args[0] == "position" else (
                    {args[0]: args[1]} if args[0] in ("mode", "scale", "transform") else {})
                if fields:
                    record_step(name, fields)
            output_command(name, *args)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if not best_effort:
                raise
            failures.append(f"{name}: {exc}")

    changed = [name for name in touched if name in current and name in wanted]
    active = [name for name in changed if wanted[name]["enabled"]]
    with_geometry = [name for name in active if any(wanted[name].get(k) != current[name].get(k)
                                                     for k in ("x", "y", "width", "height"))]
    park = max((s["x"] + s["width"] for s in (*wanted.values(), *current.values()) if s["enabled"]),
               default=0)
    park += 1024
    for name in active:
        if not current[name]["enabled"]:
            apply(name, "on")
    disabling = {name for name in changed if current[name]["enabled"] and not wanted[name]["enabled"]}
    for name in changed:
        if name not in disabling:
            continue
        try:
            observed = snapshot(outputs())
            if not any(state["enabled"] for other, state in observed.items() if other not in disabling):
                raise ValueError("could not verify a replacement display before turning this one off")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if not best_effort:
                raise
            failures.append(f"{name}: {exc}")
            continue
        apply(name, "off")
    if sum(state["enabled"] for state in wanted.values()) > 1:
        for name in with_geometry:
            apply(name, "position", "set", "--", park, 0)
            park += max(current[name].get("width", 0), wanted[name]["width"]) + 1024
    for name in active:
        target, old = wanted[name], current[name]
        for key in ("mode", "scale", "transform"):
            if key in target and target[key] != old.get(key):
                apply(name, key, target[key])
        if name in with_geometry:
            apply(name, "position", "set", "--", target["x"], target["y"])
    return failures


def fingerprints(config):
    return {str(path): hashlib.sha256(source.encode()).hexdigest() for path, source in config.sources.items()}


def persistent_edits(states, before):
    """Keep only changed KDL properties; a newly enabled output has no live baseline."""
    result = {}
    for name, state in states.items():
        previous = before[name]
        if state["enabled"] != previous["enabled"]:
            # Enabling a disabled head is a structural change; keep the full approved
            # layout so existing properties cannot make the reloaded layout differ.
            result[name] = {key: state[key] for key in ("enabled", "mode", "scale", "transform", "x", "y")
                            if key in state}
            continue
        if not state["enabled"]:
            continue
        values = {key: state[key] for key in ("mode", "scale", "transform")
                  if key in state and state[key] != previous.get(key)}
        # KDL represents both axes in a single node.
        if any(state.get(key) != previous.get(key) for key in ("x", "y")):
            values.update(x=state["x"], y=state["y"])
        if values:
            result[name] = values
    return result


class NiriBackend:
    id = "niri"
    can_edit = True
    can_edit_vrr = False
    profile_file = "profiles.json"
    mirror_mode: MirrorMode = "window"
    timer_env = ("NIRI_SOCKET", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")

    def __init__(self, socket):
        self.session_key = socket

    @property
    def persistent(self):
        try:
            return can_verify(self.session_key, root_config())
        except (OSError, ValueError, RuntimeError):
            return False

    def pending_persistent(self, pending):
        return bool(pending.get("files"))

    def bind_runtime(self, path):
        self.mirror = Mirror(path, command)

    def check_ready(self):
        pass

    def events(self):
        os.execvp("niri", ["niri", "msg", "--json", "event-stream"])

    def outputs(self):
        # Niri IPC reports instantaneous VRR activity, not the configured policy.
        # Keep this out of snapshots and stored layouts so ordinary previews don't
        # confuse an idle on-demand display with a configured Off policy.
        return {name: {**output, "vrrPolicyBackend": True} for name, output in outputs().items()}

    def prepare_layout(self, desired, group, before, edits):
        if any("vrr" in edit or "vrrPolicy" in edit for edit in edits.values()):
            raise ValueError("Niri VRR can only be observed: its original policy cannot be verified for rollback")
        validate_layout(desired)

    def changed(self, before, desired):
        return [name for name, state in desired.items() if state != before[name]]

    def apply(self, wanted, current, touched, *, best_effort=False):
        return apply_states(wanted, current, touched, best_effort=best_effort)

    def apply_preview(self, wanted, current, touched, record_step):
        return apply_states(wanted, current, touched, record_step=record_step)

    def apply_recovery(self, wanted, current, touched, record_step):
        return apply_states(wanted, current, touched, best_effort=True, record_step=record_step)

    def stage_config(self, changes, persisted, detected):
        if not changes:
            return [], {}
        root = root_config()
        if not can_verify(self.session_key, root):
            return [], {}  # Session-only when the compositor's active path cannot be verified.
        config = Config(root)
        updates, approvals = config.plan(persistent_edits(persisted, snapshot(detected)), detected)
        config.validate(updates)
        return approvals, fingerprints(config)

    def config_matches(self, files):
        root = root_config()
        return can_verify(self.session_key, root) and fingerprints(Config(root)) == files

    def persist(self, pending, record):
        changed = {name: pending["desired"][name] for name in pending["changed"]}
        if not self.pending_persistent(pending):
            return changed
        root = root_config()
        config = Config(root)
        if fingerprints(config) != pending["files"]:
            raise ValueError("Configuration changed during preview")
        updates, approvals = config.plan(persistent_edits(pending["persisted"], pending["before"]), self.outputs())
        if approvals != pending["approvals"]:
            raise ValueError("Configuration destination changed")

        with config_events(self.session_key) as (pid, stream):
            if journal_path(pid, root) is None:
                raise ValueError("The running Niri instance has not confirmed this configuration path")

            after = None

            def record_verified(writes):
                nonlocal after
                if journal_path(pid, root) is None:
                    raise ValueError("The active Niri configuration path changed before writing")
                record(writes)
                # Config.commit records the backups immediately before replacing the KDL.
                # Older Niri watchers may report success before the last directory fsync.
                after = time.monotonic_ns() // 1000

            config.commit(updates, pending["id"], record_verified)
            reload_current(self.session_key, pid)
            if after is None:
                raise ValueError("The configuration write was not recorded")
            confirm_reload(stream, pid, root, after)
            expected = {str(path): hashlib.sha256(updates.get(path, original).encode()).hexdigest()
                        for path, original in config.sources.items()}
            if fingerprints(Config(root)) != expected or not matches(pending["desired"], snapshot(self.outputs())):
                raise ValueError("The reloaded configuration differs from the preview")
        return changed

    def after_restore_files(self, pending):
        pass

    def adjust_restore(self, wanted, pending):
        pass

    def duplication(self, detected):
        return self.mirror.plan(detected)

    def check_group(self, group, enabled):
        return self.mirror.check(group, enabled)

    def mirror_view(self, detected):
        return self.mirror.view(detected)

    def apply_window_mirror(self, group, detected):
        self.mirror.apply(group, detected)

    def stop_window_mirror(self):
        self.mirror.stop(self.mirror.state())
