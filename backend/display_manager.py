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

from .backends import select_backend
from .config_editor import atomic, read
from .interface import DisplayBackend, OutputReader
from .process import command
from .state import eligible, identity, matches, save_values, snapshot, target_states


def output_view(backend: OutputReader, detected):
    native_settings = getattr(backend, "native_settings", None)
    return {"detected": detected, "current": snapshot(detected),
            "compositor": backend.id, "mirror": backend.mirror_view(detected),
            "capabilities": {"edit": backend.can_edit, "mirrorMode": backend.mirror_mode,
                             "persist": getattr(backend, "persistent", backend.can_edit),
                             "vrrEdit": getattr(backend, "can_edit_vrr", backend.can_edit),
                             "vrrPolicies": getattr(backend, "vrr_policies", ()),
                             **({"outputToggle": False} if not getattr(backend, "can_toggle_outputs", True)
                                else {}),
                             **({"nativeSettings": native_settings,
                                  "nativeSettingsAvailable": backend.native_settings_available}
                                if native_settings else {})},
            "profileFile": backend.profile_file}


class Session:
    def __init__(self, backend: DisplayBackend | None = None):
        self.backend = backend if backend is not None else select_backend()
        if not self.backend.can_edit:
            raise ValueError("This display backend is read-only")
        self.path = Path(os.environ["XDG_RUNTIME_DIR"]) / ("display-manager-" + hashlib.sha256(
            self.backend.session_key.encode()).hexdigest()[:16])
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.backend.bind_runtime(self.path)
        self.marker = self.path / "pending.json"
        self.status = self.path / "status.json"
        self.saved = self.path / "saved.json"

    def detect(self):
        return self.backend.outputs()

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
            return self.backend.config_matches(pending["files"])
        except (OSError, ValueError):
            return False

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
            self.backend.after_restore_files(pending)
            detected = self.detect()
            current = snapshot(detected)
            wanted = {name: state for name, state in pending["before"].items()
                      if name in detected and identity(detected[name]) == pending["identities"][name]}
            self.backend.adjust_restore(wanted, pending)
            affected = [name for name, state in wanted.items() if not matches({name: state}, current)]
            failures.extend(self.backend.apply(wanted, current, affected, best_effort=True))
            restored = self.detect()
            active = snapshot(restored)
            if not matches(wanted, active):
                failures.append("The compositor did not restore all available displays")
            if self.backend.mirror_mode == "window" and "mirrorBefore" in pending:
                matching = {name for name in wanted if name in active and active[name]["enabled"]}
                self.backend.apply_window_mirror(eligible(pending["mirrorBefore"], matching), restored)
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
        return {**output_view(self.backend, detected), "pending": public_pending,
                "saved": json.loads(read(self.saved)) if self.saved.exists() else {},
                **(json.loads(read(self.status)) if self.status.exists() else {"status": "ready"})}

    def stage_rollback(self):
        # The plugin store can replace its checkout while the timer is armed.
        source = Path(__file__).resolve().parent
        rollback = self.path / "rollback"
        rollback.mkdir(mode=0o700, exist_ok=True)
        package = rollback / "backend"
        package.mkdir(mode=0o700, exist_ok=True)
        for module in source.glob("*.py"):
            if module.name != "canvas.py":
                atomic(package / module.name, read(module))
        entry = rollback / "display_manager.py"
        atomic(entry, read(source.parent / entry.name))
        return entry

    def preview(self, edits, *, profile=False, duplication=None, mirror_action=False) -> bool:
        if self.pending():
            raise ValueError("A preview is already in progress")
        detected = self.detect()
        before, desired = target_states(detected, edits, check_layout=False)
        mirror_before = self.backend.duplication(detected)
        enabled_after = {name for name, state in desired.items() if state["enabled"]}
        mirror_after = (self.backend.check_group(duplication, enabled_after) if profile or mirror_action
                        else eligible(mirror_before, enabled_after))
        self.backend.prepare_layout(desired, mirror_after, before, edits)
        changed = self.backend.changed(before, desired)
        if not changed and mirror_after == mirror_before:
            return False
        changes = {name: desired[name] for name in changed}
        persisted = {name: save_values(state, before[name], detected[name]) for name, state in changes.items()}
        approvals, files = self.backend.stage_config(changes, persisted, detected)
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
            command("systemd-run", "--user", "--quiet", f"--unit={unit}", "--on-active=15s",
                    "--timer-property=AccuracySec=100ms",
                    *(f"--setenv={key}={os.environ[key]}" for key in self.backend.timer_env if os.environ.get(key)),
                    sys.executable, str(rollback_entry), "timeout", transaction)
            armed = True
            self.backend.apply(desired, before, changed)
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
            if self.backend.mirror_mode == "window" and (
                    pending.get("profile") or pending.get("mirrorBefore") != pending.get("mirrorAfter")):
                self.backend.apply_window_mirror(pending.get("mirrorAfter"), self.detect())
            if saved:
                atomic(self.saved, json.dumps(saved))
            self.finish(pending, "saved")
        except Exception:
            self.restore(pending)
            raise
        finally:
            self.stop_timer(pending)

    def write_layout(self, pending):
        def record(writes):
            pending["writes"] = writes
            self.record(pending)

        return self.backend.persist(pending, record)


def main(action, raw=None):
    backend = select_backend()
    if not backend.can_edit:
        if action != "view":
            raise ValueError("This display backend is read-only")
        return {**output_view(backend, backend.outputs()), "pending": None, "status": "ready"}
    session = Session(backend)
    if action != "timeout":
        session.backend.check_ready()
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
            if session.backend.mirror_mode == "none":
                raise ValueError("Display duplication is unavailable")
            if pending:
                raise ValueError("Finish confirming the display settings before starting a mirror")
            request = json.loads(raw)
            targets = request.get("targets", [request.get("target")])
            detected = session.detect()
            if session.backend.duplication(detected):
                raise ValueError("Stop the active duplication before selecting a new group")
            group = {"source": request["source"], "targets": targets}
            if session.backend.mirror_mode == "native":
                session.preview({request["source"]: {"enabled": True}}, duplication=group, mirror_action=True)
            else:
                session.backend.apply_window_mirror(group, detected)
        elif action == "mirror-stop":
            if session.backend.mirror_mode == "none":
                raise ValueError("Display duplication is unavailable")
            if pending:
                raise ValueError("Finish confirming the display settings before stopping duplication")
            if session.backend.mirror_mode == "native":
                group = session.backend.duplication(session.detect())
                if group:
                    session.preview({group["source"]: {"enabled": True}}, mirror_action=True)
            else:
                session.backend.stop_window_mirror()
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
            select_backend().events()
        elif sys.argv[1] == "hypr-template":
            backend = select_backend()
            template = getattr(backend, "template", None)
            if template is None:
                raise ValueError("Run this command inside the target Hyprland session")
            print(template(sys.argv[2:]), end="")
        else:
            print(json.dumps(main(*sys.argv[1:]), ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
