# Noctalia Display Manager

Inspect and arrange Wayland displays from Noctalia. On backends that allow editing, you can preview modes, refresh rates, scale, rotation and placement before keeping a change. Unconfirmed previews begin rollback when the 15-second window expires.

![Arrangement tab with two test displays](docs/screenshots/panel.png)

[Display Settings](docs/screenshots/settings.png) · [Preview countdown](docs/screenshots/preview.png) · [Identify overlay](docs/screenshots/identify.png)

## Compositor support

| Compositor | What the plugin can change | Duplication | VRR |
| --- | --- | --- | --- |
| [Niri](docs/setup.md#use-niri-displays) | Preview; save to KDL when verified | Fullscreen window copy | View current activity |
| [Hyprland](docs/setup.md#enable-hyprland-display-changes) | Opt-in editing and managed Lua | Native | Not edited |
| [Umbriel](docs/setup.md#use-umbriel-displays) | Read-only by default; opt in to session edits or managed TOML | Fullscreen window copy | Native policy selector |
| [Sway](docs/setup.md#use-sway-or-scroll-displays) | Session-only editing and saved profiles | No | Toggle on supported outputs |
| [Scroll](docs/setup.md#use-sway-or-scroll-displays) | Session-only editing; profiles separate from Sway | No | Toggle on supported outputs |
| [Labwc](docs/setup.md#use-labwc-displays) | Read-only by default; opt in to session edits | No | No editing |
| [Mango](docs/setup.md#use-mango-displays) | Read-only by default; opt-in session edits for awake outputs | No | No editing |
| [dwl](docs/setup.md#use-dwl-displays) | Read-only by default; opt-in session edits for awake outputs | No | No editing |
| [KDE Plasma Wayland](docs/setup.md#use-kde-plasma-wayland) | Read-only; opens native Display Settings | Inspect existing duplication | Inspect configured policy |

This table describes implemented capabilities, not live results for the latest build. See the [hardware testing checklist](docs/verification.md#adapter-capability-matrix) for what still needs hardware testing.

## Install

Use Noctalia 5 with plugin API 43 or newer. Use Python 3.10+ and the systemd user commands `systemd-run` and `systemctl`; the timer uses the systemd user session. Install Pillow for the draggable canvas (`python3-pillow` on Fedora), and `wl-mirror` 0.18 or newer for window duplication on Niri or Umbriel. See [compositor setup](docs/setup.md) for per-backend dependencies and opt-ins.

Add the directory **containing** your `noctalia-display-manager` checkout as a local source:

```sh
noctalia msg plugins source add display-dev path /path/to/parent-directory
noctalia msg plugins enable jonilchan/noctalia-display-manager
noctalia msg panel-toggle jonilchan/noctalia-display-manager:panel
```

Alternatively, put the checkout in `$XDG_DATA_HOME/noctalia/plugins/noctalia-display-manager` (typically under `~/.local/share`) and enable it in **Settings → Plugins**.

Add **Noctalia Display Manager** via **Settings → Bar → Widgets → Add Widget**, or use `"jonilchan/noctalia-display-manager:widget"` in your bar configuration. You can also add **Display Manager** as a Control Center shortcut.

## Use the panel

- **Arrangement:** Drag displays or edit their coordinates. Edges snap and overlapping placements are rejected. **Identify** shows the display numbers on-screen.
- **Display Settings:** Choose an advertised mode and adjust the controls available on your backend. Read-only backends present the detected state instead.
- **Apply:** Start a 15-second preview. Choose **Keep and save** if your backend supports persistence, or **Keep for this session** if it does not. **Restore** cancels immediately. The systemd timer can revert the preview even after Noctalia closes.
- **Profiles:** On editable backends, save layouts in Noctalia and preview them before applying. Built-in screen-switching presets appear only when that backend can enable and disable outputs.
- **Duplicate:** On Niri and Umbriel, `wl-mirror` puts a fullscreen copy on each target; switching its workspace can hide it. On Hyprland, apply and confirm a native mirror layout. KDE shows existing duplication without changing it.

The panel follows Noctalia’s interface language. English is the fallback; select Simplified Chinese in Noctalia’s settings for Chinese labels.

## Development

- `plugin.toml` declares the plugin and its Luau entries under `ui/`.
- `display_manager.py` is the stable CLI; `backend/` contains the shared transaction flow, compositor adapters and canvas.
- `translations/` contains `en.json` and `zh-Hans.json`; `tests/` holds the regression tests; `docs/` holds screenshots, setup and verification.
- Keep `thumbnail.webp` at the plugin root for the Noctalia store.

```sh
python3 -m unittest discover -s tests -v
noctalia plugins lint .
```

See [backend architecture](docs/display-backends.md), [local compositor testing](docs/local-compositor-testing.md), and [verification](docs/verification.md) before adding another adapter. Follow the upstream translation workflow for community submissions.

[MIT license](LICENSE).
