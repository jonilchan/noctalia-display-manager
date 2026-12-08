# Noctalia Display Manager

Manage Niri displays from a Noctalia panel. Choose an advertised mode, change scale or rotation, enable or disable an output, or place displays using logical coordinates. VRR appears on outputs that report support.

![Display Manager with two example outputs in nested Noctalia](panel.png)

[Preview countdown screenshot](preview.png)

## Plugin

Plugin ID: `jonilchan/noctalia-display-manager`.

- `panel`: display settings, topology and preview confirmation.
- `open`: control-center shortcut that toggles the panel.
- `service`: listens for output events and manages previews.

## Requirements

- `niri` 25.11 or newer. Development and nested testing use Niri 26.04.
- Noctalia 5 with plugin API 43 or newer. Development uses Noctalia 5.6.0.
- `python3` 3.10 or newer and a working systemd user manager with `systemd-run` and `systemctl`.

Run Noctalia inside the Niri session so that it inherits `NIRI_SOCKET`. If Niri starts with a nondefault configuration, export `NIRI_CONFIG` in the environment that starts Noctalia.

## Install

Add the directory containing the `noctalia-display-manager` checkout as a local path source and enable the plugin.

```sh
noctalia msg plugins source add display-dev path /path/to/parent-directory
noctalia msg plugins enable jonilchan/noctalia-display-manager
noctalia msg panel-toggle jonilchan/noctalia-display-manager:panel
```

You can also place the checkout at `$XDG_DATA_HOME/noctalia/plugins/noctalia-display-manager` (typically under `~/.local/share`) and enable it under **Settings → Plugins**. To add the tile, open the control-center shortcut settings and choose **Display Manager**.

## Usage

In **Displays**, select an output from the arrangement or the selector, edit its settings, and choose **Preview changes** in the toolbar. The **Profiles** tab holds built-in and saved configurations. When aligning displays, positions use logical pixels and the selected direction places the display against the reference output's leading edge. The panel diagram summarizes the currently active layout.

Choose **Keep and save** within 15 seconds to persist the settings. **Restore** reverts the preview immediately. The user timer can restore the session even after closing Noctalia. If the driver or compositor loses IPC, recovery may require a TTY.

Profiles support internal-only, external-only, extended, and user-saved arrangements. Apply a profile to preview it first. An unmatched output keeps its current settings. VRR uses the standard enabled and disabled modes.

An optional Niri keybind can be added by hand.

```kdl
binds {
    Mod+Shift+M { spawn "noctalia" "msg" "panel-toggle" "jonilchan/noctalia-display-manager:panel"; }
}
```

## Files

- Settings are written to the matching `output` blocks in `$NIRI_CONFIG` or the default `$XDG_CONFIG_HOME/niri/config.kdl` and its includes. A new block requires approval of the destination displayed in the panel.
- A `.display-manager-<transaction>.bak` backup is created next to each edited file before replacement.
- Profiles are stored in `profiles.json` under Noctalia's plugin data directory.
- The timer and preview use a private per-session directory in `$XDG_RUNTIME_DIR`.

See [verification.md](verification.md) for the test matrix and hardware coverage.

## Development

```sh
python3 -m unittest discover -s tests -v
noctalia plugins lint .
```

The standalone source contains English and Simplified Chinese translations. Follow the upstream translation workflow when preparing a community submission.

MIT licensed.
