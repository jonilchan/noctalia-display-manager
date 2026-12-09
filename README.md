# Noctalia Display Manager

Manage displays from a Noctalia panel. Choose an advertised mode, change scale or rotation, enable or disable an output, or drag displays into place. The plugin supports Niri and includes an opt-in Hyprland 0.57.2 backend. Umbriel reads displays by default and offers opt-in layout editing and persistence. It supports native VRR policy and optional window-based duplication.

![Arrangement tab with two test displays](docs/screenshots/panel.png)

[Display Settings](docs/screenshots/settings.png) · [Preview countdown](docs/screenshots/preview.png) · [Identify overlay](docs/screenshots/identify.png)

## Plugin

Plugin ID: `jonilchan/noctalia-display-manager`.

- `panel`: display settings, topology and preview confirmation.
- `widget`: status-bar monitor icon that toggles the panel.
- `open`: control-center shortcut that toggles the panel.
- `confirm`: confirmation on active outputs when previewing a profile or changing which displays are enabled.
- `identify`: temporary display number on each enabled output.
- `service`: listens for output events and manages previews.

## Requirements

- Niri 25.11 or newer, or Hyprland 0.57.2 with a Lua configuration. Development and nested testing use Niri 26.04 and Hyprland 0.57.2.
- Noctalia 5 with plugin API 43 or newer. Development uses Noctalia 5.6.0.
- Optional `wl-mirror` 0.18 or newer for Niri display duplication.
- `python3` 3.10 or newer and a working systemd user manager with `systemd-run` and `systemctl`. Install Python Pillow for the draggable arrangement canvas (for example, `python3-pillow` on Fedora).

Run Noctalia inside the Niri session so that it inherits `NIRI_SOCKET`. If Niri starts with a nondefault configuration, export `NIRI_CONFIG` in the environment that starts Noctalia.

### Use Labwc displays

Start Noctalia inside Labwc with `wlr-randr` 0.5 or newer installed. Outputs are read-only by default and refresh when a five-second poll detects a change. With `NOCTALIA_LABWC_EDIT=1` in Noctalia's environment, the plugin tests the whole layout before applying it and uses the same 15-second preview/rollback. Confirming keeps the layout only for the running session. No `rc.xml` or Kanshi file is edited.

Pause Kanshi before enabling display changes. The plugin refuses to write while it sees a same-user Kanshi process rather than trying to take over. This adapter does not expose DPMS, VRR editing, custom modes, or duplication.

### Use Mango displays

Start Noctalia inside Mango with `wlr-randr` 0.5 or newer. The plugin lists displays by default. To edit mode, refresh rate, scale, rotation, and position for active displays, set `NOCTALIA_MANGO_EDIT=1` in Noctalia's Mango session. Edit mode also requires Mango's inherited `MANGO_INSTANCE_SIGNATURE`. Confirmation keeps changes only for that session and does not rewrite `monitor_rule` entries.

Wake and enable all connected outputs before previewing. Mango reports both a sleeping output and a disabled one as disabled in this output protocol, so the plugin does not change enablement or use the built-in screen-switch presets. Saved layout profiles are separate from Labwc. Kanshi blocks edits, and the adapter does not manage mirror, VRR, DPMS, or custom modes.

### Use dwl displays

Start Noctalia inside dwl with `wlr-randr` 0.5 or newer. The session must identify itself as `dwl` through `XDG_CURRENT_DESKTOP` or `XDG_SESSION_DESKTOP`. If the launcher does not set either, set `XDG_CURRENT_DESKTOP=dwl` when starting Noctalia in that session. The stock output-management protocol is used; no dwl window IPC patch is needed.

Inventory is read-only unless `NOCTALIA_DWL_EDIT=1`. With editing enabled you can preview mode, refresh rate, scale, rotation, and position for already-active displays. Wake or enable every connected display first: the stock output apply can reset sleep bookkeeping even for other heads. Confirmation applies only to the session and leaves `config.h` untouched. Output on/off, DPMS, mirroring, VRR edits and custom modes are not exposed.

