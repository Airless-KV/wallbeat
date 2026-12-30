"""Configuration persistence, folder scanning, auto-pairing, and ffprobe caching."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from wallbeat.models import (
    AUDIO_EXTS,
    GIF_EXTS,
    IMAGE_EXTS,
    VIDEO_EXTS,
    WALLPAPER_EXTS,
    AppConfig,
    MediaType,
    Slide,
    SlideOverride,
    SongSource,
)

log = logging.getLogger(__name__)

CONFIG_DIR = Path.home() / ".config" / "wallbeat"
CONFIG_FILE = CONFIG_DIR / "playlist.toml"
CACHE_DIR = Path.home() / ".cache" / "wallbeat"
THUMB_DIR = CACHE_DIR / "thumbs"
CAROUSEL_DIR = CACHE_DIR / "carousel"
POSTER_DIR = CACHE_DIR / "posters"
PROBE_CACHE_FILE = CACHE_DIR / "probe_cache.json"
YT_META_CACHE_FILE = CACHE_DIR / "yt_meta_cache.json"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "wallbeat"
IPC_SOCKET_PATH = RUNTIME_DIR / "wallbeat.sock"
AUDIO_MPV_SOCKET = RUNTIME_DIR / "mpv-audio.sock"
VIDEO_MPV_SOCKET = RUNTIME_DIR / "mpv-video.sock"


def _natural_sort_key(text: str) -> list[Any]:
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", text)]


def _toml_escape(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def ensure_directories(cfg: AppConfig) -> None:
    """Create required config, cache, runtime, and default media directories."""
    for d in (
        CONFIG_DIR,
        CACHE_DIR,
        THUMB_DIR,
        CAROUSEL_DIR,
        POSTER_DIR,
        RUNTIME_DIR,
        cfg.wallpaper_dir,
        cfg.music_dir,
        cfg.music_dir / ".yt-cache",
    ):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("Could not create directory %s: %s", d, exc)


def load_config(config_path: Path = CONFIG_FILE) -> AppConfig:
    """Load playlist.toml if present, returning defaults otherwise."""
    cfg = AppConfig()
    if not config_path.exists():
        return cfg

    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.error("Failed to parse %s: %s", config_path, exc)
        return cfg

    settings = raw.get("settings", {})
    if "wallpaper_dir" in settings:
        cfg.wallpaper_dir = Path(settings["wallpaper_dir"]).expanduser()
    if "music_dir" in settings:
        cfg.music_dir = Path(settings["music_dir"]).expanduser()
    if "rotate_interval_sec" in settings:
        cfg.rotate_interval_sec = max(10, int(settings["rotate_interval_sec"]))
    if "shuffle" in settings:
        cfg.shuffle = bool(settings["shuffle"])
    if "loop" in settings:
        cfg.loop = bool(settings["loop"])
    if "volume" in settings:
        cfg.volume = max(0, min(100, int(settings["volume"])))
    if "yt_cache_audio" in settings:
        cfg.yt_cache_audio = bool(settings["yt_cache_audio"])
    if "current_slide_id" in settings:
        cfg.current_slide_id = str(settings["current_slide_id"])

    slides_raw = raw.get("slides", {})
    if isinstance(slides_raw, dict):
        for slide_id, entry in slides_raw.items():
            if not isinstance(entry, dict):
                continue
            try:
                src = SongSource(str(entry.get("source", "none")))
            except ValueError:
                src = SongSource.NONE
            cfg.overrides[str(slide_id)] = SlideOverride(
                source=src,
                uri=str(entry.get("uri", "")),
                title=str(entry.get("title", "")),
                artist=str(entry.get("artist", "")),
                accent=str(entry.get("accent", "")),
                cache_audio=bool(entry.get("cache_audio", False)),
            )
    return cfg


def save_config(cfg: AppConfig, config_path: Path = CONFIG_FILE) -> None:
    """Persist AppConfig cleanly to playlist.toml (atomic rename)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        "# Wallbeat configuration & wallpaper-to-song pairings",
        "# Wallpapers sharing a basename with a file in music_dir pair automatically.",
        "",
        "[settings]",
        f"wallpaper_dir = {_toml_escape(str(cfg.wallpaper_dir))}",
        f"music_dir = {_toml_escape(str(cfg.music_dir))}",
        f"rotate_interval_sec = {int(cfg.rotate_interval_sec)}",
        f"shuffle = {'true' if cfg.shuffle else 'false'}",
        f"loop = {'true' if cfg.loop else 'false'}",
        f"volume = {int(cfg.volume)}",
        f"yt_cache_audio = {'true' if cfg.yt_cache_audio else 'false'}",
        f"current_slide_id = {_toml_escape(cfg.current_slide_id)}",
        "",
    ]

    for slide_id in sorted(cfg.overrides.keys(), key=_natural_sort_key):
        ov = cfg.overrides[slide_id]
        lines.append(f"[slides.{_toml_escape(slide_id)}]")
        lines.append(f"source = {_toml_escape(ov.source.value)}")
        if ov.uri:
            lines.append(f"uri = {_toml_escape(ov.uri)}")
        if ov.title:
            lines.append(f"title = {_toml_escape(ov.title)}")
        if ov.artist:
            lines.append(f"artist = {_toml_escape(ov.artist)}")
        if ov.accent:
            lines.append(f"accent = {_toml_escape(ov.accent)}")
        if ov.cache_audio:
            lines.append("cache_audio = true")
        lines.append("")

    tmp_path = config_path.with_suffix(".toml.tmp")
    tmp_path.write_text("\n".join(lines), encoding="utf-8")
    tmp_path.replace(config_path)


