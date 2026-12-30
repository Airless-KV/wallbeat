"""Unit tests for Wallbeat config, auto-pairing, panel auto-hide, slanted carousel, and state machine."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wallbeat.cli import build_parser
from wallbeat.config import ProbeCache, load_config, save_config, scan_library
from wallbeat.controller import (
    BOTTOM_IDLE_HIDE_SEC,
    TOP_IDLE_DROP_SEC,
    ControllerHooks,
    WallbeatController,
)
from wallbeat.models import (
    AppConfig,
    MediaType,
    PanelVisibility,
    PlaybackState,
    Slide,
    SlideOverride,
    SongSource,
)


class FakeProbeCache(ProbeCache):
    def __init__(self, mapping: dict[str, tuple[bool, float]]) -> None:
        self._mapping = mapping
        self._data = {}
        self._dirty = False

    def probe_media(self, path: Path) -> tuple[bool, float]:
        return self._mapping.get(path.name, (False, 0.0))

    def save(self) -> None:
        pass


class RecordingEnv:
    def __init__(self) -> None:
        self.events: list[tuple] = []
        self.timer_running = False
        self.timer_sec = 0
        self.panel_timer_running = False
        self.panel_timer_sec = 0

    def hooks(self) -> ControllerHooks:
        return ControllerHooks(
            apply_wallpaper=lambda s: self.events.append(("wallpaper", s.id)),
            play_slide=lambda s, pos: self.events.append(("play", s.id, pos)),
            pause_audio=lambda: self.events.append(("pause",)),
            resume_audio=lambda: self.events.append(("resume",)),
            stop_audio=lambda: self.events.append(("stop",)),
            seek_audio=lambda p: self.events.append(("seek", p)),
            set_audio_volume=lambda v: self.events.append(("volume", v)),
            start_carousel_timer=self._start_timer,
            cancel_carousel_timer=self._cancel_timer,
            set_panel_visibility=lambda v: self.events.append(("panel", v.value)),
            start_panel_timer=self._start_panel_timer,
            cancel_panel_timer=self._cancel_panel_timer,
            set_selector_visible=lambda v: self.events.append(("selector", v)),
            set_carousel_visible=lambda v, idx: self.events.append(("carousel", v, idx)),
            show_toast=lambda m: self.events.append(("toast", m)),
            persist_config=lambda _c: self.events.append(("save",)),
            notify_state_changed=lambda: None,
        )

    def _start_timer(self, sec: int) -> None:
        self.timer_running = True
        self.timer_sec = sec
        self.events.append(("timer_start", sec))

    def _cancel_timer(self) -> None:
        self.timer_running = False
        self.events.append(("timer_cancel",))

    def _start_panel_timer(self, sec: int) -> None:
        self.panel_timer_running = True
        self.panel_timer_sec = sec
        self.events.append(("panel_timer_start", sec))

    def _cancel_panel_timer(self) -> None:
        self.panel_timer_running = False
        self.events.append(("panel_timer_cancel",))


def _make_slides() -> list[Slide]:
    return [
        Slide(
            id="one.png",
            wallpaper_path=Path("/tmp/one.png"),
            media_type=MediaType.IMAGE,
            song_source=SongSource.LOCAL,
            song_uri="/tmp/one.flac",
            duration=180.0,
        ),
        Slide(
            id="silent.jpg",
            wallpaper_path=Path("/tmp/silent.jpg"),
            media_type=MediaType.IMAGE,
            song_source=SongSource.NONE,
            song_uri="",
            duration=0.0,
        ),
        Slide(
            id="two.mp4",
            wallpaper_path=Path("/tmp/two.mp4"),
            media_type=MediaType.VIDEO,
            song_source=SongSource.VIDEO_AUDIO,
            song_uri="/tmp/two.mp4",
            has_video_audio=True,
            duration=210.0,
        ),
    ]


class TestConfigAndPairing(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "playlist.toml"
            cfg = AppConfig(
                wallpaper_dir=Path(tmp) / "wp",
                music_dir=Path(tmp) / "music",
                rotate_interval_sec=300,
                shuffle=True,
                loop=True,
                volume=55,
                yt_cache_audio=True,
                current_slide_id="sub/a.png",
                overrides={
                    "sub/a.png": SlideOverride(
                        source=SongSource.YOUTUBE,
                        uri="https://www.youtube.com/watch?v=abc",
                        title='Song "Quoted"',
                        artist="Artist",
                        cache_audio=True,
                    )
                },
            )
            save_config(cfg, cfg_file)
            loaded = load_config(cfg_file)
            self.assertEqual(loaded.rotate_interval_sec, 300)
            self.assertTrue(loaded.shuffle)
            self.assertTrue(loaded.loop)
            self.assertEqual(loaded.volume, 55)
            self.assertEqual(loaded.current_slide_id, "sub/a.png")
            self.assertIn("sub/a.png", loaded.overrides)
            self.assertEqual(loaded.overrides["sub/a.png"].title, 'Song "Quoted"')
            self.assertEqual(loaded.overrides["sub/a.png"].source, SongSource.YOUTUBE)

    def test_pairing_priority_override_basename_video_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "wp"
            music_dir = Path(tmp) / "music"
            wp_dir.mkdir()
            music_dir.mkdir()

            (wp_dir / "1_override.png").write_bytes(b"img")
            (music_dir / "1_override.mp3").write_bytes(b"mp3")
            (wp_dir / "2_matched.jpg").write_bytes(b"img")
            (music_dir / "2_matched.flac").write_bytes(b"flac")
            (wp_dir / "3_video_audio.mp4").write_bytes(b"mp4")
            (wp_dir / "4_video_muted.mp4").write_bytes(b"mp4")

            cfg = AppConfig(
                wallpaper_dir=wp_dir,
                music_dir=music_dir,
                overrides={
                    "1_override.png": SlideOverride(
                        source=SongSource.YOUTUBE,
                        uri="https://www.youtube.com/watch?v=xyz",
                        title="Custom YT",
                    )
                },
            )
            probe = FakeProbeCache(
                {
                    "2_matched.flac": (True, 123.0),
                    "3_video_audio.mp4": (True, 45.0),
                    "4_video_muted.mp4": (False, 10.0),
                }
            )
            slides = scan_library(cfg, probe, persist_migrations_to=None)
            by_id = {s.id: s for s in slides}

            self.assertEqual(by_id["1_override.png"].song_source, SongSource.YOUTUBE)
            self.assertEqual(by_id["2_matched.jpg"].song_source, SongSource.LOCAL)
            self.assertEqual(by_id["2_matched.jpg"].duration, 123.0)
            self.assertEqual(by_id["3_video_audio.mp4"].song_source, SongSource.VIDEO_AUDIO)
            self.assertTrue(by_id["3_video_audio.mp4"].has_song)
            self.assertEqual(by_id["4_video_muted.mp4"].song_source, SongSource.NONE)
            self.assertFalse(by_id["4_video_muted.mp4"].has_song)

    def test_rename_and_extension_change_migrates_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "wp"
            music_dir = Path(tmp) / "music"
            cfg_file = Path(tmp) / "playlist.toml"
            wp_dir.mkdir()
            music_dir.mkdir()

            (wp_dir / "Monitoring.png").write_bytes(b"png")
            (wp_dir / "EnvyBaby.jpg").write_bytes(b"jpg")

            cfg = AppConfig(
                wallpaper_dir=wp_dir,
                music_dir=music_dir,
                overrides={
                    "Monitoring.jpg": SlideOverride(
                        source=SongSource.YOUTUBE,
                        uri="https://music.youtube.com/watch?v=OjoLYGcbJcI",
                        title="モニタリング",
                    ),
                    "Envy baby.jpg": SlideOverride(
                        source=SongSource.YOUTUBE,
                        uri="https://music.youtube.com/watch?v=OBnEWzUzVyg",
                        title="エンヴィーベイビー",
                    ),
                },
            )
            slides = scan_library(cfg, FakeProbeCache({}), persist_migrations_to=cfg_file)
            by_id = {s.id: s for s in slides}
            self.assertEqual(by_id["Monitoring.png"].title, "モニタリング")
            self.assertEqual(by_id["EnvyBaby.jpg"].title, "エンヴィーベイビー")
            self.assertIn("Monitoring.png", cfg.overrides)
            self.assertNotIn("Monitoring.jpg", cfg.overrides)
            self.assertIn("EnvyBaby.jpg", cfg.overrides)
            self.assertNotIn("Envy baby.jpg", cfg.overrides)


class TestWallbeatStateMachine(unittest.TestCase):
    def test_super_m_two_stage_autohide_and_pause_carousel_timer(self) -> None:
        env = RecordingEnv()
        ctrl = WallbeatController(AppConfig(rotate_interval_sec=300), _make_slides(), env.hooks())
        ctrl.start()
        self.assertEqual(ctrl.state, PlaybackState.IDLE)
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.HIDDEN)
        self.assertTrue(env.timer_running)
        self.assertEqual(env.timer_sec, 300)

        # 1st Super+M starts playing AND pulls panel UP to TOP with 4s drop timer
        ctrl.on_super_m()
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.TOP)
        self.assertFalse(env.timer_running)
        self.assertTrue(env.panel_timer_running)
        self.assertEqual(env.panel_timer_sec, TOP_IDLE_DROP_SEC)

        # Hover pauses the 4s drop timer; leaving restarts it
        ctrl.set_panel_hovered(True)
        self.assertFalse(env.panel_timer_running)
        ctrl.set_panel_hovered(False)
        self.assertTrue(env.panel_timer_running)
        self.assertEqual(env.panel_timer_sec, TOP_IDLE_DROP_SEC)

        # 4s idle timeout drops panel from TOP -> BOTTOM with 30s hide timer (music keeps playing!)
        ctrl.on_panel_idle_timeout()
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.BOTTOM)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)
        self.assertEqual(env.panel_timer_sec, BOTTOM_IDLE_HIDE_SEC)

        # 30s idle timeout hides panel completely (music still playing!)
        ctrl.on_panel_idle_timeout()
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.HIDDEN)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)

        # Super+M while PLAYING brings panel back UP to TOP
        ctrl.on_super_m()
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.TOP)

        # Simulate elapsed timestamp, then click center Pause -> restarts 5-min carousel timer
        ctrl.update_position(42.5, 180.0)
        ctrl.toggle_play_pause()
        self.assertEqual(ctrl.state, PlaybackState.PAUSED)
        self.assertEqual(ctrl.position, 42.5)
        self.assertTrue(env.timer_running)

        # Drop panel via Super+M, then press Super+M while PAUSED -> pulls panel UP first (still paused!)
        ctrl.on_super_m()
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.BOTTOM)
        ctrl.on_super_m()
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.TOP)
        self.assertEqual(ctrl.state, PlaybackState.PAUSED)

        # When 5-min carousel timer fires while paused -> rotates wallpaper (including songless!) & clears timestamp
        ctrl.on_carousel_timer()
        self.assertEqual(ctrl.current_slide.id, "silent.jpg")
        self.assertEqual(ctrl.state, PlaybackState.IDLE)
        self.assertEqual(ctrl.position, 0.0)

        # Pressing Super+M on a songless wallpaper shows toast & stays IDLE
        env.events.clear()
        ctrl.on_super_m()
        self.assertEqual(ctrl.state, PlaybackState.IDLE)
        self.assertTrue(any(ev[0] == "toast" and "No song" in ev[1] for ev in env.events))

    def test_slanted_carousel_live_preview_and_deferred_stop(self) -> None:
        env = RecordingEnv()
        ctrl = WallbeatController(AppConfig(shuffle=False), _make_slides(), env.hooks())
        ctrl.start()
        ctrl.on_super_m()  # Playing one.png
        env.events.clear()

        # Stepping in slanted carousel applies silent.jpg LIVE immediately WITHOUT stopping music!
        ctrl.carousel_step(+1)
        self.assertTrue(ctrl.carousel_visible)
        self.assertEqual(ctrl.carousel_index, 1)
        self.assertIn(("wallpaper", "silent.jpg"), env.events)
        self.assertNotIn(("stop",), env.events)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)

        # Canceling (Esc) restores original wallpaper one.png & keeps music playing!
        env.events.clear()
        ctrl.carousel_cancel()
        self.assertFalse(ctrl.carousel_visible)
        self.assertEqual(ctrl.current_slide.id, "one.png")
        self.assertIn(("wallpaper", "one.png"), env.events)
        self.assertNotIn(("stop",), env.events)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)

        # Open again, step to paired two.mp4 while PLAYING, and CONFIRM -> switches straight to two.mp4's song!
        env.events.clear()
        ctrl.carousel_step(-1)  # wraps to index 2 (two.mp4)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)
        ctrl.carousel_confirm()
        self.assertFalse(ctrl.carousel_visible)
        self.assertEqual(ctrl.current_slide.id, "two.mp4")
        self.assertIn(("play", "two.mp4", 0.0), env.events)
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)

        # Open again, step to songless silent.jpg while PLAYING, and CONFIRM -> stops cleanly (IDLE)
        env.events.clear()
        ctrl.carousel_step(-1)  # index 1 (silent.jpg)
        ctrl.carousel_confirm()
        self.assertEqual(ctrl.current_slide.id, "silent.jpg")
        self.assertIn(("stop",), env.events)
        self.assertEqual(ctrl.state, PlaybackState.IDLE)

        # While IDLE, picking paired one.png in carousel stays IDLE (no auto-play when nothing was playing)
        env.events.clear()
        ctrl.carousel_step(-1)  # index 0 (one.png)
        ctrl.carousel_confirm()
        self.assertEqual(ctrl.current_slide.id, "one.png")
        self.assertEqual(ctrl.state, PlaybackState.IDLE)
        self.assertFalse(any(ev[0] == "play" for ev in env.events))

    def test_track_end_skips_songless_and_continues_playing(self) -> None:
        env = RecordingEnv()
        ctrl = WallbeatController(AppConfig(loop=False, shuffle=False), _make_slides(), env.hooks())
        ctrl.start()
        ctrl.on_super_m()  # Playing one.png
        env.events.clear()

        ctrl.on_track_end()
        self.assertEqual(ctrl.current_slide.id, "two.mp4")
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)
        self.assertIn(("wallpaper", "two.mp4"), env.events)
        self.assertIn(("play", "two.mp4", 0.0), env.events)

        ctrl.toggle_loop()
        env.events.clear()
        ctrl.on_track_end()
        self.assertEqual(ctrl.current_slide.id, "two.mp4")
        self.assertIn(("play", "two.mp4", 0.0), env.events)

    def test_metadata_ignores_watch_url_placeholder(self) -> None:
        env = RecordingEnv()
        ctrl = WallbeatController(AppConfig(), _make_slides(), env.hooks())
        ctrl.start()
        ctrl.update_metadata("watch?v=TIb59hlprdA", "", 180.0)
        self.assertEqual(ctrl.current_slide.title, "")
        ctrl.update_metadata("All I Can See Is You", "r-906", 180.0)
        self.assertEqual(ctrl.current_slide.title, "All I Can See Is You")
        self.assertEqual(ctrl.current_slide.artist, "r-906")

    def test_lock_and_stream_error(self) -> None:
        env = RecordingEnv()
        ctrl = WallbeatController(AppConfig(shuffle=False), _make_slides(), env.hooks())
        ctrl.start()
        ctrl.on_super_m()  # Playing one.png

        ctrl.on_playback_error("Stream unavailable")
        self.assertEqual(ctrl.current_slide.id, "two.mp4")
        self.assertEqual(ctrl.state, PlaybackState.PLAYING)
        self.assertIn(("toast", "Stream unavailable"), env.events)

        ctrl.on_lock_or_suspend()
        self.assertEqual(ctrl.state, PlaybackState.IDLE)
        self.assertEqual(ctrl.position, 0.0)
        self.assertEqual(ctrl.panel_visibility, PanelVisibility.HIDDEN)

    def test_cli_parser(self) -> None:
        p = build_parser()
        self.assertEqual(p.parse_args(["super-m"]).command, "super-m")
        self.assertEqual(p.parse_args(["carousel-next"]).command, "carousel-next")
        self.assertEqual(p.parse_args(["carousel-prev"]).command, "carousel-prev")
        self.assertEqual(p.parse_args(["volume", "45"]).value, 45)
        self.assertEqual(p.parse_args(["seek", "-5"]).offset, "-5")


if __name__ == "__main__":
    unittest.main()
