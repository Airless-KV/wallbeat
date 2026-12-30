"""Headless mpv JSON IPC player for local audio, video-audio fallback, and YouTube streams."""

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
from typing import Any

from wallbeat.config import AUDIO_MPV_SOCKET
from wallbeat.players.base import BasePlayer, PlayerCallbacks

log = logging.getLogger(__name__)


def _yt_cache_path(uri: str, cache_dir: Path) -> Path:
    digest = hashlib.sha256(uri.encode("utf-8")).hexdigest()[:16]
    return cache_dir / f"{digest}.opus"


def _find_cached_yt(uri: str, cache_dir: Path) -> Path | None:
    if not cache_dir.exists():
        return None
    digest = hashlib.sha256(uri.encode("utf-8")).hexdigest()[:16]
    for candidate in cache_dir.glob(f"{digest}.*"):
        if candidate.is_file() and candidate.stat().st_size > 0 and not candidate.name.endswith(".part"):
            return candidate
    return None


def _is_junk_title(title: str) -> bool:
    t = title.strip().lower()
    if not t:
        return True
    return (
        t.startswith("http://")
        or t.startswith("https://")
        or t.startswith("watch?v=")
        or "youtube.com/" in t
        or "youtu.be/" in t
    )


def fetch_youtube_track_info(url: str) -> tuple[str, str, float]:
    """Fetch (title, artist, duration) for a single YouTube URL via yt-dlp."""
    if not shutil.which("yt-dlp"):
        return "", "", 0.0
    try:
        proc = subprocess.run(
            ["yt-dlp", "--no-playlist", "--dump-single-json", "--no-warnings", url],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return "", "", 0.0
        data = json.loads(proc.stdout)
        title = str(data.get("track") or data.get("title") or "").strip()
        artist = str(data.get("artist") or data.get("uploader") or data.get("channel") or "").strip()
        if artist.endswith(" - Topic"):
            artist = artist[:-8].strip()
        dur_raw = data.get("duration")
        duration = float(dur_raw) if isinstance(dur_raw, (int, float)) else 0.0
        if _is_junk_title(title):
            title = ""
        return title, artist, max(0.0, duration)
    except Exception as exc:
        log.debug("yt-dlp metadata lookup failed for %s: %s", url, exc)
        return "", "", 0.0


def fetch_youtube_playlist(url: str) -> list[dict[str, str]]:
    """Fetch a YouTube playlist or single video metadata list via yt-dlp --flat-playlist."""
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp is not installed")
    proc = subprocess.run(
        ["yt-dlp", "--flat-playlist", "--dump-single-json", "--no-warnings", url],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "Failed to fetch YouTube metadata")
    data = json.loads(proc.stdout)
    entries = data.get("entries")
    results: list[dict[str, str]] = []
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid_id = entry.get("id") or ""
            track_url = entry.get("url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
            if track_url and not track_url.startswith("http"):
                track_url = f"https://www.youtube.com/watch?v={track_url}"
            if not track_url:
                continue
            results.append(
                {
                    "uri": track_url,
                    "title": str(entry.get("title") or vid_id or "YouTube Track"),
                    "artist": str(entry.get("uploader") or entry.get("channel") or "YouTube"),
                }
            )
    else:
        results.append(
            {
                "uri": str(data.get("webpage_url") or url),
                "title": str(data.get("title") or "YouTube Track"),
                "artist": str(data.get("uploader") or data.get("channel") or "YouTube"),
            }
        )
    return results


class MpvPlayer(BasePlayer):
    """Persistent headless mpv backend using JSON IPC."""

    def __init__(self, callbacks: PlayerCallbacks, socket_path: Path = AUDIO_MPV_SOCKET) -> None:
        super().__init__(callbacks)
        self._socket_path = socket_path
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._reader_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._req_id = 1
        self._closing = False
        self._suppress_end = False
        self._load_gen = 0
        self._position = 0.0
        self._duration = 0.0
        self._volume = 70
        self._pending_seek: float = 0.0
        self._active_uri: str = ""
        self._cache_inflight: set[str] = set()

    def _ensure_started(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._sock is not None:
                return True

        if not shutil.which("mpv"):
            if self.callbacks.on_error:
                self.callbacks.on_error("mpv is not installed")
            return False

        self._cleanup_process()
        self._socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._socket_path.unlink(missing_ok=True)
        except OSError:
            pass

        cmd = [
            "mpv",
            "--idle=yes",
            "--no-video",
            "--no-terminal",
            "--audio-display=no",
            "--ytdl=yes",
            "--ytdl-format=bestaudio/best",
            f"--volume={self._volume}",
            f"--input-ipc-server={self._socket_path}",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            log.error("Failed to start mpv: %s", exc)
            if self.callbacks.on_error:
                self.callbacks.on_error(f"mpv failed to start: {exc}")
            return False

        # Wait up to 2 seconds for mpv's IPC socket
        sock: socket.socket | None = None
        for _ in range(40):
            if proc.poll() is not None:
                break
            if self._socket_path.exists():
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(1.0)
                    s.connect(str(self._socket_path))
                    sock = s
                    break
                except OSError:
                    pass
            time.sleep(0.05)

        if sock is None:
            try:
                proc.terminate()
            except Exception:
                pass
            if self.callbacks.on_error:
                self.callbacks.on_error("Could not connect to mpv IPC socket")
            return False

        with self._lock:
            self._proc = proc
            self._sock = sock
            self._closing = False

        # Observe key playback properties
        self._send_cmd(["observe_property", 1, "time-pos"])
        self._send_cmd(["observe_property", 2, "duration"])
        self._send_cmd(["observe_property", 3, "media-title"])
        self._send_cmd(["observe_property", 4, "metadata"])

        self._reader_thread = threading.Thread(
            target=self._ipc_reader_loop,
            args=(sock,),
            daemon=True,
            name="wallbeat-mpv-ipc",
        )
        self._reader_thread.start()
        return True

    def _send_cmd(self, command: list[Any]) -> bool:
        with self._lock:
            sock = self._sock
            if sock is None:
                return False
            self._req_id += 1
            payload = json.dumps({"command": command, "request_id": self._req_id}) + "\n"
            try:
                sock.sendall(payload.encode("utf-8"))
                return True
            except OSError as exc:
                log.debug("mpv IPC send failed: %s", exc)
                return False

    def _ipc_reader_loop(self, sock: socket.socket) -> None:
        buf = b""
        while True:
            try:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line:
                        self._handle_ipc_line(line)
            except socket.timeout:
                with self._lock:
                    if self._closing or self._sock is not sock:
                        break
                continue
            except OSError:
                break

    def _handle_ipc_line(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return

        event = msg.get("event")
        if event == "property-change":
            name = msg.get("name")
            val = msg.get("data")
            if name == "time-pos" and isinstance(val, (int, float)):
                self._position = max(0.0, float(val))
                if self.callbacks.on_position:
                    self.callbacks.on_position(self._position, self._duration)
            elif name == "duration" and isinstance(val, (int, float)):
                self._duration = max(0.0, float(val))
                if self.callbacks.on_position:
                    self.callbacks.on_position(self._position, self._duration)
            elif name == "metadata" and isinstance(val, dict):
                title = str(val.get("title") or val.get("TITLE") or "").strip()
                artist = str(val.get("artist") or val.get("ARTIST") or val.get("uploader") or "").strip()
                if artist.endswith(" - Topic"):
                    artist = artist[:-8].strip()
                if _is_junk_title(title):
                    title = ""
                if (title or artist) and self.callbacks.on_metadata:
                    self.callbacks.on_metadata(title, artist, self._duration)
            elif name == "media-title" and isinstance(val, str):
                # Ignore raw URL / watch?v=... placeholders before yt-dlp resolves real title
                if self._active_uri.startswith("http") and not _is_junk_title(val):
                    if self.callbacks.on_metadata:
                        self.callbacks.on_metadata(val.strip(), "", self._duration)

        elif event == "file-loaded":
            pending = self._pending_seek
            self._pending_seek = 0.0
            if pending > 0.2:
                self._send_cmd(["seek", pending, "absolute"])

        elif event == "end-file":
            reason = msg.get("reason", "")
            with self._lock:
                suppressed = self._suppress_end
                self._suppress_end = False
            if suppressed or reason in ("stop", "quit", "redirect"):
                return
            if reason == "eof":
                self._position = 0.0
                if self.callbacks.on_track_end:
                    self.callbacks.on_track_end()
            elif reason == "error":
                self._position = 0.0
                if self.callbacks.on_error:
                    self.callbacks.on_error("Stream unavailable")

    def _schedule_yt_cache(self, uri: str, cache_dir: Path) -> None:
        if not shutil.which("yt-dlp") or uri in self._cache_inflight:
            return
        if _find_cached_yt(uri, cache_dir) is not None:
            return
        self._cache_inflight.add(uri)

        def _worker() -> None:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                target = _yt_cache_path(uri, cache_dir)
                template = str(target.with_suffix(".%(ext)s"))
                subprocess.run(
                    [
                        "yt-dlp",
                        "-x",
                        "--audio-format",
                        "opus",
                        "--no-playlist",
                        "--no-warnings",
                        "-o",
                        template,
                        uri,
                    ],
                    capture_output=True,
                    timeout=180,
                    check=False,
                )
            except Exception as exc:
                log.debug("Background YouTube cache failed for %s: %s", uri, exc)
            finally:
                self._cache_inflight.discard(uri)

        threading.Thread(target=_worker, daemon=True, name="wallbeat-yt-cache").start()

    def play(
        self,
        uri: str,
        *,
        start_pos: float = 0.0,
        volume: int = 70,
        cache_audio: bool = False,
        cache_dir: str = "",
    ) -> None:
        self._volume = max(0, min(100, int(volume)))
        if not self._ensure_started():
            return

        play_target = uri
        if uri.startswith("http") and cache_dir:
            cdir = Path(cache_dir)
            cached = _find_cached_yt(uri, cdir)
            if cached is not None:
                play_target = str(cached)
            elif cache_audio:
                self._schedule_yt_cache(uri, cdir)

        with self._lock:
            self._load_gen += 1
            self._active_uri = uri
            self._position = max(0.0, start_pos)
            self._duration = 0.0
            self._pending_seek = max(0.0, start_pos)
            # If something is currently playing, replacing it triggers end-file(reason="stop")
            self._suppress_end = False

        self._send_cmd(["set_property", "volume", self._volume])
        self._send_cmd(["set_property", "pause", False])
        self._send_cmd(["loadfile", play_target, "replace"])

    def pause(self) -> None:
        self._send_cmd(["set_property", "pause", True])

    def resume(self) -> None:
        self._send_cmd(["set_property", "pause", False])

    def stop(self) -> None:
        with self._lock:
            self._suppress_end = True
            self._position = 0.0
            self._duration = 0.0
            self._pending_seek = 0.0
            self._active_uri = ""
        self._send_cmd(["stop"])

    def seek(self, position_sec: float) -> None:
        target = max(0.0, float(position_sec))
        self._position = target
        self._send_cmd(["seek", target, "absolute"])

    def set_volume(self, volume: int) -> None:
        self._volume = max(0, min(100, int(volume)))
        self._send_cmd(["set_property", "volume", self._volume])

    def get_position(self) -> tuple[float, float]:
        return self._position, self._duration

    def _cleanup_process(self) -> None:
        with self._lock:
            self._closing = True
            sock = self._sock
            proc = self._proc
            self._sock = None
            self._proc = None
        if sock is not None:
            try:
                sock.sendall(b'{"command":["quit"]}\n')
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        try:
            self._socket_path.unlink(missing_ok=True)
        except OSError:
            pass

    def shutdown(self) -> None:
        self._cleanup_process()
