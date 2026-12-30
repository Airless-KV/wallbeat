#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="${HOME}/.local/bin"

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "${BIN_DIR}/wallbeat" "${BIN_DIR}/wallbeatd" "${BIN_DIR}/wallbeat-ipc"
    echo "Removed Wallbeat launchers from ${BIN_DIR}."
    echo "Your wallpapers, music, and ~/.config/wallbeat/playlist.toml were left untouched."
    exit 0
fi

mkdir -p "${BIN_DIR}" "${HOME}/Pictures/Wallpapers" "${HOME}/Music/Wallpapers" "${HOME}/.config/wallbeat"

cat > "${BIN_DIR}/wallbeat" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${PROJECT_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m wallbeat.cli "\$@"
EOF

cat > "${BIN_DIR}/wallbeatd" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${PROJECT_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
if [ -f /usr/lib/libgtk4-layer-shell.so ]; then
    export LD_PRELOAD="/usr/lib/libgtk4-layer-shell.so\${LD_PRELOAD:+:\$LD_PRELOAD}"
fi
exec /usr/bin/python3 -m wallbeat.daemon "\$@"
EOF

chmod +x "${BIN_DIR}/wallbeat" "${BIN_DIR}/wallbeatd"

if command -v gcc >/dev/null 2>&1 && [ -f "${PROJECT_DIR}/native/wallbeat_ipc.c" ]; then
    gcc -O2 -Wall -Wextra -o "${BIN_DIR}/wallbeat-ipc" "${PROJECT_DIR}/native/wallbeat_ipc.c"
    echo "Compiled native fast IPC helper: ${BIN_DIR}/wallbeat-ipc"
fi

echo "Installed Wallbeat launchers:"
echo "  ${BIN_DIR}/wallbeat"
echo "  ${BIN_DIR}/wallbeatd"
echo ""
echo "Arch / CachyOS dependencies:"
echo "  sudo pacman -S --needed gtk4 gtk4-layer-shell python-gobject python-cairo mpv mpvpaper yt-dlp playerctl ffmpeg"
