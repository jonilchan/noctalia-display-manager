# Verification

## Tested environment

- Niri 26.04 on Linux Wayland, with a nested Winit output and a separate KDL tree.
- Noctalia 5.6.0 in the nested session, with separate configuration, state, and plugin directories.
- The panel screenshot harness uses a private D-Bus without service auto-activation, separate XDG paths, and disabled theme synchronization.
- The host's eDP and HDMI outputs were queried read-only.

| Check | Result |
| --- | --- |
| Discover the plugin as a local source and open its Noctalia panel | Passed |
| Preview scale 1.25 and leave the included KDL unchanged | Passed |
| Wait for the systemd user unit after closing the panel and stopping nested Noctalia | Passed. The direct Niri IPC readback showed scale 1 before invoking the helper again |
| Keep scale 1.25, update the included output block and restart nested Niri | Passed. The restarted compositor reported scale 1.25 |
| Show the pending preview and countdown in Noctalia | Passed. See the linked countdown screenshot in the README |
| Render the redesigned arrangement, monitor settings and toolbar with two outputs | Passed in nested Noctalia using fixture IPC data |
| Validate a candidate with an output containing both `off` and `scale` | Passed |
| Apply multi-output commands and resolve profile matches on real hardware | Pending |
| Exercise monitor hotplug, VRR hardware, and Niri 25.11 | Pending |

The automated tests cover fractional geometry, exact refresh formatting, overlap, the last-output guard, multi-output command ordering, rollback failure isolation, stale timers, top-level includes, ambiguous identifiers, byte-preserving edits, backups, and invalid or concurrently changed configurations.

Run from the plugin directory:

```sh
python3 -m unittest discover -s tests -v
noctalia plugins lint .
```

Run the official community validator from a staging directory whose immediate child is this plugin checkout.