class ProbeCache:
    """Caches ffprobe audio-stream & duration lookups keyed by (path, mtime_ns, size)."""

    def __init__(self, cache_file: Path = PROBE_CACHE_FILE) -> None:
        self._file = cache_file
        self._data: dict[str, dict[str, Any]] = {}
        self._dirty = False
        self._load()

    def _load(self) -> None:
        if self._file.exists():
            try:
                self._data = json.loads(self._file.read_text(encoding="utf-8"))
            except Exception:
                self._data = {}

    def save(self) -> None:
        if not self._dirty:
            return
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self._file)
            self._dirty = False
        except OSError as exc:
            log.warning("Could not save probe cache: %s", exc)

    def probe_media(self, path: Path) -> tuple[bool, float]:
        """Return (has_audio_stream, duration_seconds) for a local media file."""
        try:
            st = path.stat()
        except OSError:
            return False, 0.0

        key = str(path)
        sig = f"{st.st_mtime_ns}:{st.st_size}"
        cached = self._data.get(key)
        if cached and cached.get("sig") == sig:
            return bool(cached.get("has_audio", False)), float(cached.get("duration", 0.0))

        has_audio, duration = _run_ffprobe(path)
        self._data[key] = {"sig": sig, "has_audio": has_audio, "duration": duration}
        self._dirty = True
        return has_audio, duration


def _run_ffprobe(path: Path) -> tuple[bool, float]:
    """Run ffprobe to detect audio streams and duration."""
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return False, 0.0
        payload = json.loads(proc.stdout)
        streams = payload.get("streams", [])
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        dur_raw = payload.get("format", {}).get("duration")
        duration = float(dur_raw) if dur_raw not in (None, "N/A", "") else 0.0
        return has_audio, max(0.0, duration)
    except Exception:
        return False, 0.0


def classify_media_type(path: Path) -> MediaType | None:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        return MediaType.IMAGE
    if ext in GIF_EXTS:
        return MediaType.GIF
    if ext in VIDEO_EXTS:
        return MediaType.VIDEO
    return None


