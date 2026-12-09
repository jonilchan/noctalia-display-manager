# Display backend architecture

1. **Noctalia UI** (`ui/`) renders displays and sends the existing JSON actions through `display_manager.py`. It reads the normalized output model, `capabilities.mirrorMode`, and `profileFile`; it does not select a compositor or construct its commands.
2. **Shared display service** (`backend/display_manager.py`, `state.py`, `interface.py`) validates edits, serializes preview/keep/restore, reconciles the observed state, and owns the 15-second timeout. The timer runs a private copy of the backend so it can still restore the layout after a plugin update.
3. **Compositor adapters** implement `DisplayBackend`. Niri (`niri.py`) uses IPC, KDL and a `wl-mirror` fallback; Hyprland (`hyprland_adapter.py`, `hyprland.py`) uses native duplication and a separate managed Lua file. The registry lives in `backends.py`.

## Adding an adapter

- Register explicit session detection and a stable session key. An unrecognized session must fail closed; do not use only the presence of a CLI binary. Keep the existing keys and profile filenames when adding other adapters.
- Normalize endpoints in `outputs()`: connector name, hardware identity fields, advertised modes (refresh rate in millihertz), selected mode index and logical geometry. Report disabled or unavailable modes explicitly. Use per-output VRR and custom-mode fields rather than assuming features from the compositor name.
- Separate preflight from mutation. `stage_config` validates destinations and captures fingerprints without writing. `apply` changes live output state; `persist` revalidates the fingerprint and records each backup before replacing a file. The shared service verifies the observed result and rolls back on failure.
- Declare duplication as `none`, `window` (runtime only), or `native` (part of the preview). Do not claim support or persist settings before the adapter can independently restore them. Include every compositor environment value needed by the rollback process in `timer_env`.
- Keep runtime code in the flat `backend/` package so it is included in the rollback copy. Add fixtures for output mapping and command differences, then test preview, cancel, timeout, persistence and hotplug on a real session.

Umbriel defaults to the read-only `OutputReader` contract. The opt-in writable adapter uses `wlr-randr` to test and apply a batch, and the [Umbriel IPC](https://docs.noctalia.dev/umbriel/ipc/) for inventory, events and read-back. Editing is exposed only when the IPC socket refers to the active standard Wayland session. Confirmed writes are session-only unless a dedicated managed TOML include has been explicitly enrolled. That include is validated, backed up, and verified against effective configuration; runtime overrides and the main configuration are not changed. VRR uses Umbriel policy overrides and a distinct instantaneous adaptive-sync status. Window duplication shares the scoped mirror lifecycle and verifies fullscreen target placement using Umbriel window inventory.

Sway uses its native IPC through `swaymsg` for inventory and output events. It verifies replacement heads before disabling an existing output; the common transaction handles confirmation and rollback. Files are not persisted; saved profiles live in Noctalia data. Scroll is deliberately detected separately and is not enabled by the Sway adapter.
