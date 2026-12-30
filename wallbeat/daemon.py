"""Wallbeat daemon entrypoint (GTK4 + gtk4-layer-shell + Unix IPC + MPRIS2)."""

from __future__ import annotations

import ctypes
import json
import logging
import signal
import sys
import threading
from pathlib import Path
from typing import Any

# CRITICAL: libgtk4-layer-shell.so MUST be loaded before Wayland/GTK initializes!
for _lib_name in ("libgtk4-layer-shell.so", "libgtk4-layer-shell.so.0"):
    try:
        ctypes.CDLL(_lib_name)
        break
    except OSError:
        continue

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

from wallbeat.config import (
    IPC_SOCKET_PATH,
    ProbeCache,
    ensure_directories,
    load_config,
    save_config,
    scan_library,
)
from wallbeat.controller import ControllerHooks, WallbeatController
from wallbeat.hypr_watch import SystemWatchers
from wallbeat.models import AppConfig, PanelVisibility, PlaybackState, Slide, SongSource
from wallbeat.mpris_server import MprisServer
from wallbeat.players.base import PlayerCallbacks
from wallbeat.players.mpv_backend import MpvPlayer, fetch_youtube_track_info
from wallbeat.players.spotify import SpotifyPlayer
from wallbeat.ui.carousel import CarouselWindow
from wallbeat.ui.dock_window import DockWindow
from wallbeat.ui.hud_window import HudWindow
from wallbeat.ui.layer_helper import HAS_LAYER_SHELL, load_oxocarbon_css
from wallbeat.ui.selector import SelectorWindow
from wallbeat.ui.toast import ToastWindow
from wallbeat.wallpaper import WallpaperEngine, generate_carousel_png, generate_thumbnail, get_monitors

log = logging.getLogger("wallbeat")