def _index_local_audio(music_dir: Path) -> dict[str, Path]:
    """Index local audio files by lowercase stem (skipping hidden cache dirs)."""
    index: dict[str, Path] = {}
    if not music_dir.exists():
        return index
    for root, dirs, files in os.walk(music_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fname in sorted(files, key=_natural_sort_key):
            if fname.startswith("."):
                continue
            p = Path(root) / fname
            if p.suffix.lower() in AUDIO_EXTS:
                stem_key = p.stem.lower()
                if stem_key not in index:
                    index[stem_key] = p
    return index


def _normalize_stem(path_or_id: str) -> str:
    """Normalize a filename stem (ignore extension, case, spaces, underscores, hyphens)."""
    stem = Path(path_or_id).stem.lower()
    return re.sub(r"[\s_\-]+", "", stem)


def scan_library(
    cfg: AppConfig,
    probe_cache: ProbeCache | None = None,
    *,
    persist_migrations_to: Path | None = CONFIG_FILE,
) -> list[Slide]:
    """Scan wallpaper_dir and resolve 1:1 song pairings according to priority rules."""
    slides: list[Slide] = []
    if not cfg.wallpaper_dir.exists():
        return slides

    audio_index = _index_local_audio(cfg.music_dir)
    if probe_cache is None:
        probe_cache = ProbeCache()

    wallpaper_files: list[Path] = []
    for root, dirs, files in os.walk(cfg.wallpaper_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fname in files:
            if fname.startswith("."):
                continue
            p = Path(root) / fname
            if p.suffix.lower() in WALLPAPER_EXTS:
                wallpaper_files.append(p)

    wallpaper_files.sort(key=lambda p: _natural_sort_key(p.relative_to(cfg.wallpaper_dir).as_posix()))

    # Auto-migrate orphaned overrides when a user renames a file or changes its extension
    # (e.g., "Monitoring.jpg" -> "Monitoring.png" or "Envy baby.jpg" -> "EnvyBaby.jpg")
    existing_ids = {wp.relative_to(cfg.wallpaper_dir).as_posix() for wp in wallpaper_files}
    orphaned_by_norm: dict[str, tuple[str, SlideOverride]] = {}
    for ov_id, ov in list(cfg.overrides.items()):
        if ov_id not in existing_ids:
            norm = _normalize_stem(ov_id)
            if norm and norm not in orphaned_by_norm:
                orphaned_by_norm[norm] = (ov_id, ov)

    migrated_any = False
    for sid in existing_ids:
        if sid in cfg.overrides:
            continue
        match = orphaned_by_norm.pop(_normalize_stem(sid), None)
        if match is not None:
            old_id, ov = match
            cfg.overrides[sid] = ov
            cfg.overrides.pop(old_id, None)
            migrated_any = True
            log.info("Auto-migrated song pairing after rename: %s -> %s", old_id, sid)
    if migrated_any and persist_migrations_to is not None:
        save_config(cfg, persist_migrations_to)

    for wp in wallpaper_files:
        media_type = classify_media_type(wp)
        if media_type is None:
            continue
        slide_id = wp.relative_to(cfg.wallpaper_dir).as_posix()
        slide = Slide(id=slide_id, wallpaper_path=wp, media_type=media_type)

        # Priority 1: explicit override in playlist.toml
        ov = cfg.overrides.get(slide_id)
        if ov is not None:
            slide.song_source = ov.source
            slide.song_uri = ov.uri
            slide.title = ov.title
            slide.artist = ov.artist
            slide.cache_audio = ov.cache_audio or cfg.yt_cache_audio
            if ov.accent:
                slide.accent = ov.accent
            if ov.source == SongSource.LOCAL and ov.uri:
                local_p = Path(ov.uri).expanduser()
                if local_p.exists():
                    _, dur = probe_cache.probe_media(local_p)
                    slide.duration = dur
            elif ov.source == SongSource.VIDEO_AUDIO:
                has_audio, dur = probe_cache.probe_media(wp)
                slide.has_video_audio = has_audio
                slide.duration = dur
                if not slide.song_uri:
                    slide.song_uri = str(wp)
            slides.append(slide)
            continue

        # Priority 2: matching basename in ~/Music/Wallpapers
        matched_audio = audio_index.get(wp.stem.lower())
        if matched_audio is not None:
            slide.song_source = SongSource.LOCAL
            slide.song_uri = str(matched_audio)
            _, dur = probe_cache.probe_media(matched_audio)
            slide.duration = dur
            slides.append(slide)
            continue

        # Priority 3: embedded audio track inside video wallpaper
        if media_type == MediaType.VIDEO:
            has_audio, dur = probe_cache.probe_media(wp)
            slide.has_video_audio = has_audio
            if has_audio:
                slide.song_source = SongSource.VIDEO_AUDIO
                slide.song_uri = str(wp)
                slide.duration = dur

        slides.append(slide)

    probe_cache.save()
    return slides
