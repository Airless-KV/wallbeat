"""Core Wallbeat state machine — pure logic, decoupled from GTK for deterministic testing."""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import Callable

from wallbeat.models import (
    AppConfig,
    PanelVisibility,
    PlaybackState,
    Slide,
    SlideOverride,
    SongSource,
)

log = logging.getLogger(__name__)

TOP_IDLE_DROP_SEC = 4
BOTTOM_IDLE_HIDE_SEC = 30


def _is_placeholder_title(text: str) -> bool:
    t = text.strip().lower()
    if not t:
        return True
    return (
        t.startswith("http://")
        or t.startswith("https://")
        or t.startswith("watch?v=")
        or "youtube.com/" in t
        or "youtu.be/" in t
    )


@dataclass
class ControllerHooks:
    """Side-effect callbacks injected by the daemon (or fakes in tests)."""

    apply_wallpaper: Callable[[Slide], None]
    play_slide: Callable[[Slide, float], None]
    pause_audio: Callable[[], None]
    resume_audio: Callable[[], None]
    stop_audio: Callable[[], None]
    seek_audio: Callable[[float], None]
    set_audio_volume: Callable[[int], None]
    start_carousel_timer: Callable[[int], None]
    cancel_carousel_timer: Callable[[], None]
    set_panel_visibility: Callable[[PanelVisibility], None]
    start_panel_timer: Callable[[int], None]
    cancel_panel_timer: Callable[[], None]
    set_selector_visible: Callable[[bool], None]
    set_carousel_visible: Callable[[bool, int], None]
    show_toast: Callable[[str], None]
    persist_config: Callable[[AppConfig], None]
    notify_state_changed: Callable[[], None]