class WallbeatDaemon(Gtk.Application):
    """Single-loop GLib/GTK4 daemon hosting playback, IPC, MPRIS2, and Wayland layer windows."""

    def __init__(self) -> None:
        super().__init__(
            application_id="dev.wallbeat.daemon",
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.cfg: AppConfig = load_config()
        ensure_directories(self.cfg)
        self.probe_cache = ProbeCache()
        self.wallpaper_engine = WallpaperEngine()

        self._carousel_timer_id: int = 0
        self._panel_timer_id: int = 0
        self._wp_preview_debounce_id: int = 0
        self._pending_preview_slide: Slide | None = None
        self._anim_timer_id: int = 0
        self._reload_debounce_id: int = 0
        self._desktop_covered: bool = False
        self._primary_monitor: str = "eDP-1"
        self._active_player_kind: str = "mpv"
        self._yt_meta_inflight: set[str] = set()

        self._monitors_list: list[Gio.FileMonitor] = []
        self._socket_service: Gio.SocketService | None = None

        player_cbs = PlayerCallbacks(
            on_track_end=lambda: GLib.idle_add(self._on_player_track_end),
            on_error=lambda msg: GLib.idle_add(self._on_player_error, msg),
            on_metadata=lambda t, a, d: GLib.idle_add(self._on_player_metadata, t, a, d),
            on_position=lambda p, d: GLib.idle_add(self._on_player_position, p, d),
        )
        self.mpv_player = MpvPlayer(player_cbs)
        self.spotify_player = SpotifyPlayer(player_cbs)

        slides = scan_library(self.cfg, self.probe_cache)
        hooks = ControllerHooks(
            apply_wallpaper=self._hook_apply_wallpaper,
            play_slide=self._hook_play_slide,
            pause_audio=self._hook_pause_audio,
            resume_audio=self._hook_resume_audio,
            stop_audio=self._hook_stop_audio,
            seek_audio=self._hook_seek_audio,
            set_audio_volume=self._hook_set_volume,
            start_carousel_timer=self._hook_start_carousel_timer,
            cancel_carousel_timer=self._hook_cancel_carousel_timer,
            set_panel_visibility=self._hook_set_panel_visibility,
            start_panel_timer=self._hook_start_panel_timer,
            cancel_panel_timer=self._hook_cancel_panel_timer,
            set_selector_visible=self._hook_set_selector_visible,
            set_carousel_visible=self._hook_set_carousel_visible,
            show_toast=self._hook_show_toast,
            persist_config=save_config,
            notify_state_changed=self._hook_notify_state_changed,
        )
        self.controller = WallbeatController(self.cfg, slides, hooks)
        self.mpris = MprisServer(self.controller)
        self.watchers = SystemWatchers(
            on_desktop_covered_changed=self._on_desktop_covered_changed,
            on_lock_or_suspend=self._on_lock_or_suspend,
            on_monitors_changed=self._on_monitors_changed,
        )

        self.dock_win: DockWindow | None = None
        self.hud_win: HudWindow | None = None
        self.selector_win: SelectorWindow | None = None
        self.carousel_win: CarouselWindow | None = None
        self.toast_win: ToastWindow | None = None

    # ------------------------------------------------------------------
    # Gtk.Application Lifecycle
    # ------------------------------------------------------------------

    def do_activate(self) -> None:
        if self.dock_win is not None:
            return
        if not HAS_LAYER_SHELL:
            log.error(
                "gtk4-layer-shell is required. Install dependencies with:\n"
                "  sudo pacman -S --needed gtk4-layer-shell mpv mpvpaper yt-dlp playerctl"
            )
            self.quit()
            return

        load_oxocarbon_css()
        _, self._primary_monitor = get_monitors()

        self.dock_win = DockWindow(
            self,
            monitor_name=self._primary_monitor,
            on_hover_changed=self.controller.set_panel_hovered,
            on_play_pause=self.controller.toggle_play_pause,
            on_prev=lambda: self.controller.media_skip(-1),
            on_next=lambda: self.controller.media_skip(+1),
            on_shuffle=self.controller.toggle_shuffle,
            on_loop=self.controller.toggle_loop,
            on_seek=self.controller.seek,
            on_seek_relative=self.controller.seek_relative,
            on_volume=self.controller.set_volume,
            on_open_selector=self.controller.open_selector,
        )
        self.hud_win = HudWindow(
            self,
            monitor_name=self._primary_monitor,
            on_hover_changed=self.controller.set_panel_hovered,
            on_dismiss=self.controller.dismiss_top_panel,
            on_play_pause=self.controller.toggle_play_pause,
            on_prev=lambda: self.controller.media_skip(-1),
            on_next=lambda: self.controller.media_skip(+1),
            on_shuffle=self.controller.toggle_shuffle,
            on_loop=self.controller.toggle_loop,
            on_seek=self.controller.seek,
            on_seek_relative=self.controller.seek_relative,
            on_volume=self.controller.set_volume,
            on_open_selector=self.controller.open_selector,
        )
        self.selector_win = SelectorWindow(
            self,
            monitor_name=self._primary_monitor,
            music_dir=self.cfg.music_dir,
            on_select_slide=lambda sid: self.controller.switch_wallpaper_by_id(sid, close_selector=True),
            on_pair_slide=self._handle_ui_pair_slide,
            on_close=self.controller.close_selector,
        )
        self.carousel_win = CarouselWindow(
            self,
            monitor_name=self._primary_monitor,
            on_step=self.controller.carousel_step,
            on_select_index=self.controller.carousel_select_index,
            on_confirm=self.controller.carousel_confirm,
            on_cancel=self.controller.carousel_cancel,
        )
        self.toast_win = ToastWindow(self, monitor_name=self._primary_monitor)

        # Start with clean unobstructed desktop (all overlays & dock hidden until invoked)
        self.dock_win.set_visible(False)
        self.hud_win.set_visible(False)
        self.selector_win.set_visible(False)
        self.carousel_win.set_visible(False)
        self.toast_win.set_visible(False)

        self._start_ipc_server()
        self._start_folder_monitors()
        self.mpris.start()
        self.watchers.start()

        self._warm_thumbnails_async(self.controller.slides)
        self.carousel_win.prewarm_surfaces_async(self.controller.slides)
        self._resolve_missing_yt_titles_async(self.controller.slides)
        self.controller.start()

        # Visualizer animation timer (~12 FPS, only draws when playing & panel is visible)
        self._anim_timer_id = GLib.timeout_add(85, self._on_anim_tick)

    def do_shutdown(self) -> None:
        for tid in (
            self._carousel_timer_id,
            self._panel_timer_id,
            self._wp_preview_debounce_id,
            self._anim_timer_id,
            self._reload_debounce_id,
        ):
            if tid:
                GLib.source_remove(tid)
        for mon in self._monitors_list:
            mon.cancel()
        if self._socket_service is not None:
            self._socket_service.stop()
        try:
            IPC_SOCKET_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        self.watchers.shutdown()
        self.mpris.shutdown()
        self.mpv_player.shutdown()
        self.spotify_player.shutdown()
        self.wallpaper_engine.shutdown()
        Gtk.Application.do_shutdown(self)

    # ------------------------------------------------------------------
    # Controller Hooks
    # ------------------------------------------------------------------

    def _hook_apply_wallpaper(self, slide: Slide) -> None:
        # While rapidly scrolling inside the slanted carousel, debounce compositor wallpaper swaps
        # by 130ms so the carousel glides at locked 60 FPS without queueing overlapping transitions.
        if self._wp_preview_debounce_id:
            GLib.source_remove(self._wp_preview_debounce_id)
            self._wp_preview_debounce_id = 0
            self._pending_preview_slide = None

        if self.controller.carousel_visible:
            self._pending_preview_slide = slide
            self._wp_preview_debounce_id = GLib.timeout_add(130, self._flush_debounced_wallpaper)
            return

        self.wallpaper_engine.apply_async(
            slide,
            on_done=lambda _s: GLib.idle_add(self._sync_ui_and_mpris),
        )

    def _flush_debounced_wallpaper(self) -> bool:
        self._wp_preview_debounce_id = 0
        slide = self._pending_preview_slide
        self._pending_preview_slide = None
        if slide is not None:
            self.wallpaper_engine.apply_async(
                slide,
                on_done=lambda _s: GLib.idle_add(self._sync_ui_and_mpris),
            )
        return False

    def _hook_play_slide(self, slide: Slide, start_pos: float) -> None:
        if slide.song_source == SongSource.SPOTIFY:
            self.mpv_player.stop()
            self._active_player_kind = "spotify"
            self.spotify_player.play(
                slide.song_uri,
                start_pos=start_pos,
                volume=self.cfg.volume,
            )
        else:
            self.spotify_player.stop()
            self._active_player_kind = "mpv"
            self.mpv_player.play(
                slide.song_uri,
                start_pos=start_pos,
                volume=self.cfg.volume,
                cache_audio=slide.cache_audio or self.cfg.yt_cache_audio,
                cache_dir=str(self.cfg.music_dir / ".yt-cache"),
            )

    def _active_player(self):
        return self.spotify_player if self._active_player_kind == "spotify" else self.mpv_player

    def _hook_pause_audio(self) -> None:
        self._active_player().pause()

    def _hook_resume_audio(self) -> None:
        self._active_player().resume()

    def _hook_stop_audio(self) -> None:
        self.mpv_player.stop()
        self.spotify_player.stop()

    def _hook_seek_audio(self, pos: float) -> None:
        self._active_player().seek(pos)
        self.mpris.emit_seeked(pos)

    def _hook_set_volume(self, vol: int) -> None:
        self.mpv_player.set_volume(vol)
        if self._active_player_kind == "spotify":
            self.spotify_player.set_volume(vol)

    def _hook_start_carousel_timer(self, seconds: int) -> None:
        self._hook_cancel_carousel_timer()
        self._carousel_timer_id = GLib.timeout_add_seconds(max(10, seconds), self._on_carousel_timeout)

    def _hook_cancel_carousel_timer(self) -> None:
        if self._carousel_timer_id:
            GLib.source_remove(self._carousel_timer_id)
            self._carousel_timer_id = 0

    def _on_carousel_timeout(self) -> bool:
        self._carousel_timer_id = 0
        self.controller.on_carousel_timer()
        return False

    def _hook_start_panel_timer(self, seconds: int) -> None:
        self._hook_cancel_panel_timer()
        self._panel_timer_id = GLib.timeout_add_seconds(max(1, seconds), self._on_panel_timeout)

    def _hook_cancel_panel_timer(self) -> None:
        if self._panel_timer_id:
            GLib.source_remove(self._panel_timer_id)
            self._panel_timer_id = 0

    def _on_panel_timeout(self) -> bool:
        self._panel_timer_id = 0
        self.controller.on_panel_idle_timeout()
        return False

    def _hook_set_panel_visibility(self, vis: PanelVisibility) -> None:
        if self.dock_win is None or self.hud_win is None:
            return
        if vis == PanelVisibility.TOP:
            _, focused_mon = get_monitors()
            self.hud_win.set_monitor(focused_mon)
            self._sync_ui_only()
            self.hud_win.set_visible(True)
            self.hud_win.present()
            self.dock_win.set_visible(False)
        elif vis == PanelVisibility.BOTTOM:
            self.dock_win.set_monitor(self._primary_monitor)
            self._sync_ui_only()
            self.dock_win.set_visible(True)
            self.dock_win.present()
            self.hud_win.set_visible(False)
        else:
            self.hud_win.set_visible(False)
            self.dock_win.set_visible(False)

    def _hook_set_selector_visible(self, visible: bool) -> None:
        if self.selector_win is None:
            return
        if visible:
            _, focused_mon = get_monitors()
            self.selector_win.set_monitor(focused_mon)
            cur_id = self.controller.current_slide.id if self.controller.current_slide else ""
            self.selector_win.set_slides(self.controller.slides, cur_id)
            self.selector_win.reset_for_show()
            self.selector_win.set_visible(True)
            self.selector_win.present()
        else:
            self.selector_win.set_visible(False)

    def _hook_set_carousel_visible(self, visible: bool, active_index: int) -> None:
        if self.carousel_win is None:
            return
        if visible:
            was_visible = self.carousel_win.get_visible()
            if not was_visible:
                _, focused_mon = get_monitors()
                self.carousel_win.set_monitor(focused_mon)
                self.carousel_win.set_visible(True)
                self.carousel_win.present()
            self.carousel_win.sync_carousel(self.controller.slides, active_index, animate=was_visible)
        else:
            self.carousel_win.set_visible(False)
            # Flush any debounced live preview immediately upon exiting the carousel
            if self._wp_preview_debounce_id:
                GLib.source_remove(self._wp_preview_debounce_id)
                self._wp_preview_debounce_id = 0
                pending = self._pending_preview_slide
                self._pending_preview_slide = None
                if pending is not None:
                    self.wallpaper_engine.apply_async(
                        pending,
                        on_done=lambda _s: GLib.idle_add(self._sync_ui_and_mpris),
                    )

    def _hook_show_toast(self, message: str) -> None:
        if self.toast_win is None:
            return
        _, focused_mon = get_monitors()
        self.toast_win.set_monitor(focused_mon)
        self.toast_win.show_message(message)

    def _hook_notify_state_changed(self) -> None:
        self._sync_ui_and_mpris()

    # ------------------------------------------------------------------
    # Player & System Watcher Callbacks (Main Thread)
    # ------------------------------------------------------------------

    def _on_player_track_end(self) -> bool:
        self.controller.on_track_end()
        return False

    def _on_player_error(self, message: str) -> bool:
        self.controller.on_playback_error(message)
        return False

    def _on_player_metadata(self, title: str, artist: str, dur: float) -> bool:
        self.controller.update_metadata(title, artist, dur)
        return False

    def _on_player_position(self, pos: float, dur: float) -> bool:
        self.controller.update_position(pos, dur)
        vis = self.controller.panel_visibility
        if vis == PanelVisibility.TOP or (vis == PanelVisibility.BOTTOM and not self._desktop_covered):
            self._sync_ui_only()
        return False

    def _on_desktop_covered_changed(self, covered: bool) -> bool:
        self._desktop_covered = covered
        self.wallpaper_engine.set_video_paused(covered)
        if not covered and self.controller.panel_visibility == PanelVisibility.BOTTOM:
            self._sync_ui_only()
        return False

    def _on_lock_or_suspend(self) -> bool:
        self.wallpaper_engine.set_video_paused(True)
        self.controller.on_lock_or_suspend()
        return False

    def _on_monitors_changed(self) -> bool:
        _, primary = get_monitors()
        self._primary_monitor = primary
        if self.dock_win is not None:
            self.dock_win.set_monitor(primary)
        cur = self.controller.current_slide
        if cur is not None:
            self.wallpaper_engine.apply_async(cur)
        return False

    def _on_anim_tick(self) -> bool:
        if self.controller.state != PlaybackState.PLAYING:
            return True
        vis = self.controller.panel_visibility
        if vis == PanelVisibility.TOP and self.hud_win is not None:
            self.hud_win.controls.visualizer.tick_animation()
        elif vis == PanelVisibility.BOTTOM and self.dock_win is not None and not self._desktop_covered:
            self.dock_win.controls.visualizer.tick_animation()
        return True

    def _sync_ui_only(self) -> None:
        cur = self.controller.current_slide
        prev_s, next_s = self.controller.get_adjacent_slides()
        kwargs = dict(
            current=cur,
            prev_slide=prev_s,
            next_slide=next_s,
            state=self.controller.state,
            position=self.controller.position,
            duration=self.controller.duration,
            shuffle=self.cfg.shuffle,
            loop=self.cfg.loop,
            volume=self.cfg.volume,
        )
        if self.dock_win is not None and self.controller.panel_visibility == PanelVisibility.BOTTOM:
            self.dock_win.controls.sync(**kwargs)
        if self.hud_win is not None and self.controller.panel_visibility == PanelVisibility.TOP:
            self.hud_win.controls.sync(**kwargs)

    def _sync_ui_and_mpris(self) -> bool:
        self._sync_ui_only()
        self.mpris.emit_properties_changed()
        return False

    # ------------------------------------------------------------------
    # Live Folder Monitors, Thumbnail Pre-warming & YouTube Title Resolver
    # ------------------------------------------------------------------

    def _start_folder_monitors(self) -> None:
        for folder in (self.cfg.wallpaper_dir, self.cfg.music_dir):
            if not folder.exists():
                continue
            try:
                gfile = Gio.File.new_for_path(str(folder))
                mon = gfile.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                mon.connect("changed", self._on_folder_changed)
                self._monitors_list.append(mon)
            except Exception as exc:
                log.warning("Could not watch directory %s: %s", folder, exc)

    def _on_folder_changed(
        self,
        _monitor: Gio.FileMonitor,
        file_a: Gio.File,
        file_b: Gio.File | None,
        event_type: Gio.FileMonitorEvent,
    ) -> None:
        # Preserve song pairings instantaneously when a wallpaper is renamed in place
        if event_type == Gio.FileMonitorEvent.RENAMED and file_a is not None and file_b is not None:
            self._migrate_renamed_file(file_a.get_path(), file_b.get_path())
        if self._reload_debounce_id:
            GLib.source_remove(self._reload_debounce_id)
        self._reload_debounce_id = GLib.timeout_add(350, self._do_reload_library)

    def _migrate_renamed_file(self, old_path: str | None, new_path: str | None) -> None:
        if not old_path or not new_path:
            return
        try:
            old_id = Path(old_path).relative_to(self.cfg.wallpaper_dir).as_posix()
            new_id = Path(new_path).relative_to(self.cfg.wallpaper_dir).as_posix()
        except ValueError:
            return
        changed = False
        if old_id in self.cfg.overrides and new_id not in self.cfg.overrides:
            self.cfg.overrides[new_id] = self.cfg.overrides.pop(old_id)
            changed = True
        if self.cfg.current_slide_id == old_id:
            self.cfg.current_slide_id = new_id
            changed = True
        if changed:
            save_config(self.cfg)
            log.info("Migrated wallpaper pairing on live rename: %s -> %s", old_id, new_id)

    def _do_reload_library(self) -> bool:
        self._reload_debounce_id = 0
        self.cfg = load_config()
        slides = scan_library(self.cfg, self.probe_cache)
        self.controller.config = self.cfg
        self.controller.reload_slides(slides)
        self._warm_thumbnails_async(slides)
        if self.carousel_win is not None:
            self.carousel_win.prewarm_surfaces_async(slides)
            if self.controller.carousel_visible:
                self.carousel_win.sync_carousel(
                    self.controller.slides,
                    self.controller.carousel_index,
                    animate=False,
                )
        self._resolve_missing_yt_titles_async(slides)
        if self.selector_win is not None and self.controller.selector_visible:
            cur_id = self.controller.current_slide.id if self.controller.current_slide else ""
            self.selector_win.set_slides(self.controller.slides, cur_id)
        return False

    def _handle_ui_pair_slide(
        self,
        slide_id: str,
        source: SongSource,
        uri: str,
        title: str,
        artist: str,
        cache_audio: bool,
    ) -> None:
        self.controller.set_slide_pairing(
            slide_id,
            source,
            uri,
            title=title,
            artist=artist,
            cache_audio=cache_audio,
        )
        self._do_reload_library()

    def _warm_thumbnails_async(self, slides: list[Slide]) -> None:
        snapshot = list(slides)

        def _worker() -> None:
            updated = False
            for s in snapshot:
                if s.thumbnail_path is None:
                    res = generate_thumbnail(s)
                    if res is not None:
                        updated = True
                if s.carousel_png_path is None:
                    generate_carousel_png(s)
            if updated:
                GLib.idle_add(self._sync_ui_and_mpris)

        threading.Thread(target=_worker, daemon=True, name="wallbeat-thumbs").start()

    def _resolve_missing_yt_titles_async(self, slides: list[Slide]) -> None:
        """Auto-populate real YouTube title & artist into playlist.toml when left blank."""
        pending = [
            s
            for s in slides
            if s.song_source == SongSource.YOUTUBE
            and s.song_uri
            and not s.title
            and s.id not in self._yt_meta_inflight
        ]
        if not pending:
            return

        for s in pending:
            self._yt_meta_inflight.add(s.id)

        def _worker() -> None:
            resolved: list[tuple[str, str, str, float]] = []
            for s in pending:
                try:
                    t, a, d = fetch_youtube_track_info(s.song_uri)
                    if t or a or d > 0:
                        resolved.append((s.id, t, a, d))
                finally:
                    self._yt_meta_inflight.discard(s.id)
            if resolved:
                GLib.idle_add(self._apply_resolved_yt_titles, resolved)

        threading.Thread(target=_worker, daemon=True, name="wallbeat-yt-meta").start()

    def _apply_resolved_yt_titles(self, resolved: list[tuple[str, str, str, float]]) -> bool:
        changed = False
        by_id = {s.id: s for s in self.controller.slides}
        for sid, title, artist, dur in resolved:
            ov = self.cfg.overrides.get(sid)
            if ov is not None and not ov.title and title:
                ov.title = title
                if not ov.artist and artist:
                    ov.artist = artist
                changed = True
            slide = by_id.get(sid)
            if slide is not None:
                if title and not slide.title:
                    slide.title = title
                if artist and not slide.artist:
                    slide.artist = artist
                if dur > 0 and slide.duration <= 0:
                    slide.duration = dur
        if changed:
            save_config(self.cfg)
        self._sync_ui_and_mpris()
        if self.selector_win is not None and self.controller.selector_visible:
            cur_id = self.controller.current_slide.id if self.controller.current_slide else ""
            self.selector_win.set_slides(self.controller.slides, cur_id)
        return False

    # ------------------------------------------------------------------
    # Unix Domain Socket IPC Server (for `wallbeat` CLI / Hyprland binds)
    # ------------------------------------------------------------------

    def _start_ipc_server(self) -> None:
        IPC_SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            IPC_SOCKET_PATH.unlink(missing_ok=True)
        except OSError:
            pass

        service = Gio.SocketService.new()
        addr = Gio.UnixSocketAddress.new(str(IPC_SOCKET_PATH))
        service.add_address(addr, Gio.SocketType.STREAM, Gio.SocketProtocol.DEFAULT, None)
        service.connect("incoming", self._on_ipc_incoming)
        service.start()
        self._socket_service = service

    def _on_ipc_incoming(
        self,
        _service: Gio.SocketService,
        connection: Gio.SocketConnection,
        _source_obj: Any,
    ) -> bool:
        try:
            istream = connection.get_input_stream()
            data = istream.read_bytes(8192, None).get_data() or b""
            line = data.decode("utf-8", errors="replace").strip().splitlines()[0]
            req = json.loads(line)
            resp = self._dispatch_ipc(str(req.get("cmd", "")), req.get("args") or {})
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}

        try:
            ostream = connection.get_output_stream()
            ostream.write_all((json.dumps(resp) + "\n").encode("utf-8"), None)
            connection.close(None)
        except Exception:
            pass
        return True

    def _dispatch_ipc(self, cmd: str, args: dict[str, Any]) -> dict[str, Any]:
        ctrl = self.controller
        if cmd == "super-m":
            ctrl.on_super_m()
        elif cmd == "selector":
            ctrl.toggle_selector()
        elif cmd == "carousel-next":
            ctrl.carousel_step(+1)
        elif cmd == "carousel-prev":
            ctrl.carousel_step(-1)
        elif cmd == "next":
            ctrl.cycle_wallpaper_manual(+1)
        elif cmd == "prev":
            ctrl.cycle_wallpaper_manual(-1)
        elif cmd == "skip-next":
            ctrl.media_skip(+1)
        elif cmd == "skip-prev":
            ctrl.media_skip(-1)
        elif cmd == "play-pause":
            ctrl.toggle_play_pause()
        elif cmd == "pause":
            ctrl.pause()
        elif cmd == "resume":
            ctrl.resume()
        elif cmd == "stop":
            ctrl.hard_stop(hide_panel=True)
        elif cmd == "toggle-shuffle":
            ctrl.toggle_shuffle()
        elif cmd == "toggle-loop":
            ctrl.toggle_loop()
        elif cmd == "volume":
            ctrl.set_volume(int(args.get("value", ctrl.config.volume)))
        elif cmd == "seek":
            raw = str(args.get("offset", "0")).strip()
            if raw.startswith(("+", "-")):
                ctrl.seek_relative(float(raw))
            else:
                ctrl.seek(float(raw))
        elif cmd == "reload":
            self._do_reload_library()
        elif cmd == "pair":
            src = SongSource(str(args.get("source", "none")))
            self._handle_ui_pair_slide(
                str(args.get("slide_id", "")),
                src,
                str(args.get("uri", "")),
                str(args.get("title", "")),
                str(args.get("artist", "")),
                bool(args.get("cache_audio", False)),
            )
        elif cmd == "status":
            return {"ok": True, **ctrl.status_snapshot()}
        else:
            return {"ok": False, "error": f"Unknown command: {cmd}"}
        return {"ok": True, "state": ctrl.state.value}


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    app = WallbeatDaemon()

    def _handle_sig(_signum: int, _frame: Any) -> None:
        GLib.idle_add(app.quit)

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    return int(app.run(sys.argv[:1]))


if __name__ == "__main__":
    raise SystemExit(main())
