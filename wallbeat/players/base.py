"""Abstract playback interface shared by local/YouTube (mpv) and Spotify (MPRIS) players."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


@dataclass
class PlayerCallbacks:
    on_track_end: Callable[[], None] | None = None
    on_error: Callable[[str], None] | None = None
    on_metadata: Callable[[str, str, float], None] | None = None
    on_position: Callable[[float, float], None] | None = None


class BasePlayer(ABC):
    """Unified playback backend interface."""

    def __init__(self, callbacks: PlayerCallbacks) -> None:
        self.callbacks = callbacks

    @abstractmethod
    def play(
        self,
        uri: str,
        *,
        start_pos: float = 0.0,
        volume: int = 70,
        cache_audio: bool = False,
        cache_dir: str = "",
    ) -> None:
        """Start playing a track URI from start_pos seconds."""

    @abstractmethod
    def pause(self) -> None:
        """Pause playback while preserving timestamp."""

    @abstractmethod
    def resume(self) -> None:
        """Resume paused playback."""

    @abstractmethod
    def stop(self) -> None:
        """Stop playback cleanly without firing on_track_end."""

    @abstractmethod
    def seek(self, position_sec: float) -> None:
        """Seek to an absolute position in seconds."""

    @abstractmethod
    def set_volume(self, volume: int) -> None:
        """Set player volume (0..100)."""

    @abstractmethod
    def get_position(self) -> tuple[float, float]:
        """Return (elapsed_sec, duration_sec)."""

    @abstractmethod
    def shutdown(self) -> None:
        """Terminate backend subprocesses and release resources."""