class WallbeatController:
    """Implements all Wallbeat carousel, playback, panel auto-hide, and pairing rules."""

    def __init__(self, config: AppConfig, slides: list[Slide], hooks: ControllerHooks) -> None:
        self.config = config
        self.slides: list[Slide] = list(slides)
        self.hooks = hooks

        self.state: PlaybackState = PlaybackState.IDLE
        self.panel_visibility: PanelVisibility = PanelVisibility.HIDDEN
        self.panel_hovered: bool = False

        self.current_index: int = 0
        self.position: float = 0.0
        self.duration: float = 0.0
        self.selector_visible: bool = False

        # Slanted strip carousel state (Super + Alt + Left/Right)
        self.carousel_visible: bool = False
        self.carousel_index: int = 0
        self._carousel_origin_index: int = 0

        self._consecutive_errors: int = 0
        self._restore_initial_index()

    @property
    def hud_visible(self) -> bool:
        return self.panel_visibility == PanelVisibility.TOP

    def _restore_initial_index(self) -> None:
        if not self.slides:
            self.current_index = 0
            return
        if self.config.current_slide_id:
            for idx, s in enumerate(self.slides):
                if s.id == self.config.current_slide_id:
                    self.current_index = idx
                    return
        self.current_index = 0

    def start(self) -> None:
        """Apply initial wallpaper, keep control panel hidden, and start 5-min rotation timer."""
        cur = self.current_slide
        if cur is not None:
            self.config.current_slide_id = cur.id
            self.hooks.apply_wallpaper(cur)
        self._set_panel_visibility(PanelVisibility.HIDDEN)
        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    @property
    def current_slide(self) -> Slide | None:
        if not self.slides or not (0 <= self.current_index < len(self.slides)):
            return None
        return self.slides[self.current_index]

    def get_adjacent_slides(self) -> tuple[Slide | None, Slide | None]:
        """Return (prev_slide, next_slide) for low-opacity preview cards."""
        n = len(self.slides)
        if n <= 1:
            return None, None
        only_paired = self.state == PlaybackState.PLAYING
        prev_idx = self._find_step_index(-1, only_paired=only_paired, allow_random=False)
        next_idx = self._find_step_index(+1, only_paired=only_paired, allow_random=False)
        prev_s = self.slides[prev_idx] if prev_idx is not None else None
        next_s = self.slides[next_idx] if next_idx is not None else None
        return prev_s, next_s

    def _find_step_index(
        self,
        direction: int,
        *,
        only_paired: bool,
        allow_random: bool = True,
        from_index: int | None = None,
    ) -> int | None:
        n = len(self.slides)
        if n == 0:
            return None
        base = self.current_index if from_index is None else from_index
        if n == 1:
            if only_paired and not self.slides[0].has_song:
                return None
            return 0

        if allow_random and self.config.shuffle and direction > 0:
            candidates = [
                i
                for i, s in enumerate(self.slides)
                if i != base and (not only_paired or s.has_song)
            ]
            if not candidates:
                return base if (not only_paired or self.slides[base].has_song) else None
            return random.choice(candidates)

        for step in range(1, n + 1):
            idx = (base + direction * step) % n
            if not only_paired or self.slides[idx].has_song:
                return idx
        return None

    def _restart_carousel_timer(self) -> None:
        self.hooks.cancel_carousel_timer()
        if len(self.slides) > 1 and self.state in (PlaybackState.IDLE, PlaybackState.PAUSED):
            self.hooks.start_carousel_timer(self.config.rotate_interval_sec)

    # ------------------------------------------------------------------
    # Two-Stage Auto-Hiding Control Panel (TOP 4s -> BOTTOM 30s -> HIDDEN)
    # ------------------------------------------------------------------

    def _set_panel_visibility(self, vis: PanelVisibility) -> None:
        self.hooks.cancel_panel_timer()
        self.panel_visibility = vis
        self.hooks.set_panel_visibility(vis)
        if vis == PanelVisibility.TOP and not self.panel_hovered:
            self.hooks.start_panel_timer(TOP_IDLE_DROP_SEC)
        elif vis == PanelVisibility.BOTTOM and not self.panel_hovered:
            self.hooks.start_panel_timer(BOTTOM_IDLE_HIDE_SEC)
        self.hooks.notify_state_changed()

    def set_panel_hovered(self, hovered: bool) -> None:
        """Pause auto-drop / auto-hide timers while user hovers over the control panel."""
        if self.panel_hovered == hovered:
            return
        self.panel_hovered = hovered
        if hovered:
            self.hooks.cancel_panel_timer()
        else:
            if self.panel_visibility == PanelVisibility.TOP:
                self.hooks.start_panel_timer(TOP_IDLE_DROP_SEC)
            elif self.panel_visibility == PanelVisibility.BOTTOM:
                self.hooks.start_panel_timer(BOTTOM_IDLE_HIDE_SEC)

    def note_panel_interaction(self) -> None:
        """Reset active panel timer on click, seek, or key press inside the controls."""
        if self.panel_hovered:
            self.hooks.cancel_panel_timer()
            return
        if self.panel_visibility == PanelVisibility.TOP:
            self.hooks.start_panel_timer(TOP_IDLE_DROP_SEC)
        elif self.panel_visibility == PanelVisibility.BOTTOM:
            self.hooks.start_panel_timer(BOTTOM_IDLE_HIDE_SEC)

    def on_panel_idle_timeout(self) -> None:
        """Called when the 4s TOP timer or 30s BOTTOM timer fires."""
        if self.panel_hovered:
            return
        if self.panel_visibility == PanelVisibility.TOP:
            self._set_panel_visibility(PanelVisibility.BOTTOM)
        elif self.panel_visibility == PanelVisibility.BOTTOM:
            self._set_panel_visibility(PanelVisibility.HIDDEN)

    def dismiss_top_panel(self) -> None:
        """Esc or manual dismiss drops panel from TOP -> BOTTOM without stopping playback."""
        if self.panel_visibility == PanelVisibility.TOP:
            self.panel_hovered = False
            self._set_panel_visibility(PanelVisibility.BOTTOM)

    # ------------------------------------------------------------------
    # Keybind & UI Actions
    # ------------------------------------------------------------------

    def on_super_m(self) -> None:
        """Super + M state machine:
        - IDLE: start current wallpaper's paired song & bring controls UP to Layer 3 (TOP).
        - PLAYING or PAUSED: bring controls UP to Layer 3 (TOP) (or drop to BOTTOM if already TOP).
        """
        if self.selector_visible:
            self.close_selector()
        if self.carousel_visible:
            self.carousel_confirm()

        cur = self.current_slide
        if cur is None:
            self.hooks.show_toast("No wallpapers in ~/Pictures/Wallpapers")
            return

        if self.state == PlaybackState.IDLE:
            if not cur.has_song:
                self.hooks.show_toast("No song paired — press Super + Shift + M to pair")
                return
            self._start_playback(cur, start_pos=0.0)
            self._set_panel_visibility(PanelVisibility.TOP)
            return

        # While PLAYING or PAUSED, Super + M pulls controls up to TOP (or drops if already TOP)
        if self.panel_visibility == PanelVisibility.TOP:
            self.dismiss_top_panel()
        else:
            self._set_panel_visibility(PanelVisibility.TOP)

    def toggle_selector(self) -> None:
        if self.selector_visible:
            self.close_selector()
        else:
            self.open_selector()

    def open_selector(self) -> None:
        if self.carousel_visible:
            self.carousel_cancel()
        if self.panel_visibility == PanelVisibility.TOP:
            self._set_panel_visibility(PanelVisibility.BOTTOM)
        self.selector_visible = True
        self.hooks.set_selector_visible(True)
        self.hooks.notify_state_changed()

    def close_selector(self) -> None:
        if not self.selector_visible:
            return
        self.selector_visible = False
        self.hooks.set_selector_visible(False)
        self.hooks.notify_state_changed()

    # ------------------------------------------------------------------
    # Slanted Parallelogram Carousel Picker (Super + Alt + Left/Right)
    # ------------------------------------------------------------------

    def carousel_step(self, direction: int) -> None:
        """Open (if closed) and step through the slanted carousel, applying wallpapers live.
        Any currently playing song keeps playing uninterrupted until the user exits the carousel.
        """
        if not self.slides:
            self.hooks.show_toast("No wallpapers in ~/Pictures/Wallpapers")
            return

        if self.selector_visible:
            self.close_selector()
        if self.panel_visibility == PanelVisibility.TOP:
            self._set_panel_visibility(PanelVisibility.BOTTOM)

        if not self.carousel_visible:
            self._carousel_origin_index = self.current_index
            self.carousel_index = self.current_index
            self.carousel_visible = True

        n = len(self.slides)
        self.carousel_index = (self.carousel_index + direction) % n
        target = self.slides[self.carousel_index]
        # Apply wallpaper live immediately without touching playback!
        self.hooks.apply_wallpaper(target)
        self.hooks.set_carousel_visible(True, self.carousel_index)
        self.hooks.notify_state_changed()

    def carousel_select_index(self, index: int) -> None:
        """Click a specific slice in the slanted carousel -> apply live & exit."""
        if not self.slides or not (0 <= index < len(self.slides)):
            return
        if not self.carousel_visible:
            self._carousel_origin_index = self.current_index
            self.carousel_visible = True
        self.carousel_index = index
        self.hooks.apply_wallpaper(self.slides[index])
        self.carousel_confirm()

    def carousel_confirm(self) -> None:
        """Exit the slanted carousel keeping the chosen wallpaper.
        - If PLAYING and the newly chosen wallpaper has a song -> switch straight to playing it!
        - If PLAYING and the newly chosen wallpaper has no song -> stop cleanly (IDLE).
        - If IDLE/PAUSED -> stay silent (clearing any paused timestamp if wallpaper changed).
        """
        if not self.carousel_visible:
            return
        self.carousel_visible = False
        self.hooks.set_carousel_visible(False, self.carousel_index)

        changed = self.carousel_index != self._carousel_origin_index
        was_playing = self.state == PlaybackState.PLAYING
        self.current_index = self.carousel_index
        target = self.current_slide
        if target is not None:
            self.config.current_slide_id = target.id
            self.hooks.persist_config(self.config)

        if changed:
            if was_playing and target is not None and target.has_song:
                self._start_playback(target, start_pos=0.0)
                return
            if self.state != PlaybackState.IDLE:
                self.hooks.stop_audio()
            self.state = PlaybackState.IDLE
            self.position = 0.0
            self.duration = target.duration if target else 0.0
            self._restart_carousel_timer()

        self.hooks.notify_state_changed()

    def carousel_cancel(self) -> None:
        """Cancel the slanted carousel (Esc): restore original wallpaper and keep song untouched."""
        if not self.carousel_visible:
            return
        self.carousel_visible = False
        self.hooks.set_carousel_visible(False, self._carousel_origin_index)

        if self.carousel_index != self._carousel_origin_index:
            self.current_index = self._carousel_origin_index
            orig = self.current_slide
            if orig is not None:
                self.hooks.apply_wallpaper(orig)
        self.hooks.notify_state_changed()

    # ------------------------------------------------------------------
    # Playback Lifecycle
    # ------------------------------------------------------------------

    def _start_playback(self, slide: Slide, *, start_pos: float = 0.0) -> None:
        self.hooks.cancel_carousel_timer()
        self.state = PlaybackState.PLAYING
        self.position = max(0.0, start_pos)
        self.duration = slide.duration
        self._consecutive_errors = 0
        self.hooks.play_slide(slide, self.position)
        self.hooks.notify_state_changed()

    def toggle_play_pause(self) -> None:
        """Center Play/Pause button (and XF86AudioPlay / Noctalia bar PlayPause)."""
        self.note_panel_interaction()
        cur = self.current_slide
        if cur is None:
            self.hooks.show_toast("No wallpapers in ~/Pictures/Wallpapers")
            return

        if self.state == PlaybackState.PLAYING:
            self.pause()
        elif self.state == PlaybackState.PAUSED:
            self.resume()
        else:
            if not cur.has_song:
                self.hooks.show_toast("No song paired — press Super + Shift + M to pair")
                return
            self._start_playback(cur, start_pos=0.0)

    def pause(self) -> None:
        """Explicit Pause: preserves timestamp and restarts the 5-minute carousel countdown."""
        if self.state != PlaybackState.PLAYING:
            return
        self.state = PlaybackState.PAUSED
        self.hooks.pause_audio()
        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    def resume(self) -> None:
        """Resume from saved timestamp on the current wallpaper."""
        cur = self.current_slide
        if cur is None or not cur.has_song:
            return
        if self.state == PlaybackState.PAUSED:
            self.hooks.cancel_carousel_timer()
            self.state = PlaybackState.PLAYING
            self.hooks.resume_audio()
            self.hooks.notify_state_changed()
        elif self.state == PlaybackState.IDLE:
            self._start_playback(cur, start_pos=0.0)

    def hard_stop(self, *, hide_panel: bool = True) -> None:
        """Hard stop: clears timestamp, stops audio, returns to IDLE with 5-min carousel."""
        was_active = self.state != PlaybackState.IDLE
        self.state = PlaybackState.IDLE
        self.position = 0.0
        self.duration = self.current_slide.duration if self.current_slide else 0.0
        if was_active:
            self.hooks.stop_audio()
        if hide_panel and self.panel_visibility != PanelVisibility.HIDDEN:
            self.panel_hovered = False
            self._set_panel_visibility(PanelVisibility.HIDDEN)
        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    def switch_wallpaper_manual(self, index: int, *, close_selector: bool = True) -> None:
        """Manual wallpaper switch (Selector grid or CLI next/prev): stops song, clears timestamp."""
        if not self.slides or not (0 <= index < len(self.slides)):
            return
        if close_selector and self.selector_visible:
            self.close_selector()
        if self.carousel_visible:
            self.carousel_visible = False
            self.hooks.set_carousel_visible(False, index)

        self.current_index = index
        target = self.slides[index]
        self.config.current_slide_id = target.id
        self.hooks.persist_config(self.config)

        if self.state != PlaybackState.IDLE:
            self.hooks.stop_audio()
        self.state = PlaybackState.IDLE
        self.position = 0.0
        self.duration = target.duration
        if self.panel_visibility == PanelVisibility.TOP:
            self._set_panel_visibility(PanelVisibility.BOTTOM)

        self.hooks.apply_wallpaper(target)
        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    def switch_wallpaper_by_id(self, slide_id: str, *, close_selector: bool = True) -> bool:
        for idx, s in enumerate(self.slides):
            if s.id == slide_id:
                self.switch_wallpaper_manual(idx, close_selector=close_selector)
                return True
        return False

    def cycle_wallpaper_manual(self, direction: int) -> None:
        """Immediate CLI next/prev: cycle wallpaper silently (includes songless wallpapers)."""
        if not self.slides:
            return
        target_idx = self._find_step_index(direction, only_paired=False, allow_random=False)
        if target_idx is not None:
            self.switch_wallpaper_manual(target_idx, close_selector=False)

    def media_skip(self, direction: int) -> None:
        """Music controls Prev/Next (or Prev/Next preview cards, or XF86AudioNext/Prev).
        - If PLAYING: switches to prev/next paired wallpaper and plays its song immediately.
        - If IDLE or PAUSED: switches wallpaper silently (clears timestamp).
        """
        self.note_panel_interaction()
        if not self.slides:
            return
        if self.state != PlaybackState.PLAYING:
            target_idx = self._find_step_index(direction, only_paired=False, allow_random=False)
            if target_idx is not None:
                self.switch_wallpaper_manual(target_idx, close_selector=False)
            return

        target_idx = self._find_step_index(direction, only_paired=True, allow_random=(direction > 0))
        if target_idx is None:
            self.hard_stop(hide_panel=False)
            self.hooks.show_toast("No paired songs available")
            return

        self.current_index = target_idx
        target = self.slides[target_idx]
        self.config.current_slide_id = target.id
        self.hooks.persist_config(self.config)
        self.hooks.apply_wallpaper(target)
        self._start_playback(target, start_pos=0.0)

    def on_carousel_timer(self) -> None:
        """Fires every 5 minutes while IDLE or PAUSED: rotates wallpaper silently, clears timestamp."""
        if self.state == PlaybackState.PLAYING or self.carousel_visible or len(self.slides) <= 1:
            return
        target_idx = self._find_step_index(+1, only_paired=False, allow_random=True)
        if target_idx is None:
            return

        if self.state == PlaybackState.PAUSED:
            self.hooks.stop_audio()
            self.state = PlaybackState.IDLE

        self.current_index = target_idx
        target = self.slides[target_idx]
        self.config.current_slide_id = target.id
        self.position = 0.0
        self.duration = target.duration
        self.hooks.persist_config(self.config)
        self.hooks.apply_wallpaper(target)
        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    def on_track_end(self) -> None:
        """Called when the current song reaches natural EOF while PLAYING."""
        if self.state != PlaybackState.PLAYING:
            return
        cur = self.current_slide
        if cur is None:
            self.hard_stop()
            return

        if self.config.loop:
            self._start_playback(cur, start_pos=0.0)
            return

        target_idx = self._find_step_index(+1, only_paired=True, allow_random=True)
        if target_idx is None:
            self.hard_stop(hide_panel=False)
            return

        self.current_index = target_idx
        target = self.slides[target_idx]
        self.config.current_slide_id = target.id
        self.hooks.persist_config(self.config)
        if not self.carousel_visible:
            self.hooks.apply_wallpaper(target)
        self._start_playback(target, start_pos=0.0)

    def on_playback_error(self, message: str) -> None:
        """Called when a local file is unreadable or a YouTube stream fails."""
        self.hooks.show_toast(message or "Stream unavailable")
        if self.state != PlaybackState.PLAYING:
            return

        paired_count = sum(1 for s in self.slides if s.has_song)
        self._consecutive_errors += 1
        if paired_count <= 1 or self._consecutive_errors >= paired_count:
            self.hard_stop(hide_panel=False)
            return

        target_idx = self._find_step_index(+1, only_paired=True, allow_random=True)
        if target_idx is None or target_idx == self.current_index:
            self.hard_stop(hide_panel=False)
            return

        self.current_index = target_idx
        target = self.slides[target_idx]
        self.config.current_slide_id = target.id
        self.hooks.persist_config(self.config)
        self.hooks.apply_wallpaper(target)
        self.position = 0.0
        self.duration = target.duration
        self.hooks.play_slide(target, 0.0)
        self.hooks.notify_state_changed()

    def on_lock_or_suspend(self) -> None:
        """Lockscreen (Super+L / hypridle) or suspend -> immediate hard-stop."""
        if self.selector_visible:
            self.close_selector()
        if self.carousel_visible:
            self.carousel_cancel()
        self.hard_stop(hide_panel=True)

    # ------------------------------------------------------------------
    # Transport Controls (Seek, Volume, Shuffle, Loop)
    # ------------------------------------------------------------------

    def seek(self, position_sec: float) -> None:
        self.note_panel_interaction()
        if self.state == PlaybackState.IDLE:
            return
        clamped = max(0.0, position_sec)
        if self.duration > 0:
            clamped = min(clamped, self.duration)
        self.position = clamped
        self.hooks.seek_audio(clamped)
        self.hooks.notify_state_changed()

    def seek_relative(self, delta_sec: float) -> None:
        self.seek(self.position + delta_sec)

    def set_volume(self, volume: int) -> None:
        self.note_panel_interaction()
        clamped = max(0, min(100, int(volume)))
        if self.config.volume == clamped:
            return
        self.config.volume = clamped
        self.hooks.set_audio_volume(clamped)
        self.hooks.persist_config(self.config)
        self.hooks.notify_state_changed()

    def toggle_shuffle(self) -> None:
        self.note_panel_interaction()
        self.config.shuffle = not self.config.shuffle
        self.hooks.persist_config(self.config)
        self.hooks.notify_state_changed()

    def toggle_loop(self) -> None:
        self.note_panel_interaction()
        self.config.loop = not self.config.loop
        self.hooks.persist_config(self.config)
        self.hooks.notify_state_changed()

    def update_position(self, pos: float, dur: float) -> None:
        if self.state == PlaybackState.IDLE:
            return
        self.position = max(0.0, pos)
        if dur > 0:
            self.duration = dur
            if self.current_slide and self.current_slide.duration <= 0:
                self.current_slide.duration = dur

    def update_metadata(self, title: str, artist: str, dur: float) -> None:
        cur = self.current_slide
        if cur is None:
            return
        changed = False
        if title and not _is_placeholder_title(title) and _is_placeholder_title(cur.title):
            cur.title = title.strip()
            changed = True
        if artist and not cur.artist:
            cur.artist = artist.strip()
            changed = True
        if dur > 0 and cur.duration <= 0:
            cur.duration = dur
            self.duration = dur
            changed = True
        if changed:
            self.hooks.notify_state_changed()

    # ------------------------------------------------------------------
    # Library Updates & Song Pairing
    # ------------------------------------------------------------------

    def reload_slides(self, new_slides: list[Slide]) -> None:
        cur_id = self.current_slide.id if self.current_slide else self.config.current_slide_id
        self.slides = list(new_slides)
        if not self.slides:
            self.current_index = 0
            if self.state != PlaybackState.IDLE:
                self.hard_stop()
            self.hooks.notify_state_changed()
            return

        found = next((i for i, s in enumerate(self.slides) if s.id == cur_id), None)
        if found is not None:
            self.current_index = found
        else:
            self.current_index = min(self.current_index, len(self.slides) - 1)
            if self.state != PlaybackState.IDLE:
                self.hard_stop()
            cur = self.current_slide
            if cur is not None:
                self.config.current_slide_id = cur.id
                self.hooks.apply_wallpaper(cur)

        self._restart_carousel_timer()
        self.hooks.notify_state_changed()

    def set_slide_pairing(
        self,
        slide_id: str,
        source: SongSource,
        uri: str,
        *,
        title: str = "",
        artist: str = "",
        cache_audio: bool = False,
    ) -> bool:
        if source == SongSource.NONE and not uri:
            self.config.overrides.pop(slide_id, None)
        else:
            self.config.overrides[slide_id] = SlideOverride(
                source=source,
                uri=uri.strip(),
                title=title.strip(),
                artist=artist.strip(),
                cache_audio=cache_audio,
            )
        self.hooks.persist_config(self.config)
        return True

    def status_snapshot(self) -> dict:
        cur = self.current_slide
        prev_s, next_s = self.get_adjacent_slides()
        return {
            "state": self.state.value,
            "panel_visibility": self.panel_visibility.value,
            "hud_visible": self.hud_visible,
            "selector_visible": self.selector_visible,
            "carousel_visible": self.carousel_visible,
            "position": round(self.position, 2),
            "duration": round(self.duration, 2),
            "volume": self.config.volume,
            "shuffle": self.config.shuffle,
            "loop": self.config.loop,
            "rotate_interval_sec": self.config.rotate_interval_sec,
            "slide_count": len(self.slides),
            "paired_count": sum(1 for s in self.slides if s.has_song),
            "current": cur.to_dict() if cur else None,
            "prev": prev_s.to_dict() if prev_s else None,
            "next": next_s.to_dict() if next_s else None,
        }
