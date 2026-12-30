#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "${BIN_DIR}/wallbeat" "${BIN_DIR}/wallbeatd" "${BIN_DIR}/wallbeat-ipc"
    echo "[✓] Uninstalled wallbeat, wallbeatd, and wallbeat-ipc from ${BIN_DIR}."
    echo "    Your wallpapers, music, and ~/.config/wallbeat/playlist.toml were left untouched."
    exit 0
fi

mkdir -p \
    "${BIN_DIR}" \
    "${HOME}/Pictures/Wallpapers" \
    "${HOME}/Music/Wallpapers" \
    "${HOME}/.config/wallbeat"

cat > "${BIN_DIR}/wallbeat" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${SCRIPT_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m wallbeat.cli "\$@"
EOF

cat > "${BIN_DIR}/wallbeatd" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${SCRIPT_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
if [ -f /usr/lib/libgtk4-layer-shell.so ]; then
    export LD_PRELOAD="/usr/lib/libgtk4-layer-shell.so\${LD_PRELOAD:+:\$LD_PRELOAD}"
fi
exec /usr/bin/python3 -m wallbeat.daemon "\$@"
EOF

chmod +x "${BIN_DIR}/wallbeat" "${BIN_DIR}/wallbeatd"
echo "[✓] Installed CLI & daemon launchers: ${BIN_DIR}/wallbeat, ${BIN_DIR}/wallbeatd"

if command -v gcc >/dev/null 2>&1 && [[ -f "${SCRIPT_DIR}/native/wallbeat_ipc.c" ]]; then
    echo "[*] Compiling native IPC helper (wallbeat-ipc)..."
    gcc -O2 -Wall -Wextra -o "${BIN_DIR}/wallbeat-ipc" "${SCRIPT_DIR}/native/wallbeat_ipc.c"
    echo "[✓] Installed fast IPC binary: ${BIN_DIR}/wallbeat-ipc"
else
    echo "[!] gcc not found — skipping native wallbeat-ipc (you can still use wallbeat CLI)."
fi

echo ""
echo "Ensure required system packages are installed (Arch / CachyOS):"
echo "  sudo pacman -S --needed gtk4 gtk4-layer-shell python-gobject python-cairo mpv mpvpaper yt-dlp playerctl ffmpeg"
echo ""
echo "See packaging/hyprland/ for Hyprland autostart & keybind snippets, then start the daemon:"
echo "  nohup ${BIN_DIR}/wallbeatd >/tmp/wallbeatd.log 2>&1 &"
