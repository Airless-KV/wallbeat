"""Fast CLI client for Wallbeat IPC and playlist utilities."""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from wallbeat.config import (
    IPC_SOCKET_PATH,
    ensure_directories,
    load_config,
    save_config,
    scan_library,
)
from wallbeat.models import SlideOverride, SongSource
from wallbeat.players.mpv_backend import fetch_youtube_playlist


def send_ipc(command: str, args: dict | None = None, timeout: float = 2.0) -> dict:
    payload = {"cmd": command, "args": args or {}}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(IPC_SOCKET_PATH))
        s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    return json.loads(raw) if raw else {"ok": True}


def _cmd_import_yt(url: str, cache_audio: bool) -> int:
    cfg = load_config()
    ensure_directories(cfg)
    slides = scan_library(cfg)
    if not slides:
        print(f"No wallpapers found in {cfg.wallpaper_dir}. Add wallpapers first.", file=sys.stderr)
        return 1

    print(f"Fetching YouTube playlist metadata from {url} ...")
    tracks = fetch_youtube_playlist(url)
    if not tracks:
        print("No tracks found in URL.", file=sys.stderr)
        return 1

    # Prefer pairing unpaired wallpapers first, then wrap around if needed
    unpaired = [s for s in slides if not s.has_song]
    targets = unpaired if len(unpaired) >= len(tracks) else slides
    count = min(len(tracks), len(targets))

    for slide, track in zip(targets[:count], tracks[:count]):
        cfg.overrides[slide.id] = SlideOverride(
            source=SongSource.YOUTUBE,
            uri=track["uri"],
            title=track["title"],
            artist=track["artist"],
            cache_audio=cache_audio,
        )
        print(f"  Paired: {slide.id}  <->  {track['title']}")

    save_config(cfg)
    try:
        send_ipc("reload")
    except OSError:
        pass
    print(f"Saved {count} YouTube pairing(s) to playlist.toml.")
    return 0


def _cmd_pair(slide_id: str, source_str: str, uri: str, title: str, artist: str, cache_audio: bool) -> int:
    try:
        src = SongSource(source_str)
    except ValueError:
        print(f"Invalid source '{source_str}'. Use: local, youtube, spotify, video_audio, none", file=sys.stderr)
        return 2

    if src == SongSource.LOCAL and uri:
        uri = str(Path(uri).expanduser().resolve())

    try:
        resp = send_ipc(
            "pair",
            {
                "slide_id": slide_id,
                "source": src.value,
                "uri": uri,
                "title": title,
                "artist": artist,
                "cache_audio": cache_audio,
            },
        )
        print(json.dumps(resp, indent=2))
        return 0
    except OSError:
        cfg = load_config()
        if src == SongSource.NONE:
            cfg.overrides.pop(slide_id, None)
        else:
            cfg.overrides[slide_id] = SlideOverride(
                source=src,
                uri=uri,
                title=title,
                artist=artist,
                cache_audio=cache_audio,
            )
        save_config(cfg)
        print(f"Updated pairing for {slide_id} offline.")
        return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wallbeat", description="Wallbeat wallpaper & music CLI")
    sub = p.add_subparsers(dest="command", required=True)

    for simple in (
        "super-m",
        "selector",
        "carousel-next",
        "carousel-prev",
        "next",
        "prev",
        "skip-next",
        "skip-prev",
        "play-pause",
        "pause",
        "resume",
        "stop",
        "toggle-shuffle",
        "toggle-loop",
        "reload",
        "status",
    ):
        sub.add_parser(simple)

    p_vol = sub.add_parser("volume", help="Set player volume (0..100)")
    p_vol.add_argument("value", type=int)

    p_seek = sub.add_parser("seek", help="Seek to absolute seconds or +/- relative offset")
    p_seek.add_argument("offset", type=str)

    p_yt = sub.add_parser("import-yt", help="Pair tracks from a YouTube playlist onto wallpapers")
    p_yt.add_argument("url")
    p_yt.add_argument("--cache", action="store_true", help="Cache audio locally via yt-dlp on play")

    p_pair = sub.add_parser("pair", help="Pair a wallpaper ID with a local/YouTube/Spotify song")
    p_pair.add_argument("slide_id")
    p_pair.add_argument("source", choices=["local", "youtube", "spotify", "video_audio", "none"])
    p_pair.add_argument("uri", nargs="?", default="")
    p_pair.add_argument("--title", default="")
    p_pair.add_argument("--artist", default="")
    p_pair.add_argument("--cache", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)

    if ns.command == "import-yt":
        return _cmd_import_yt(ns.url, ns.cache)
    if ns.command == "pair":
        return _cmd_pair(ns.slide_id, ns.source, ns.uri, ns.title, ns.artist, ns.cache)

    ipc_args: dict = {}
    if ns.command == "volume":
        ipc_args = {"value": ns.value}
    elif ns.command == "seek":
        ipc_args = {"offset": ns.offset}

    try:
        resp = send_ipc(ns.command, ipc_args)
    except OSError as exc:
        print(f"wallbeatd is not running ({exc})", file=sys.stderr)
        return 1

    if ns.command == "status":
        print(json.dumps(resp, indent=2))
    elif not resp.get("ok", True):
        print(resp.get("error", "Unknown error"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
