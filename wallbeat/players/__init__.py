"""Unified playback backends for Wallbeat."""

from wallbeat.players.base import BasePlayer, PlayerCallbacks
from wallbeat.players.mpv_backend import MpvPlayer, fetch_youtube_playlist
from wallbeat.players.spotify import SpotifyPlayer

__all__ = [
    "BasePlayer",
    "PlayerCallbacks",
    "MpvPlayer",
    "SpotifyPlayer",
    "fetch_youtube_playlist",
]
