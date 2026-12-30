# Wallbeat (`wallbeat`)

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![GTK4 Layer-Shell](https://img.shields.io/badge/GTK4-wlr--layer--shell-4A86CF?style=for-the-badge&logo=gtk&logoColor=white)](#key-features)
[![Hyprland & Wayland](https://img.shields.io/badge/Hyprland-Wayland%20Native-1F2937?style=for-the-badge)](#hyprland-setup)
[![Audio: mpv / yt-dlp](https://img.shields.io/badge/Audio-mpv%20%2F%20yt--dlp%20%2F%20MPRIS2-003B57?style=for-the-badge)](#key-features)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/Airless-KV/wallbeat/ci.yml?branch=main&style=for-the-badge&logo=githubactions&logoColor=white&label=CI)](https://github.com/Airless-KV/wallbeat/actions/workflows/ci.yml)

Native Wayland (**GTK4 + `gtk4-layer-shell`**) rotating wallpaper carousel and **1:1 wallpaper-to-song music player** for **Hyprland**, styled in **Oxocarbon Dark** to blend natively with [Noctalia Shell](https://github.com/Airless-KV/dotfiles) and modern Hyprland rices.

Instead of treating wallpapers and music as separate tools, `wallbeat` ties every image, GIF, or video in `~/Pictures/Wallpapers` directly to a **local audio file**, its **own embedded video audio**, a **YouTube / YouTube Music URL**, or a **Spotify URI** — keeping your desktop 100% clean until you summon the slanted parallelogram picker (`Super + Alt + Left/Right`), the auto-hiding Oxocarbon control tray (`Super + M`), or the Wallpaper Manager (`Super + Shift + M`).

![Wallbeat Oxocarbon Control Tray](docs/control-tray.jpg)

![Wallbeat Slanted Parallelogram Carousel](docs/carousel-picker.jpg)

---

## How It Works

```text
+---------------------------+   <1ms Unix IPC   +-----------------------------+
| Hyprland Keybinds / CLI   | ----------------> |      wallbeatd (GTK4)       |
| wallbeat-ipc / wallbeat   |                   | Single GLib loop + MPRIS2   |
+---------------------------+                   +------+-------+-------+------+
                                                       |       |       |
                   +-----------------------------------+       |       +-------------------------------+
                   v                                           v                                       v
  +---------------------------------+         +---------------------------------+     +-------------------------------+
  |     Layer 0 (background)        |         |  Layer 1 (bottom) / Layer 3     |     |       Playback Backends       |
  | Noctalia / awww / hyprpaper     |         | Auto-hide Oxocarbon Controls,   |     | Headless mpv IPC (local,      |
  | + muted mpvpaper (GIFs/videos)  |         | Slanted Carousel & Pair Grid    |     | video-audio, yt-dlp) + Spotify|
  +---------------------------------+         +---------------------------------+     +-------------------------------+
```

Opened applications always take visual precedence: normal windows render above Layer 0 (`background`) and Layer 1 (`bottom`), while the controls only rise to Layer 3 (`overlay`) when summoned with `Super + M` and automatically drop back down after 4 seconds untouched before hiding completely after 30 seconds.

---

## Key Features

- **Slanted Parallelogram Carousel Picker (`Super + Alt + Left / Right`)**:
  - Full-width 60 FPS Cairo slanted-slice wallpaper strip (`Layer 3 overlay`) with `PangoCairo` full CJK / Japanese / emoji font fallback.
  - Hold-to-repeat arrow scrolling powered by a sub-millisecond native C IPC binary (`wallbeat-ipc`) and off-thread pre-decoded `440×400` PNG Cairo surfaces (`0 ms` main-thread decoding inside draw).
  - Live debounced wallpaper preview while browsing without interrupting your current track; **1.5 s dwell auto-confirm** (keyboard highlight or mouse hover), `Enter` / click to confirm immediately, or `Esc` to cancel and restore.
  - Switching to a different paired wallpaper while music is playing transitions straight to that wallpaper's song upon exit.
- **Two-Stage Auto-Hiding Oxocarbon Control Tray (`Super + M`)**:
  - Starts hidden for an unobstructed desktop; never auto-plays music on wallpaper rotation until explicitly prompted.
  - `Super + M` starts the current wallpaper's paired song (or shows a `No song paired` toast) and brings the controls up to `Layer 3 (overlay)`.
  - Untouched for **4 s** → drops in place behind open windows (`Layer 1 bottom`); untouched for **30 s** → hides completely while music continues playing.
  - Symmetrical Noctalia-matched layout: interactive **click/drag seekable waveform visualizer**, unified low-opacity **Prev / Next art preview cards**, pixel-centered bundled **Lucide-style SVG icons**, and an independent **`mpv` volume slider** centered below Play/Pause.
- **Wallpaper Manager & In-UI Song Pairer (`Super + Shift + M`)**:
  - Searchable thumbnail grid with per-wallpaper **`Pair`** drawer supporting local files (`~/Music/Wallpapers`), YouTube / YouTube Music URLs (with automatic `yt-dlp` title/artist resolution and optional `.opus` offline caching), Spotify URIs, and embedded video audio.
- **Hybrid Static + GIF / Video Wallpaper Engine**:
  - Static images (`.png`, `.jpg`, `.jpeg`, `.webp`, `.avif`) via **`noctalia msg wallpaper-set`**, with automatic fallback to **`awww` / `swww`** or **`hyprpaper`**.
  - Animated **GIFs & videos** (`.gif`, `.mp4`, `.webm`, `.mkv`, `.mov`) via hardware-accelerated muted **`mpvpaper`** (extracts an `ffmpeg` poster frame for lockscreen blur sync, and automatically pauses video GPU decoding whenever tiled/fullscreen windows cover the desktop).
- **Smart Auto-Pairing & Live Rename Migration**:
  - Pairing priority: (1) `~/.config/wallbeat/playlist.toml` override → (2) matching filename stem in `~/Music/Wallpapers` → (3) embedded audio stream inside a video wallpaper (always muted when idle; plays on `Super + M`).
  - Live `Gio.FileMonitor` watching (`WATCH_MOVES`) + normalized stem migration preserves pairings when you rename files or change extensions (e.g. `Monitoring.jpg` → `Monitoring.png`, `Envy baby.jpg` → `EnvyBaby.jpg`).
- **Native MPRIS2 & System Integration**:
  - Exposes `org.mpris.MediaPlayer2.wallbeat` over D-Bus so status-bar media widgets (Noctalia, Waybar, AGS) and hardware `XF86AudioPlay/Next/Prev` keys control Wallbeat directly.
  - Uninterrupted multi-audio mixing (never auto-pauses when games or browsers play audio), plus immediate hard-stop on lockscreen / suspend via `org.freedesktop.login1`.

---

## Project Structure

```text
wallbeat/
├── LICENSE                                      # MIT License
├── pyproject.toml                               # Python project metadata & entrypoints
├── install.sh                                   # Installs launchers & compiles native wallbeat-ipc
├── README.md                                    # Project documentation
├── docs/
│   ├── control-tray.jpg                         # Centered Oxocarbon control tray screenshot
│   └── carousel-picker.jpg                      # Slanted parallelogram carousel screenshot
├── native/
│   └── wallbeat_ipc.c                           # <1ms C Unix-socket trigger for repeating keybinds
├── packaging/
│   └── hyprland/
│       ├── hyprland.conf.example                # Standard hyprland.conf autostart & keybinds
│       └── hyprlua.lua.example                  # Hyprland Lua (hyprlua) autostart & keybinds
├── tests/
│   └── test_core.py                             # Unit tests for config, rename migration & state machine
└── wallbeat/
    ├── models.py                                # Slide, AppConfig, PlaybackState & PanelVisibility
    ├── config.py                                # TOML persistence, folder scanner & rename migration
    ├── controller.py                            # Pure state machine (decoupled from GTK)
    ├── daemon.py                                # Single-loop Gtk.Application, Unix IPC & watchers
    ├── wallpaper.py                             # Hybrid Noctalia/swww/hyprpaper + mpvpaper + PNG cache
    ├── mpris_server.py                          # Native org.mpris.MediaPlayer2.wallbeat D-Bus service
    ├── hypr_watch.py                            # Hyprland desktop-covered & login1 lock/suspend hooks
    ├── cli.py                                   # CLI client, YouTube playlist importer & pair helper
    ├── players/
    │   ├── base.py                              # Unified player interface
    │   ├── mpv_backend.py                       # Headless mpv JSON IPC (local, video-audio, yt-dlp)
    │   └── spotify.py                           # Spotify URI & playerctl MPRIS bridge
    └── ui/
        ├── carousel.py                          # 60 FPS Cairo + PangoCairo slanted parallelogram picker
        ├── controls.py                          # Centered Noctalia-matched Oxocarbon control tray
        ├── visualizer.py                        # Interactive Cairo seekable waveform timeline
        ├── icons.py                             # Bundled monochrome Lucide-style SVG icon cache
        ├── dock_window.py                       # Layer 1 (bottom) desktop instance
        ├── hud_window.py                        # Layer 3 (overlay) pull-up HUD
        ├── selector.py                          # Layer 3 (overlay) Wallpaper Manager + Pair drawer
        ├── toast.py                             # Layer 3 (overlay) status pill
        ├── layer_helper.py                      # gtk4-layer-shell & single-monitor targeting helpers
        └── style.css                            # Oxocarbon Dark stylesheet
```

---

## Quick Start

Requires Python 3.11+, GTK4, `gtk4-layer-shell`, `mpv`, `mpvpaper`, `yt-dlp`, `playerctl`, `ffmpeg`, `gcc`, and one static wallpaper backend (`noctalia`, `awww`/`swww`, or `hyprpaper`).

### 1. Install Dependencies (Arch / CachyOS)

```bash
sudo pacman -S --needed \
  gtk4 gtk4-layer-shell python-gobject python-cairo \
  mpv mpvpaper yt-dlp playerctl ffmpeg gcc
```

### 2. Install Wallbeat

```bash
git clone https://github.com/Airless-KV/wallbeat.git
cd wallbeat
./install.sh
```

Drop wallpapers (images, GIFs, or videos) into `~/Pictures/Wallpapers` and optional matching local songs into `~/Music/Wallpapers`, then start the daemon:

```bash
nohup ~/.local/bin/wallbeatd >/tmp/wallbeatd.log 2>&1 &
```

To remove installed launchers from `~/.local/bin` (leaves your wallpapers, music, and config intact):

```bash
./install.sh --uninstall
```

---

## Keybindings

- **`Super + M` (idle):** Start playing the current wallpaper's paired song & pull controls up to `Layer 3 (overlay)`
- **`Super + M` (playing / paused):** Pull controls up over open apps (drops to `Layer 1` after 4 s untouched, hides after 30 s) • `Esc` drops immediately • `Space` Play/Pause • `←`/`→` seek ±5 s
- **`Super + Shift + M`:** Open Wallpaper Manager grid & inline **Pair** song drawer • Click / `Enter` switches & closes • `/` search • `Esc` close
- **`Super + Alt + Left` / `Right`:** Open & slide the slanted parallelogram carousel (hold to repeat) • Pause or hover **1.5 s** / `Enter` / click to confirm • `Esc` cancels & restores

---

## Common CLI Commands

```bash
# Inspect daemon state, current slide, and adjacent previews
wallbeat status

# Pair a wallpaper with a YouTube / YouTube Music URL (optional local .opus cache)
wallbeat pair "Monitoring.png" youtube "https://music.youtube.com/watch?v=OjoLYGcbJcI" --cache

# Pair a wallpaper with a local file or Spotify track URI
wallbeat pair "rain.png" local ~/Music/Wallpapers/rain.flac
wallbeat pair "lofi.jpg" spotify "spotify:track:..."

# Bulk-pair tracks from a YouTube playlist onto unpaired wallpapers
wallbeat import-yt "https://www.youtube.com/playlist?list=..." --cache

# Transport & playback controls
wallbeat super-m
wallbeat volume 60
wallbeat seek -10
wallbeat toggle-shuffle
wallbeat toggle-loop
wallbeat reload
```

---

## Hyprland Setup

See ready-to-copy autostart and keybind examples under `packaging/hyprland/`:

- Standard `hyprland.conf`: [packaging/hyprland/hyprland.conf.example](packaging/hyprland/hyprland.conf.example)
- Hyprland Lua (`hyprlua`): [packaging/hyprland/hyprlua.lua.example](packaging/hyprland/hyprlua.lua.example)

---

## Running Tests

```bash
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

---

## Troubleshooting

- **Keybinds do nothing in Hyprland**: Hyprland's UWSM/systemd environment often omits `~/.local/bin` from `$PATH`. Always invoke `~/.local/bin/wallbeat-ipc` and `~/.local/bin/wallbeatd` by full path as shown in `packaging/hyprland/`.
- **Daemon does not launch from `exec-once` / `hyprlua`**: Avoid leading `[` characters in Hyprland `exec` lines (Hyprland parses `[ ... ]` as window rules). Use `sleep 2 && $HOME/.local/bin/wallbeatd >/tmp/wallbeatd.log 2>&1` and check `/tmp/wallbeatd.log` for diagnostics.
- **Layer-shell warning on startup**: Ensure `gtk4-layer-shell` is installed; `~/.local/bin/wallbeatd` automatically preloads `/usr/lib/libgtk4-layer-shell.so` before GTK initializes.

---

## License

Licensed under the [MIT License](LICENSE).