### Use KDE Plasma Wayland

Start Noctalia inside a Plasma 6 Wayland session with `kscreen-doctor` available. The plugin reads connected outputs, advertised modes, configured VRR policy and existing display duplication. Use **Open KDE Display Settings** when `kcmshell6` and the KScreen settings module are installed. The plugin does not edit KDE output settings: KWin saves an accepted layout as part of applying it, so the plugin cannot provide its own no-write preview for this route. KDE on X11 is not selected.

### Use Sway or Scroll displays

Run Noctalia inside Sway with `swaymsg`, or inside Scroll with `scrollmsg`. The adapter uses `SWAYSOCK` or `SCROLLSOCK` respectively and previews advertised modes, scale, rotation, position, and VRR on supported outputs. Scroll’s standard socket advertised through `SWAYSOCK` also works; profiles and rollback state are separate. It uses the same 15-second timeout and per-compositor profiles. **Keep for this session** does not modify or reload either compositor’s config. After a session restarts, a saved profile can be reapplied from the panel.

Configuration persistence, duplication, custom modes and DPMS edits are not supported by either adapter in this stage.

### Use Umbriel displays

Run Noctalia inside the Umbriel session. Output inventory is read-only by default. To enable edits, install `wlr-randr` and start Noctalia with `NOCTALIA_UMBRIEL_EDIT=1` in the same standard Wayland session as Umbriel. The plugin previews changes and restores them if canceled or left unconfirmed for 15 seconds. Without an include, **Keep for this session** never writes Umbriel's config. Wake sleeping displays before changing the layout.

For persistence, with Python 3.11 or newer, create a new dedicated `noctalia-displays.toml` containing the following first line:

```toml
# Managed by Noctalia Display Manager (Umbriel)
```

List it in the active Umbriel configuration's `[include.optional]` files and set `NOCTALIA_UMBRIEL_MANAGED_FILE` to its absolute path before starting Noctalia. Keep other output rules for the managed connectors out of higher-priority files and runtime overrides. The plugin validates the candidate, backs up the designated include and replaces only that file after confirmation. If Umbriel does not read the expected settings back, the plugin restores the file and attempts to restore the live layout. It never rewrites the main config.

On outputs that expose VRR, **Display Settings** can choose Off, Always, Fullscreen on the active workspace, or Fullscreen on any workspace. The current adaptive-sync activity is shown separately. Preview uses only that output's scoped Umbriel runtime override; managed saves validate and persist the policy before removing the temporary override.

Install `wl-mirror` for **Duplicate**. The plugin verifies a visible fullscreen window on each selected target before keeping its process. This is not native mirroring: changing workspaces may hide the copy. Custom modes and DPMS editing are not managed. Umbriel still needs live session acceptance.

### Enable Hyprland display changes

Start Noctalia inside Hyprland so it inherits `WAYLAND_DISPLAY` and `HYPRLAND_INSTANCE_SIGNATURE`. The plugin can list displays before you enable editing. To grant it control over specific outputs, generate a separate file from a terminal inside the Hyprland session. Replace the connector names with the ones shown by `hyprctl monitors all`.

```sh
(
    set -o noclobber
    python3 /path/to/noctalia-display-manager/display_manager.py hypr-template eDP-1 DP-1 \
        > "${XDG_CONFIG_HOME:-$HOME/.config}/hypr/noctalia-displays.lua"
)
```

Add `require("noctalia-displays")` at the end of your main Hyprland Lua configuration, then run `hyprctl reload`. Give the generated file sole control of the enrolled connectors by removing any other rules that specifically target them. Keep connectors with custom settings such as HDR, ICC or per-output VRR outside the managed file. The plugin reads and writes the generated file and leaves the main Lua configuration under your control.

## Install

Add the directory containing the `noctalia-display-manager` checkout as a local path source and enable the plugin.

```sh
noctalia msg plugins source add display-dev path /path/to/parent-directory
noctalia msg plugins enable jonilchan/noctalia-display-manager
noctalia msg panel-toggle jonilchan/noctalia-display-manager:panel
```

