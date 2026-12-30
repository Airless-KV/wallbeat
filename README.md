# Wallbeat

A native Wayland (**GTK4 + `gtk4-layer-shell`**) rotating wallpaper carousel and **1:1 wallpaper-to-song music player** for **Hyprland**, styled in **Oxocarbon Dark** to match Noctalia Shell and modern Hyprland rices.

Every wallpaper in `~/Pictures/Wallpapers` (static images, GIFs, or videos) can be paired with a **local audio file**, its **own embedded video audio**, a **YouTube / YouTube Music URL**, or a **Spotify track URI**.

---

## Features

- **Slanted Parallelogram Carousel Picker (`Super + Alt + Left / Right`)**
  - Full-width 60 FPS Cairo slanted-slice wallpaper strip (`Layer 3 overlay`) with PangoCairo full CJK/Japanese/emoji support.
  - Hold-to-repeat arrow scrolling via a sub-millisecond native C IPC helper (`wallbeat-ipc`) and pre-decoded C PNG surface caching.
  - Live wallpaper preview while browsing without interrupting your current track; **1.5 s dwell auto-confirm** (keyboard highlight or mouse hover), `Enter` / click to confirm immediately, or `Esc` to cancel.
  - Confirming a new paired wallpaper while music is playing switches straight to its song.
- **Two-Stage Auto-Hiding Oxocarbon Control Tray (`Super + M`)**
  - Starts completely hidden for a 100% unobstructed desktop.
  - Pressing `Super + M` starts the current wallpaper's paired song (never auto-plays unprompted) and pulls the controls **up to `Layer 3 (overlay)`** above open apps.
  - Untouched for **4 s** → drops smoothly in place to **`Layer 1 (bottom)`** behind your apps; untouched for **30 s** → hides completely while music continues playing.
  - Centered Noctalia-matched layout: interactive **click/drag seekable waveform visualizer**, unified low-opacity **Prev / Next art preview cards**, bundled **Lucide-style SVG icons**, and an independent **`mpv` volume slider** directly beneath Play/Pause.
- **Wallpaper Manager & In-UI Song Pairer (`Super + Shift + M`)**
  - Searchable thumbnail grid with per-wallpaper **Pair** drawer (local file chooser, YouTube URL + optional local `.opus` offline caching, Spotify URI, or embedded video audio).
- **Hybrid Static + GIF / Video Wallpaper Engine**
  - Static images (`.png`, `.jpg`, `.webp`, `.avif`) via **`noctalia msg wallpaper-set`**, with automatic fallback to **`awww` / `swww`** or **`hyprpaper`**.
  - Animated **GIFs & videos** (`.gif`, `.mp4`, `.webm`, `.mkv`, `.mov`) via hardware-accelerated muted **`mpvpaper`** (with `ffmpeg` poster frames synced to your static backend for lockscreen blur, and automatic GPU pause whenever windows cover the desktop).
- **Smart Auto-Pairing & Live Rename Tracking**
  - Pairing priority:
    1. Explicit pairing in `~/.config/wallbeat/playlist.toml`
    2. Matching filename stem in `~/Music/Wallpapers` (e.g. `rain.png` ↔ `rain.flac` / `.mp3` / `.opus`)
    3. Embedded audio track inside a video wallpaper (always muted while idle; plays via `mpv` on `Super + M`)
  - Live `Gio.FileMonitor` watching (`WATCH_MOVES`) + stem-based migration preserves pairings even if you rename files or swap extensions (e.g. `Monitoring.jpg` → `Monitoring.png`).
- **Native MPRIS2 & Lockscreen Integration**
  - Publishes `org.mpris.MediaPlayer2.wallbeat` on D-Bus so status-bar media widgets (Noctalia, Waybar, AGS) and hardware `XF86AudioPlay/Next/Prev` keys control Wallbeat directly.
  - Uninterrupted multi-audio mixing (never auto-pauses when games or browsers play audio), and automatic hard-stop on lockscreen / suspend via `org.freedesktop.login1`.

---

## Requirements

### Arch / CachyOS
```bash
sudo pacman -S --needed \
  gtk4 gtk4-layer-shell python-gobject python-cairo \
  mpv mpvpaper yt-dlp playerctl ffmpeg gcc
```

Static wallpaper backend (at least one):
- **Noctalia Shell** (`noctalia`) — primary
- **`awww` / `swww`** or **`hyprpaper`** — automatic fallback

---

## Installation

```bash
git clone https://github.com/Airless-KV/wallbeat.git
cd wallbeat
./scripts/install.sh
```

This creates `~/Pictures/Wallpapers`, `~/Music/Wallpapers`, `~/.config/wallbeat/`, compiles `~/.local/bin/wallbeat-ipc`, and installs `~/.local/bin/wallbeat` and `~/.local/bin/wallbeatd`.

