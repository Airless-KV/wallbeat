"""Hybrid static + GIF/video wallpaper engine (Noctalia + mpvpaper + thumbnails)."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from wallbeat.config import CAROUSEL_DIR, POSTER_DIR, THUMB_DIR, VIDEO_MPV_SOCKET
from wallbeat.models import MediaType, Slide

log = logging.getLogger(__name__)


def _file_hash(path: Path) -> str:
    try:
        st = path.stat()
        raw = f"{path}:{st.st_mtime_ns}:{st.st_size}".encode("utf-8")
    except OSError:
        raw = str(path).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


def get_monitors() -> tuple[list[str], str]:
    """Return (all_monitor_names, primary_or_focused_monitor)."""
    try:
        proc = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            mons = json.loads(proc.stdout)
            names = [m["name"] for m in mons if m.get("name")]
            focused = next((m["name"] for m in mons if m.get("focused")), "")
            primary = focused or (names[0] if names else "eDP-1")
            return names or ["eDP-1"], primary
    except Exception as exc:
        log.debug("Failed to query hyprctl monitors: %s", exc)
    return ["eDP-1"], "eDP-1"


def generate_thumbnail(slide: Slide, width: int = 320, height: int = 180) -> Path | None:
    """Synchronously create or reuse a cached 16:9 thumbnail for a slide."""
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    out = THUMB_DIR / f"{_file_hash(slide.wallpaper_path)}.jpg"
    if out.exists() and out.stat().st_size > 0:
        slide.thumbnail_path = out
        return out

    src = slide.wallpaper_path
    if not src.exists():
        return None

    # Use ffmpeg for uniform high-quality aspect-fill scaling across images, GIFs, and videos
    if shutil.which("ffmpeg"):
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-q:v",
            "4",
            str(out),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=8, check=False)
            if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
                slide.thumbnail_path = out
                return out
        except Exception as exc:
            log.debug("ffmpeg thumbnail failed for %s: %s", src, exc)

    # Fallback: copy static image directly if thumbnail generation failed
    if slide.media_type == MediaType.IMAGE:
        slide.thumbnail_path = src
        return src
    return None


def generate_carousel_png(slide: Slide, width: int = 440, height: int = 400) -> Path | None:
    """Create or reuse a cached 440x400 PNG for zero-copy C Cairo loading in the slanted carousel."""
    CAROUSEL_DIR.mkdir(parents=True, exist_ok=True)
    out = CAROUSEL_DIR / f"{_file_hash(slide.wallpaper_path)}.png"
    if out.exists() and out.stat().st_size > 0:
        slide.carousel_png_path = out
        return out

    src = slide.wallpaper_path
    if not src.exists():
        return None

    if shutil.which("ffmpeg"):
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-compression_level",
            "3",
            str(out),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=8, check=False)
            if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
                slide.carousel_png_path = out
                return out
        except Exception as exc:
            log.debug("ffmpeg carousel PNG failed for %s: %s", src, exc)
    return None


def generate_poster(slide: Slide) -> Path | None:
    """Extract a full-resolution static poster frame from a GIF/video for Noctalia lockscreen sync."""
    if slide.media_type == MediaType.IMAGE:
        slide.poster_path = slide.wallpaper_path
        return slide.wallpaper_path

    POSTER_DIR.mkdir(parents=True, exist_ok=True)
    out = POSTER_DIR / f"{_file_hash(slide.wallpaper_path)}.jpg"
    if out.exists() and out.stat().st_size > 0:
        slide.poster_path = out
        return out

    if not shutil.which("ffmpeg"):
        return None

    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(slide.wallpaper_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out),
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
            slide.poster_path = out
            return out
    except Exception as exc:
        log.warning("Poster extraction failed for %s: %s", slide.wallpaper_path, exc)
    return None


class WallpaperEngine:
    """Coordinates static Noctalia wallpapers and animated mpvpaper GIF/video wallpapers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mpvpaper_proc: subprocess.Popen[bytes] | None = None
        self._active_video_path: Path | None = None
        self._video_paused = False
        self._apply_seq = 0

    def apply_async(
        self,
        slide: Slide,
        on_done: Callable[[Slide], None] | None = None,
    ) -> None:
        """Apply wallpaper on a worker thread so GTK UI never stutters."""
        with self._lock:
            self._apply_seq += 1
            seq = self._apply_seq

        def _worker() -> None:
            self._apply_sync(slide, seq)
            if on_done:
                on_done(slide)

        threading.Thread(target=_worker, daemon=True, name="wallbeat-wp").start()

    def _is_stale(self, seq: int) -> bool:
        with self._lock:
            return seq != self._apply_seq

    def _apply_sync(self, slide: Slide, seq: int) -> None:
        if not slide.wallpaper_path.exists():
            log.warning("Wallpaper missing: %s", slide.wallpaper_path)
            return

        if slide.media_type == MediaType.IMAGE:
            self.stop_video()
            if self._is_stale(seq):
                return
            self._set_static_wallpaper(slide.wallpaper_path)
        else:
            # 1. Sync a static poster frame so lockscreen blur & greeter match
            poster = generate_poster(slide)
            if self._is_stale(seq):
                return
            if poster is not None:
                self._set_static_wallpaper(poster)
            if self._is_stale(seq):
                return
            # 2. Render live muted GIF/video wallpaper via mpvpaper across all monitors
            self._start_or_switch_video(slide.wallpaper_path)

    def _set_static_wallpaper(self, path: Path) -> None:
        """Apply a static wallpaper via Noctalia, falling back to awww/swww or hyprpaper."""
        if shutil.which("noctalia"):
            try:
                subprocess.run(
                    ["noctalia", "msg", "wallpaper-set", str(path)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                return
            except Exception as exc:
                log.warning("noctalia wallpaper-set failed: %s", exc)

        for swww_bin in ("awww", "swww"):
            if shutil.which(swww_bin):
                try:
                    subprocess.run(
                        [swww_bin, "img", str(path), "--transition-type", "fade", "--transition-duration", "0.4"],
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                    return
                except Exception as exc:
                    log.warning("%s img failed: %s", swww_bin, exc)

        if shutil.which("hyprctl") and shutil.which("hyprpaper"):
            try:
                subprocess.run(
                    ["hyprctl", "hyprpaper", "preload", str(path)],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
                subprocess.run(
                    ["hyprctl", "hyprpaper", "wallpaper", f",{path}"],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
                return
            except Exception as exc:
                log.warning("hyprpaper fallback failed: %s", exc)

        log.warning("No supported static wallpaper backend found (noctalia, awww/swww, or hyprpaper)")

    def _start_or_switch_video(self, video_path: Path) -> None:
        if not shutil.which("mpvpaper"):
            log.warning("mpvpaper not installed; displaying static poster frame only")
            return

        with self._lock:
            running = self._mpvpaper_proc is not None and self._mpvpaper_proc.poll() is None

        if running and self._send_video_ipc({"command": ["loadfile", str(video_path), "replace"]}):
            with self._lock:
                self._active_video_path = video_path
            if self._video_paused:
                self._send_video_ipc({"command": ["set_property", "pause", True]})
            return

        self.stop_video()
        VIDEO_MPV_SOCKET.parent.mkdir(parents=True, exist_ok=True)
        try:
            VIDEO_MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass

        mpv_opts = (
            f"--no-audio --loop-file=inf --hwdec=auto --no-osc --no-osd-bar "
            f"--panscan=1.0 --input-ipc-server={VIDEO_MPV_SOCKET}"
        )
        try:
            proc = subprocess.Popen(
                ["mpvpaper", "-l", "background", "-o", mpv_opts, "ALL", str(video_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with self._lock:
                self._mpvpaper_proc = proc
                self._active_video_path = video_path
            # Wait briefly for socket creation if we need to apply paused state
            if self._video_paused:
                for _ in range(15):
                    if VIDEO_MPV_SOCKET.exists():
                        self._send_video_ipc({"command": ["set_property", "pause", True]})
                        break
                    time.sleep(0.05)
        except Exception as exc:
            log.error("Failed to launch mpvpaper: %s", exc)

    def set_video_paused(self, paused: bool) -> None:
        """Pause/resume animated wallpaper GPU decoding (e.g., when covered by windows)."""
        with self._lock:
            if self._video_paused == paused:
                return
            self._video_paused = paused
            running = self._mpvpaper_proc is not None and self._mpvpaper_proc.poll() is None
        if running:
            self._send_video_ipc({"command": ["set_property", "pause", paused]})

    def _send_video_ipc(self, payload: dict) -> bool:
        if not VIDEO_MPV_SOCKET.exists():
            return False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect(str(VIDEO_MPV_SOCKET))
                s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            return True
        except OSError:
            return False

    def stop_video(self) -> None:
        with self._lock:
            proc = self._mpvpaper_proc
            self._mpvpaper_proc = None
            self._active_video_path = None
        if proc is not None and proc.poll() is None:
            self._send_video_ipc({"command": ["quit"]})
            try:
                proc.wait(timeout=0.6)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=0.6)
                except subprocess.TimeoutExpired:
                    proc.kill()
        try:
            VIDEO_MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass

    def shutdown(self) -> None:
        self.stop_video()
