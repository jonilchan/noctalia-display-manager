"""Display transactions and systemd-owned rollback."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from .config_editor import Config, atomic, read, root_config
from .hyprland import Hyprland, instance_path, render
from .mirror import Mirror, eligible


TRANSFORMS = dict(zip(
    ("Normal", "_90", "_180", "_270", "Flipped", "Flipped90", "Flipped180", "Flipped270"),
    ("normal", "90", "180", "270", "flipped", "flipped-90", "flipped-180", "flipped-270"),
))


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or f"{args[0]} failed")
    return result.stdout


def outputs():
    return json.loads(command("niri", "msg", "-j", "outputs"))


def mode_value(mode):
    rate = mode["refresh_rate"]
    return f'{mode["width"]}x{mode["height"]}@{rate // 1000}.{rate % 1000:03}'


def snapshot(detected):
    result = {}
    for name, output in detected.items():
        logical = output.get("logical")
        index = output.get("current_mode")
        if logical is None or index is None:
            result[name] = {"enabled": False}
            continue
        state = {"enabled": True, "mode": mode_value(output["modes"][index]),
                 **{key: logical[key] for key in ("x", "y", "scale", "width", "height")}}
        transform = TRANSFORMS.get(logical.get("transform"))
        if transform:
            state["transform"] = transform
        if output.get("vrr_supported"):
            state["vrr"] = output.get("vrr_enabled", False)
        if "mirror" in output:
            state["mirror"] = output["mirror"]
        result[name] = state
    return result


def geometry(state, modes):
    width, height = modes[state["mode"]]
    if state.get("transform") in {"90", "270", "flipped-90", "flipped-270"}:
        width, height = height, width
    state.update(width=math.floor(width / state["scale"] + .5),
                 height=math.floor(height / state["scale"] + .5))


def validate_layout(states):
    active = [(name, state) for name, state in states.items() if state["enabled"] and not state.get("mirror")]
    if not active:
        raise ValueError("Keep at least one display enabled")
    for index, (name, a) in enumerate(active):
        if any(not -(2**31) <= a[k] < 2**31 for k in ("x", "y")):
            raise ValueError(f"Position out of range: {name}")
        for other, b in active[index+1:]:
            if (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
                    and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]):
                raise ValueError(f"Displays overlap: {name}, {other}")


def target_states(detected, edits, *, check_layout=True):
    if not isinstance(edits, dict) or not edits or any(not isinstance(edit, dict) for edit in edits.values()):
        raise ValueError("Select at least one matching display")
    before = snapshot(detected)
    desired = {name: dict(state) for name, state in before.items()}
    for name, edit in edits.items():
        if name not in detected:
            raise ValueError(f"Display disconnected: {name}")
        if set(edit) - {"enabled", "mode", "scale", "x", "y", "transform", "vrr"}:
            raise ValueError(f"Unsupported display setting for {name}")
        if type(edit.get("enabled", True)) is not bool:
            raise ValueError("Invalid enabled value")
        old = before[name]
        if old["enabled"] and "transform" not in old:
            raise ValueError(f"Cannot safely change the existing mode or transform of {name}")
        if not edit.get("enabled", True):
            if detected[name].get("is_custom_mode"):
                raise ValueError(f"Cannot safely restore the custom mode of {name} after disabling it")
            desired[name] = {"enabled": False}
            continue
        modes = detected[name]["modes"]
        preferred = next((mode for mode in modes if mode["is_preferred"]), modes[0] if modes else None)
        if not preferred:
            raise ValueError(f"No available modes: {name}")
        lookup = {mode_value(mode): (mode["width"], mode["height"]) for mode in modes}
        right = max((item["x"] + item["width"] for item in before.values() if item["enabled"]), default=0)
        state = {"enabled": True, "mode": old.get("mode", mode_value(preferred)), "scale": 1,
                 "x": right, "y": 0, "transform": "normal", **old, **edit}
        if state["mode"] not in lookup:
            raise ValueError(f"Invalid mode for {name}")
        if type(state["scale"]) not in (int, float) or not 0 < state["scale"] <= 10:
            raise ValueError(f"Invalid scale for {name}")
        if any(type(state[key]) is not int for key in ("x", "y")):
            raise ValueError(f"Coordinates must be integers: {name}")
        if any(not -(2**31) <= state[key] < 2**31 for key in ("x", "y")):
            raise ValueError(f"Position out of range: {name}")
        if state["transform"] not in TRANSFORMS.values():
            raise ValueError(f"Unknown transform for {name}")
        if "vrr" in edit and (type(edit["vrr"]) is not bool or not detected[name].get("vrr_supported")):
            raise ValueError(f"VRR unavailable for {name}")
        if detected[name].get("is_custom_mode") and state["mode"] != old.get("mode"):
            raise ValueError(f"Cannot replace a custom mode safely: {name}")
        try:
            geometry(state, lookup)
        except OverflowError as exc:
            raise ValueError(f"Scale is too small for {name}") from exc
        desired[name] = state
    if check_layout:
        validate_layout(desired)
    return before, desired


def save_values(state, before, detected):
    result = dict(state)
    if detected.get("is_custom_mode"):
        result.pop("mode", None)
    if state.get("vrr") == before.get("vrr"):
        result.pop("vrr", None)
    return result


def output_command(name, *args):
    command("niri", "msg", "output", name, *map(str, args))


def identity(output):
    return [output.get(key) for key in ("name", "make", "model", "serial")]


def apply_states(wanted, current, touched, *, best_effort=False):
    failures = []

    def apply(name, *args):
        try:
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
    for name in changed:
        if current[name]["enabled"] and not wanted[name]["enabled"]:
            apply(name, "off")
    if sum(state["enabled"] for state in wanted.values()) > 1:
        for name in with_geometry:
            apply(name, "position", "set", "--", park, 0)
            park += max(current[name].get("width", 0), wanted[name]["width"]) + 1024
    for name in active:
        target, old = wanted[name], current[name]
        for key in ("mode", "scale", "transform", "vrr"):
            if key in target and target[key] != old.get(key):
                value = ("on" if target[key] else "off") if key == "vrr" else target[key]
                apply(name, key, value)
        if name in with_geometry:
            apply(name, "position", "set", "--", target["x"], target["y"])
    return failures


def matches(expected, actual):
    return all(name in actual and all(
        abs(actual[name].get(key, 0) - value) < 0.001 if key == "scale"
        else actual[name].get(key) == value
        for key, value in state.items() if key not in ("width", "height")
        and not (state.get("mirror") and key in ("x", "y")))
        for name, state in expected.items())


def fingerprints(config):
    return {str(path): hashlib.sha256(source.encode()).hexdigest() for path, source in config.sources.items()}


class Session:
    def __init__(self):
        instance = instance_path()
        self.hypr = Hyprland(instance) if instance else None
        socket = str(instance) if instance else os.environ.get("NIRI_SOCKET")
        if not socket:
            raise ValueError("Run Noctalia in a supported Niri or Hyprland session")
        self.path = Path(os.environ["XDG_RUNTIME_DIR"]) / ("display-manager-" + hashlib.sha256(socket.encode()).hexdigest()[:16])
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.marker = self.path / "pending.json"
        self.status = self.path / "status.json"
        self.saved = self.path / "saved.json"
        self.mirror = Mirror(self.path, command)

    def detect(self):
        return self.hypr.outputs() if self.hypr else outputs()

    def duplication(self, detected):
        return self.hypr.group(detected) if self.hypr else self.mirror.plan(detected)

    def apply_layout(self, wanted, current, touched, *, best_effort=False):
        if not self.hypr:
            return apply_states(wanted, current, touched, best_effort=best_effort)
        self.hypr.apply(wanted, touched)
        self.hypr.wait_for(lambda: matches(wanted, snapshot(self.detect())),
                           "Hyprland did not apply the requested display layout")
        return []

    def apply_group_to_layout(self, desired, group, before, edits):
        targets = group["targets"] if group else []
        right = max((state["x"] + state["width"] for name, state in desired.items()
                     if state["enabled"] and name not in targets and not state.get("mirror")), default=0)
        for name, state in desired.items():
            if not state["enabled"]:
                continue
            state["mirror"] = group["source"] if name in targets else ""
            if before.get(name, {}).get("mirror") and not state["mirror"] and not {"x", "y"} <= edits.get(name, {}).keys():
                state["x"], state["y"] = right, 0
                right += state["width"]
        validate_layout(desired)

    @contextmanager
    def lock(self):
        with (self.path / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def pending(self):
        return json.loads(read(self.marker)) if self.marker.exists() else None

    def record(self, pending):
        atomic(self.marker, json.dumps(pending))

    def finish(self, pending, status, detail=""):
        atomic(self.status, json.dumps({"status": status, "detail": detail}))
        self.marker.unlink(missing_ok=True)

    def preview_valid(self, pending):
        detected = self.detect()
        if ({name: identity(output) for name, output in detected.items()} != pending["identities"]
                or not matches(pending["desired"], snapshot(detected))):
            return False
        if not pending["files"]:
            return True
        try:
            if self.hypr:
                if self.hypr.path.is_symlink():
                    return False
                source = read(self.hypr.path)
                current = {str(self.hypr.path): hashlib.sha256(source.encode()).hexdigest()}
            else:
                current = fingerprints(Config(root_config()))
        except (OSError, ValueError):
            return False
        return current == pending["files"]

    def stop_timer(self, pending):
        subprocess.run(["systemctl", "--user", "stop", pending["unit"] + ".timer"],
                       capture_output=True, timeout=3, check=False)

    def restore(self, pending):
        failures = []
        for filename, change in reversed(list(pending.get("writes", {}).items())):
            path = Path(filename)
            try:
                if not path.is_symlink() and read(path) == change["new"]:
                    atomic(path, read(Path(change["backup"])), change["permissions"])
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        try:
            if self.hypr and pending.get("writes"):
                self.hypr.reload()
            detected = self.detect()
            current = snapshot(detected)
            wanted = {name: state for name, state in pending["before"].items()
                      if name in detected and identity(detected[name]) == pending["identities"][name]}
            if self.hypr:
                enabled = {name for name, state in wanted.items() if state["enabled"]}
                group = eligible(pending.get("mirrorBefore"), enabled)
                if group != pending.get("mirrorBefore"):
                    self.apply_group_to_layout(wanted, group, pending["before"], {})
            affected = [name for name, state in wanted.items() if not matches({name: state}, current)]
            failures.extend(self.apply_layout(wanted, current, affected, best_effort=True))
            restored = self.detect()
            active = snapshot(restored)
            if not matches(wanted, active):
                failures.append("The compositor did not restore all available displays")
            if not self.hypr and "mirrorBefore" in pending:
                matching = {name for name in wanted if name in active and active[name]["enabled"]}
                self.mirror.apply(eligible(pending["mirrorBefore"], matching), restored)
            missing = set(pending["before"]) - set(wanted)
            if missing:
                failures.append("Disconnected or changed: " + ", ".join(sorted(missing)))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failures.append(str(exc))
        self.finish(pending, "restore_failed" if failures else "restored", "\n".join(failures))

    def view(self):
        detected = self.detect()
        pending = self.pending()
        public_pending = None
        if pending:
            public_pending = {key: pending[key] for key in ("id", "deadline", "approvals", "desired")}
            remaining = max(0, math.ceil((pending["deadline"] - time.monotonic()) * 1000))
            public_pending["remainingMs"] = remaining
            public_pending["remaining"] = math.ceil(remaining / 1000)
            public_pending["profile"] = pending.get("profile", False)
            public_pending["duplicationChanged"] = pending.get("mirrorBefore") != pending.get("mirrorAfter")
            public_pending["duplication"] = pending.get("mirrorAfter")
            public_pending["outputSetChanged"] = any(
                state["enabled"] != pending["desired"][name]["enabled"]
                for name, state in pending["before"].items()
            )
        if self.hypr:
            group = self.duplication(detected)
            mirror = {"status": "running" if group else "idle", "available": True, "native": True,
                      "targets": [], **(group or {})}
        else:
            mirror = self.mirror.view(detected)
        return {"detected": detected, "current": snapshot(detected), "pending": public_pending,
                "compositor": "hyprland" if self.hypr else "niri", "mirror": mirror,
                "saved": json.loads(read(self.saved)) if self.saved.exists() else {},
                **(json.loads(read(self.status)) if self.status.exists() else {"status": "ready"})}

    def stage_rollback(self):
        # The plugin store can replace its checkout while the timer is armed.
        source = Path(__file__).resolve().parent
        rollback = self.path / "rollback"
        rollback.mkdir(mode=0o700, exist_ok=True)
        package = rollback / "backend"
        package.mkdir(mode=0o700, exist_ok=True)
        for script in ("__init__.py", "display_manager.py", "config_editor.py", "hyprland.py", "mirror.py"):
            atomic(package / script, read(source / script))
        entry = rollback / "display_manager.py"
        atomic(entry, read(source.parent / entry.name))
        return entry

    def preview(self, edits, *, profile=False, duplication=None, mirror_action=False) -> bool:
        if self.pending():
            raise ValueError("A preview is already in progress")
        detected = self.detect()
        before, desired = target_states(detected, edits, check_layout=not self.hypr)
        mirror_before = self.duplication(detected)
        enabled_after = {name for name, state in desired.items() if state["enabled"]}
        check_group = self.hypr.check_group if self.hypr else self.mirror.check
        mirror_after = (check_group(duplication, enabled_after) if profile or mirror_action
                        else eligible(mirror_before, enabled_after))
        if self.hypr:
            self.apply_group_to_layout(desired, mirror_after, before, edits)
            changed = {name: state for name, state in desired.items() if not matches({name: state}, before)}
        else:
            changed = {name: state for name, state in desired.items() if state != before[name]}
        if not changed and mirror_after == mirror_before:
            return False
        persisted = {name: save_values(state, before[name], detected[name]) for name, state in changed.items()}
        approvals, files = [], {}
        if self.hypr:
            managed, source = self.hypr.config()
            if missing := set(changed) - set(managed):
                raise ValueError("These Hyprland outputs are outside the managed file: " + ", ".join(sorted(missing)))
            files = {str(self.hypr.path): hashlib.sha256(source.encode()).hexdigest()}
        elif changed:
            config = Config(root_config())
            updates, approvals = config.plan(persisted, detected)
            config.validate(updates)
            files = fingerprints(config)
        transaction = uuid.uuid4().hex
        unit = "noctalia-display-rollback-" + transaction
        pending = {"id": transaction, "unit": unit, "deadline": time.monotonic() + 15,
                   "approvals": approvals, "persisted": persisted, "before": before, "desired": desired, "changed": list(changed),
                   "identities": {name: identity(output) for name, output in detected.items()},
                   "files": files, "profile": profile, "mirrorBefore": mirror_before, "mirrorAfter": mirror_after}
        rollback_entry = self.stage_rollback()
        self.record(pending)
        armed = False
        try:
            environment = ("HYPRLAND_INSTANCE_SIGNATURE", "XDG_CONFIG_HOME", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR") if self.hypr else (
                "NIRI_SOCKET", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")
            command("systemd-run", "--user", "--quiet", f"--unit={unit}", "--on-active=15s",
                    "--timer-property=AccuracySec=100ms",
                    *(f"--setenv={key}={os.environ[key]}" for key in environment if os.environ.get(key)),
                    sys.executable, str(rollback_entry), "timeout", transaction)
            armed = True
            self.apply_layout(desired, before, changed)
            observed = snapshot(self.detect())
            if not matches(desired, observed):
                raise ValueError("The compositor did not apply the requested mode, scale or layout")
            atomic(self.status, json.dumps({"status": "preview", "detail": ""}))
            return True
        except Exception:
            if armed:
                self.restore(pending)
                self.stop_timer(pending)
            else:
                self.marker.unlink(missing_ok=True)
            raise

    def keep(self, pending, approved):
        if pending["approvals"] and not approved:
            raise ValueError("Approve the listed configuration paths first")
        try:
            detected = self.detect()
            if ({name: identity(o) for name, o in detected.items()} != pending["identities"]
                    or not matches(pending["desired"], snapshot(detected))):
                raise ValueError("Outputs changed during preview")
            saved = self.write_layout(pending) if pending["changed"] else None
            if not self.hypr and (pending.get("profile") or pending.get("mirrorBefore") != pending.get("mirrorAfter")):
                self.mirror.apply(pending.get("mirrorAfter"), self.detect())
            if saved:
                atomic(self.saved, json.dumps(saved))
            self.finish(pending, "saved")
        except Exception:
            self.restore(pending)
            raise
        finally:
            self.stop_timer(pending)

    def write_layout(self, pending):
        if self.hypr:
            managed, source = self.hypr.config()
            if {str(self.hypr.path): hashlib.sha256(source.encode()).hexdigest()} != pending["files"]:
                raise ValueError("The managed Hyprland display configuration changed during preview")
            changed = {name: pending["desired"][name] for name in pending["changed"]}
            managed.update(changed)

            def record(writes):
                pending["writes"] = writes
                self.record(pending)

            def verified():
                detected = self.detect()
                return ({name: identity(output) for name, output in detected.items()} == pending["identities"]
                        and matches(pending["desired"], snapshot(detected)))

            self.hypr.write(managed, source, pending["id"], record, verified)
            return changed
        config = Config(root_config())
        if fingerprints(config) != pending["files"]:
            raise ValueError("Configuration changed during preview")
        changed = {name: pending["desired"][name] for name in pending["changed"]}
        updates, approvals = config.plan(pending["persisted"], outputs())
        if approvals != pending["approvals"]:
            raise ValueError("Configuration destination changed")

        def record(writes):
            pending["writes"] = writes
            self.record(pending)

        config.commit(updates, pending["id"], record)
        time.sleep(.35)
        for _ in range(8):
            if matches(pending["desired"], snapshot(outputs())):
                break
            time.sleep(.15)
        else:
            raise ValueError("The reloaded configuration differs from the preview")
        return changed


def main(action, raw=None):
    session = Session()
    if session.hypr and action != "timeout":
        session.hypr.verify_version()
    with session.lock():
        pending = session.pending()
        if action == "timeout":
            if pending and pending["id"] == raw:
                session.restore(pending)
            return None
        if pending and time.monotonic() >= pending["deadline"]:
            session.restore(pending)
            session.stop_timer(pending)
            pending = None
        if action == "view":
            if pending and not session.preview_valid(pending):
                session.restore(pending)
                session.stop_timer(pending)
                atomic(session.status, json.dumps({"status": "interrupted",
                       "detail": "Outputs or configuration changed during preview"}))
        elif action in ("preview", "preview-profile"):
            request = json.loads(raw)
            profile = action == "preview-profile"
            edits = request["edits"] if profile else request
            duplication = (request.get("duplication") or None) if profile else None
            if not session.preview(edits, profile=profile, duplication=duplication):
                return {**session.view(), "status": "unchanged", "detail": ""}
        elif action == "mirror-start":
            if pending:
                raise ValueError("Finish confirming the display settings before starting a mirror")
            request = json.loads(raw)
            targets = request.get("targets", [request.get("target")])
            detected = session.detect()
            if session.duplication(detected):
                raise ValueError("Stop the active duplication before selecting a new group")
            group = {"source": request["source"], "targets": targets}
            if session.hypr:
                session.preview({request["source"]: {"enabled": True}}, duplication=group, mirror_action=True)
            else:
                session.mirror.apply(group, detected)
        elif action == "mirror-stop":
            if pending:
                raise ValueError("Finish confirming the display settings before stopping duplication")
            if session.hypr:
                group = session.duplication(session.detect())
                if group:
                    session.preview({group["source"]: {"enabled": True}}, mirror_action=True)
            else:
                session.mirror.stop(session.mirror.state())
        elif action in ("keep", "restore"):
            request = json.loads(raw)
            if not pending or pending["id"] != request["id"]:
                raise ValueError("This preview has already ended")
            if action == "keep":
                session.keep(pending, request.get("approved") is True)
            else:
                session.restore(pending)
                session.stop_timer(pending)
        else:
            raise ValueError("Unknown action")
        return session.view()


def cli():
    try:
        if sys.argv[1] == "events":
            instance = instance_path()
            if instance:
                for event in Hyprland(instance).event_lines():
                    print(event, flush=True)
            elif os.environ.get("NIRI_SOCKET"):
                os.execvp("niri", ["niri", "msg", "--json", "event-stream"])
        elif sys.argv[1] == "hypr-template":
            session = Session()
            if not session.hypr:
                raise ValueError("Run this command inside the target Hyprland session")
            session.hypr.verify_version()
            detected = session.detect()
            states = snapshot(detected)
            names = sys.argv[2:] or list(states)
            print(render({name: states[name] for name in names})[0], end="")
        else:
            print(json.dumps(main(*sys.argv[1:]), ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