To uninstall launchers (without touching your wallpapers, music, or config):
```bash
./scripts/install.sh --uninstall
```

---

## Hyprland Configuration

> **Note:** Hyprland's default systemd/UWSM `$PATH` often omits `~/.local/bin`, so use explicit `$HOME/.local/bin/...` paths.

### Standard `hyprland.conf`
```ini
# Autostart (2s delay lets your desktop shell initialize first)
exec-once = sleep 2 && $HOME/.local/bin/wallbeatd >/tmp/wallbeatd.log 2>&1

# Keybinds
bind  = SUPER, M, exec, $HOME/.local/bin/wallbeat-ipc super-m
bind  = SUPER SHIFT, M, exec, $HOME/.local/bin/wallbeat-ipc selector
binde = SUPER ALT, Left, exec, $HOME/.local/bin/wallbeat-ipc carousel-prev
binde = SUPER ALT, Right, exec, $HOME/.local/bin/wallbeat-ipc carousel-next
```

### Hyprland Lua (`hyprlua`)
```lua
-- autostart.lua
hl.exec_cmd("sleep 2 && " .. os.getenv("HOME") .. "/.local/bin/wallbeatd >/tmp/wallbeatd.log 2>&1")

-- binds.lua
local wallbeatIpc = os.getenv("HOME") .. "/.local/bin/wallbeat-ipc "
hl.bind("SUPER + M",           hl.dsp.exec_cmd(wallbeatIpc .. "super-m"))
hl.bind("SUPER + SHIFT + M",   hl.dsp.exec_cmd(wallbeatIpc .. "selector"))
hl.bind("SUPER + ALT + Left",  hl.dsp.exec_cmd(wallbeatIpc .. "carousel-prev"), { repeating = true })
hl.bind("SUPER + ALT + Right", hl.dsp.exec_cmd(wallbeatIpc .. "carousel-next"), { repeating = true })
```

---

## Usage & CLI

Drop wallpapers into `~/Pictures/Wallpapers` and optional local songs into `~/Music/Wallpapers`.

| Keybind | Behavior |
| :--- | :--- |
| `Super + M` *(idle)* | Starts the current wallpaper's paired song & pulls controls up (`Layer 3`) |
| `Super + M` *(playing / paused)* | Pulls controls up over apps (auto-drops to `Layer 1` after 4 s, hides after 30 s) |
| `Super + Shift + M` | Opens Wallpaper Manager grid + **Pair** song drawer |
| `Super + Alt + Left / Right` | Opens & slides the slanted carousel (hold to repeat, 1.5 s dwell auto-select) |

```bash
wallbeat status
wallbeat pair "Monitoring.png" youtube "https://music.youtube.com/watch?v=..." --cache
wallbeat import-yt "https://www.youtube.com/playlist?list=..." --cache
wallbeat volume 60
wallbeat seek -10
wallbeat reload
```

---

## Architecture

```text
wallbeat/
├── native/wallbeat_ipc.c     # <1ms C Unix-socket trigger for repeating Hyprland keybinds
├── wallbeat/
│   ├── models.py             # Slide, AppConfig, PlaybackState, PanelVisibility
│   ├── config.py             # TOML config, folder scanner, auto-pairing & rename migration
│   ├── controller.py         # Pure state machine (fully unit-tested, decoupled from GTK)
│   ├── daemon.py             # Single-loop Gtk.Application, Unix IPC, folder monitors
│   ├── wallpaper.py          # Hybrid Noctalia/swww/hyprpaper + mpvpaper + cached PNGs
│   ├── mpris_server.py       # Native org.mpris.MediaPlayer2.wallbeat D-Bus service
│   ├── hypr_watch.py         # Hyprland IPC desktop-covered check & login1 lock/suspend
│   ├── players/
│   │   ├── mpv_backend.py    # Headless mpv IPC (local, video-audio, YouTube + yt-dlp cache)
│   │   └── spotify.py        # Spotify URI + playerctl MPRIS bridge
│   └── ui/
│       ├── carousel.py       # 60 FPS Cairo + PangoCairo slanted parallelogram picker
│       ├── controls.py       # Centered Oxocarbon tray with unified Prev/Next previews
│       ├── visualizer.py     # Interactive Cairo seekable waveform timeline
│       ├── icons.py          # Bundled monochrome Lucide-style SVG icons
│       ├── dock_window.py    # Layer 1 (bottom) desktop instance
│       ├── hud_window.py     # Layer 3 (overlay) pull-up HUD
│       ├── selector.py       # Layer 3 (overlay) Wallpaper Manager + song pairer
│       ├── toast.py          # Layer 3 (overlay) status pill
│       └── style.css         # Oxocarbon Dark stylesheet
└── tests/test_core.py        # Unit test suite
```

---

## License

MIT — see [LICENSE](LICENSE).
