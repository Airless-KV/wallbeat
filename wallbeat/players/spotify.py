"""Spotify URI + MPRIS playback adapter via playerctl."""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time

from wallbeat.players.base import BasePlayer, PlayerCallbacks

log = logging.getLogger(__name__)

SPOTIFY_PLAYERS = "spotify,spotifyd,ncspot"


def _normalize_spotify_uri(uri: str) -> str:
    uri = uri.strip()
    if uri.startswith("https://open.spotify.com/track/"):
        track_id = uri.split("/track/", 1)[1].split("?", 1)[0].strip("/")
        return f"spotify:track:{track_id}"
    return uri


class SpotifyPlayer(BasePlayer):
    """Controls an active Spotify/spotifyd/ncspot instance via playerctl MPRIS."""

    def __init__(self, callbacks: PlayerCallbacks) -> None:
        super().__init__(callbacks)
        self._active = False
        self._position = 0.0
        self._duration = 0.0
        self._track_id = ""
        self._stop_evt = threading.Event()
        self._poll_thread: threading.Thread | None = None

    def _pctl(self, *args: str) -> tuple[int, str]:
        if not shutil.which("playerctl"):
            return 127, ""
        try:
            proc = subprocess.run(
                ["playerctl", "-p", SPOTIFY_PLAYERS, *args],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            return proc.returncode, proc.stdout.strip()
        except Exception:
            return 1, ""

    def play(
        self,
        uri: str,
        *,
        start_pos: float = 0.0,
        volume: int = 70,
        cache_audio: bool = False,
        cache_dir: str = "",
    ) -> None:
        if not shutil.which("playerctl"):
            if self.callbacks.on_error:
                self.callbacks.on_error("playerctl is not installed")
            return

        sp_uri = _normalize_spotify_uri(uri)
        rc, _ = self._pctl("open", sp_uri)
        if rc != 0:
            # Fallback to xdg-open if Spotify client isn't active on MPRIS yet
            if shutil.which("xdg-open"):
                subprocess.Popen(
                    ["xdg-open", sp_uri],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                if self.callbacks.on_error:
                    self.callbacks.on_error("No Spotify client running")
                return

        self._active = True
        self._position = max(0.0, start_pos)
        self._duration = 0.0
        self._track_id = sp_uri
        self.set_volume(volume)
        if start_pos > 0.2:
            self.seek(start_pos)
        self._start_polling()

    def _start_polling(self) -> None:
        self._stop_evt.clear()
        if self._poll_thread is not None and self._poll_thread.is_alive():
            return
        self._poll_thread = threading.Thread(
            target=self._poll_loop,
            daemon=True,
            name="wallbeat-spotify-poll",
        )
        self._poll_thread.start()

    def _poll_loop(self) -> None:
        last_pos = 0.0
        while not self._stop_evt.is_set() and self._active:
            rc_pos, out_pos = self._pctl("position")
            rc_len, out_len = self._pctl("metadata", "mpris:length")
            rc_meta, out_meta = self._pctl("metadata", "--format", "{{title}}\t{{artist}}")
            if rc_pos == 0 and out_pos:
                try:
                    self._position = max(0.0, float(out_pos))
                except ValueError:
                    pass
            if rc_len == 0 and out_len:
                try:
                    self._duration = max(0.0, float(out_len) / 1_000_000.0)
                except ValueError:
                    pass
            if rc_meta == 0 and "\t" in out_meta and self.callbacks.on_metadata:
                t, a = out_meta.split("\t", 1)
                self.callbacks.on_metadata(t.strip(), a.strip(), self._duration)
            if self.callbacks.on_position:
                self.callbacks.on_position(self._position, self._duration)

            # Detect natural track end if position reaches duration and stops
            if self._duration > 2.0 and last_pos >= self._duration - 1.5 and self._position < 1.0:
                self._active = False
                if self.callbacks.on_track_end:
                    self.callbacks.on_track_end()
                break
            last_pos = self._position
            self._stop_evt.wait(0.75)

    def pause(self) -> None:
        self._pctl("pause")

    def resume(self) -> None:
        self._pctl("play")

    def stop(self) -> None:
        self._active = False
        self._stop_evt.set()
        self._position = 0.0
        self._duration = 0.0
        self._pctl("pause")

    def seek(self, position_sec: float) -> None:
        target = max(0.0, float(position_sec))
        self._position = target
        self._pctl("position", f"{target:.2f}")

    def set_volume(self, volume: int) -> None:
        vol_f = max(0.0, min(1.0, int(volume) / 100.0))
        self._pctl("volume", f"{vol_f:.2f}")

    def get_position(self) -> tuple[float, float]:
        return self._position, self._duration

    def shutdown(self) -> None:
        self._active = False
        self._stop_evt.set()