You can also place the checkout at `$XDG_DATA_HOME/noctalia/plugins/noctalia-display-manager` (typically under `~/.local/share`) and enable it under **Settings → Plugins**. To place the status-bar icon, open the **Add Widget** picker under **Settings → Bar → Widgets**, then select **Noctalia Display Manager**. Click its monitor icon to open or close the panel.

For a declarative bar configuration, add `"jonilchan/noctalia-display-manager:widget"` to the desired `start`, `center`, or `end` list.

You can also choose **Display Manager** in the control-center shortcut settings.

## Usage

Open **Arrangement** to drag the numbered displays or set coordinates and alignment. Edges snap together, and overlapping drops are rejected. **Identify** flashes the same numbers on the physical displays.

Open **Display Settings** to choose an output and edit its mode, refresh rate, scale, rotation, or VRR. The **Profiles** tab holds built-in and saved configurations.

Select **Apply** at the bottom of Arrangement or Display Settings to preview the draft on the physical displays.

When a profile or display enablement is previewed, the confirmation appears at the upper right of the active displays. Choose **Keep and save** within 15 seconds to persist the settings. **Restore** reverts the preview immediately. The user timer can restore the session even after closing Noctalia. If the driver or compositor loses IPC, recovery may require a TTY.

Profiles support internal-only, external-only, extended, and user-saved arrangements. Apply a profile to preview it first. An unmatched output keeps its current settings. VRR uses the standard enabled and disabled modes.

An optional Niri keybind can be added by hand.

```kdl
binds {
    Mod+Shift+M { spawn "noctalia" "msg" "panel-toggle" "jonilchan/noctalia-display-manager:panel"; }
}
```

## Duplicate a display

Enable at least two displays, open **Duplicate**, select a source and one or more targets, and click **Start duplication**. Disabling or unplugging a target removes only that target. Losing the source stops the group.

Niri exposes no native output-duplication mode. The plugin opens a fullscreen `wl-mirror` window on each selected target and preserves the source aspect ratio. Switching the target's workspace or entering Overview can hide the mirror. Duplication does not write display settings to KDL.

On Hyprland, Start and Stop preview a native mirror change. Choose **Keep and save** to save the group along with the layout. The first release supports one source and multiple targets.

Saving a custom profile records the active duplication group. Hyprland shows the new group during preview and Niri switches groups on confirmation. Canceling or timing out restores the previous group along with the layout. The built-in profiles restore normal extended or single-display behavior. Displays outside a profile's duplication group remain independent. Reconnect all displays listed in a saved duplication group before applying it.

## Files

- Settings are written to the matching `output` blocks in `$NIRI_CONFIG` or the default `$XDG_CONFIG_HOME/niri/config.kdl` and its includes. A new block requires approval of the destination displayed in the panel.
- A `.display-manager-<transaction>.bak` backup is created next to each edited file before replacement.
- Profiles are stored per compositor under Noctalia's plugin data directory. Niri uses the existing `profiles.json` and Hyprland uses `profiles-hyprland.json`.
- The timer and preview use a private per-session directory in `$XDG_RUNTIME_DIR`.

See [the verification notes](docs/verification.md) for the test matrix and hardware coverage.
See [the display backend architecture](docs/display-backends.md) for the adapter contract.

## Development

- `plugin.toml` is the plugin manifest; it points to the Luau entry scripts in `ui/`.
- `display_manager.py` is the CLI entry point; its implementation, compositor helpers and arrangement canvas live in `backend/`. The rollback timer keeps a self-contained runtime copy of the entry point and the modules it needs.
- `translations/` holds localized text, `tests/` holds Python tests, and `docs/` holds verification notes and screenshots.
- Keep `thumbnail.webp` at the root for the plugin store.

```sh
python3 -m unittest discover -s tests -v
noctalia plugins lint .
```

The standalone source contains English and Simplified Chinese translations. Follow the upstream translation workflow when preparing a community submission.

MIT licensed.
