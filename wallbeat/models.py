"""Core data models for Wallbeat."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class PlaybackState(str, Enum):
    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"


class PanelVisibility(str, Enum):
    HIDDEN = "hidden"
    TOP = "top"        # Layer 3 overlay (above opened apps)
    BOTTOM = "bottom"  # Layer 1 bottom (behind opened apps)


class MediaType(str, Enum):
    IMAGE = "image"
    GIF = "gif"
    VIDEO = "video"


class SongSource(str, Enum):
    NONE = "none"
    LOCAL = "local"
    VIDEO_AUDIO = "video_audio"
    YOUTUBE = "youtube"
    SPOTIFY = "spotify"


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".bmp"}
GIF_EXTS = {".gif"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
WALLPAPER_EXTS = IMAGE_EXTS | GIF_EXTS | VIDEO_EXTS

AUDIO_EXTS = {".flac", ".mp3", ".opus", ".ogg", ".m4a", ".wav", ".aac", ".wma"}


@dataclass
class SlideOverride:
    """Explicit pairing override stored in playlist.toml."""

    source: SongSource = SongSource.NONE
    uri: str = ""
    title: str = ""
    artist: str = ""
    accent: str = ""
    cache_audio: bool = False


@dataclass
class Slide:
    """A single wallpaper paired (optionally) with a song."""

    id: str  # Relative path from wallpaper_dir (posix)
    wallpaper_path: Path
    media_type: MediaType
    song_source: SongSource = SongSource.NONE
    song_uri: str = ""
    title: str = ""
    artist: str = ""
    duration: float = 0.0
    accent: str = "#78a9ff"
    has_video_audio: bool = False
    cache_audio: bool = False
    thumbnail_path: Path | None = None
    carousel_png_path: Path | None = None
    poster_path: Path | None = None

    @property
    def has_song(self) -> bool:
        return self.song_source != SongSource.NONE and bool(self.song_uri)

    @property
    def display_name(self) -> str:
        return self.wallpaper_path.stem.replace("_", " ").replace("-", " ")

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        if not self.has_song:
            return "No song paired"
        if self.song_source in (SongSource.LOCAL, SongSource.VIDEO_AUDIO):
            return Path(self.song_uri).stem.replace("_", " ").replace("-", " ")
        return self.display_name

    @property
    def display_artist(self) -> str:
        if self.artist:
            return self.artist
        if not self.has_song:
            return "Press Super+Shift+M to pair"
        return {
            SongSource.LOCAL: "Local Audio",
            SongSource.VIDEO_AUDIO: "Video Audio",
            SongSource.YOUTUBE: "YouTube",
            SongSource.SPOTIFY: "Spotify",
        }.get(self.song_source, "")

    @property
    def source_badge(self) -> str:
        return {
            SongSource.NONE: "NO SONG",
            SongSource.LOCAL: "LOCAL",
            SongSource.VIDEO_AUDIO: "VIDEO",
            SongSource.YOUTUBE: "YT",
            SongSource.SPOTIFY: "SPOTIFY",
        }.get(self.song_source, "NONE")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "wallpaper_path": str(self.wallpaper_path),
            "media_type": self.media_type.value,
            "song_source": self.song_source.value,
            "song_uri": self.song_uri,
            "title": self.display_title,
            "artist": self.display_artist,
            "duration": self.duration,
            "accent": self.accent,
            "has_song": self.has_song,
            "source_badge": self.source_badge,
            "cache_audio": self.cache_audio,
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else "",
        }


@dataclass
class AppConfig:
    """Persisted user configuration and slide overrides."""

    wallpaper_dir: Path = field(default_factory=lambda: Path.home() / "Pictures" / "Wallpapers")
    music_dir: Path = field(default_factory=lambda: Path.home() / "Music" / "Wallpapers")
    rotate_interval_sec: int = 300  # 5 minutes
    shuffle: bool = False
    loop: bool = False
    volume: int = 70
    yt_cache_audio: bool = False
    current_slide_id: str = ""
    overrides: dict[str, SlideOverride] = field(default_factory=dict)
