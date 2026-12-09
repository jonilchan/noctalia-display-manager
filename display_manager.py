"""Niri output transactions and systemd-owned rollback."""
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

from config_editor import Config, atomic, read, root_config
from mirror import Mirror, eligible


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
        result[name] = state
    return result


def geometry(state, modes):
    width, height = modes[state["mode"]]
    if state.get("transform") in {"90", "270", "flipped-90", "flipped-270"}:
        width, height = height, width
    state.update(width=math.floor(width / state["scale"] + .5),
                 height=math.floor(height / state["scale"] + .5))


def validate_layout(states):
    active = [(name, state) for name, state in states.items() if state["enabled"]]
    if not active:
        raise ValueError("Keep at least one display enabled")
    for index, (name, a) in enumerate(active):
        if any(not -(2**31) <= a[k] < 2**31 for k in ("x", "y")):
            raise ValueError(f"Position out of range: {name}")
        for other, b in active[index+1:]:
            if (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
                    and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]):
                raise ValueError(f"Displays overlap: {name}, {other}")


def target_states(detected, edits):
    if not isinstance(edits, dict) or not edits or any(not isinstance(edit, dict) for edit in edits.values()):
        raise ValueError("Select at least one matching display")
    before = snapshot(detected)
    desired = {name: dict(state) for name, state in before.items()}
    for name, edit in edits.items():
        if name not in detected:
            raise ValueError(f"Display disconnected: {name}")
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
        for key, value in state.items() if key not in ("width", "height"))
        for name, state in expected.items())


def fingerprints(config):
    return {str(path): hashlib.sha256(source.encode()).hexdigest() for path, source in config.sources.items()}


class Session:
    def __init__(self):
        socket = os.environ["NIRI_SOCKET"]
        self.path = Path(os.environ["XDG_RUNTIME_DIR"]) / ("display-manager-" + hashlib.sha256(socket.encode()).hexdigest()[:16])
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.marker = self.path / "pending.json"
        self.status = self.path / "status.json"
        self.saved = self.path / "saved.json"
        self.mirror = Mirror(self.path, command)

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

    def stop_timer(self, pending):
        subprocess.run(["systemctl", "--user", "stop", pending["unit"] + ".timer"],
                       capture_output=True, timeout=3, check=False)

    def restore(self, pending):
        failures = []
        for filename, change in reversed(list(pending.get("writes", {}).items())):
            path = Path(filename)
            try:
                if read(path) == change["new"]:
                    atomic(path, read(Path(change["backup"])), change["permissions"])
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        try:
            detected = outputs()
            current = snapshot(detected)
            wanted = {name: state for name, state in pending["before"].items()
                      if name in detected and identity(detected[name]) == pending["identities"][name]}
            affected = [name for name, state in wanted.items() if not matches({name: state}, current)]
            failures.extend(apply_states(wanted, current, affected, best_effort=True))
            restored = outputs()
            active = snapshot(restored)
            if not matches(wanted, active):
                failures.append("Niri did not restore all available displays")
            if "mirrorBefore" in pending:
                matching = {name for name in wanted if name in active and active[name]["enabled"]}
                self.mirror.apply(eligible(pending["mirrorBefore"], matching), restored)
            missing = set(pending["before"]) - set(wanted)
            if missing:
                failures.append("Disconnected or changed: " + ", ".join(sorted(missing)))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failures.append(str(exc))
        self.finish(pending, "restore_failed" if failures else "restored", "\n".join(failures))

    def view(self):
        detected = outputs()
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
        return {"detected": detected, "current": snapshot(detected), "pending": public_pending,
                "mirror": self.mirror.view(detected),
                "saved": json.loads(read(self.saved)) if self.saved.exists() else {},
                **(json.loads(read(self.status)) if self.status.exists() else {"status": "ready"})}

    def preview(self, edits, *, profile=False, duplication=None) -> bool:
        if self.pending():
            raise ValueError("A preview is already in progress")
        detected = outputs()
        before, desired = target_states(detected, edits)
        changed = {name: state for name, state in desired.items() if state != before[name]}
        mirror_before = self.mirror.plan(detected)
        enabled_after = {name for name, state in desired.items() if state["enabled"]}
        mirror_after = (self.mirror.check(duplication, enabled_after) if profile
                        else eligible(mirror_before, enabled_after))
        if not changed and mirror_after == mirror_before:
            return False
        persisted = {name: save_values(state, before[name], detected[name]) for name, state in changed.items()}
        approvals, files = [], {}
        if changed:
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
        # Use a stable copy because the plugin store can replace the installed directory.
        for script in ("display_manager.py", "config_editor.py", "mirror.py"):
            atomic(self.path / script, read(Path(__file__).with_name(script)))
        self.record(pending)
        armed = False
        try:
            command("systemd-run", "--user", "--quiet", f"--unit={unit}", "--on-active=15s",
                    "--timer-property=AccuracySec=100ms", f"--setenv=NIRI_SOCKET={os.environ['NIRI_SOCKET']}",
                    f"--setenv=XDG_RUNTIME_DIR={os.environ['XDG_RUNTIME_DIR']}",
                    *([f"--setenv=WAYLAND_DISPLAY={os.environ['WAYLAND_DISPLAY']}"] if os.environ.get("WAYLAND_DISPLAY") else []),
                    sys.executable, str(self.path / "display_manager.py"), "timeout", transaction)
            armed = True
            apply_states(desired, before, changed)
            observed = snapshot(outputs())
            if not matches(desired, observed):
                raise ValueError("Niri did not apply the requested mode, scale or layout")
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
            detected = outputs()
            if ({name: identity(o) for name, o in detected.items()} != pending["identities"]
                    or not matches(pending["desired"], snapshot(detected))):
                raise ValueError("Outputs changed during preview")
            saved = self.write_layout(pending) if pending["changed"] else None
            if pending.get("profile") or pending.get("mirrorBefore") != pending.get("mirrorAfter"):
                self.mirror.apply(pending.get("mirrorAfter"), outputs())
            if saved:
                atomic(self.saved, json.dumps(saved))
            self.finish(pending, "saved")
        except Exception:
            self.restore(pending)
            raise
        finally:
            self.stop_timer(pending)

    def write_layout(self, pending):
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
            if pending and (not matches(pending["desired"], snapshot(outputs()))
                            or (pending["files"] and fingerprints(Config(root_config())) != pending["files"])):
                session.restore(pending)
                session.stop_timer(pending)
                atomic(session.status, json.dumps({"status": "interrupted",
                       "detail": "Outputs or Niri configuration changed during preview"}))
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
            detected = outputs()
            if session.mirror.plan(detected):
                raise ValueError("Stop the active duplication before selecting a new group")
            session.mirror.apply({"source": request["source"], "targets": targets}, detected)
        elif action == "mirror-stop":
            if pending:
                raise ValueError("Finish confirming the display settings before stopping duplication")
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


if __name__ == "__main__":
    try:
        print(json.dumps(main(*sys.argv[1:]), ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
