"""Shared Oxocarbon controls bar matching Noctalia Media panel & Hyprland styling."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GdkPixbuf, Gtk, Pango

from wallbeat.models import PlaybackState, Slide
from wallbeat.ui.icons import make_icon, set_icon
from wallbeat.ui.visualizer import TimeVisualizer


def _load_mini_picture(path: Path | None, width: int = 50, height: int = 30) -> Gtk.Picture:
    pic = Gtk.Picture()
    pic.set_size_request(width, height)
    pic.set_content_fit(Gtk.ContentFit.COVER)
    pic.set_can_shrink(True)
    pic.add_css_class("wb-preview-thumb")
    if path and path.exists():
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), width, height, False)
            pic.set_pixbuf(pb)
        except Exception:
            pass
    return pic


class _PreviewCard(Gtk.Button):
    """Unified low-opacity Prev/Next skip button with integrated art preview & skip icon."""

    def __init__(self, direction: str, on_click: Callable[[], None]) -> None:
        super().__init__()
        self.add_css_class("wb-preview-card")
        self.set_focusable(False)
        self.set_size_request(252, 46)
        self.set_hexpand(False)
        self.connect("clicked", lambda _b: on_click())

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.set_valign(Gtk.Align.CENTER)
        row.set_hexpand(True)

        self._thumb = _load_mini_picture(None)
        self._thumb_path: str = ""

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_col.set_valign(Gtk.Align.CENTER)
        text_col.set_hexpand(True)

        is_prev = direction == "PREV"
        lbl_dir = Gtk.Label(label=direction)
        lbl_dir.add_css_class("wb-preview-dir")
        lbl_dir.set_xalign(0.0 if is_prev else 1.0)

        self._lbl_title = Gtk.Label(label="—")
        self._lbl_title.add_css_class("wb-preview-title")
        self._lbl_title.set_xalign(0.0 if is_prev else 1.0)
        self._lbl_title.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl_title.set_max_width_chars(20)

        text_col.append(lbl_dir)
        text_col.append(self._lbl_title)

        skip_icon = make_icon("skip-back" if is_prev else "skip-forward", color="#dde1e6", size=14)
        skip_icon.set_margin_start(2 if is_prev else 0)
        skip_icon.set_margin_end(0 if is_prev else 2)

        if is_prev:
            row.append(skip_icon)
            row.append(self._thumb)
            row.append(text_col)
        else:
            row.append(text_col)
            row.append(self._thumb)
            row.append(skip_icon)

        self.set_child(row)

    def update_slide(self, slide: Slide | None) -> None:
        if slide is None:
            self.set_visible(False)
            return
        self.set_visible(True)
        self._lbl_title.set_text(slide.display_title if slide.has_song else slide.display_name)
        img = slide.thumbnail_path or slide.poster_path or (
            slide.wallpaper_path
            if slide.wallpaper_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            else None
        )
        img_str = str(img) if img else ""
        if img_str != self._thumb_path:
            self._thumb_path = img_str
            if img and img.exists():
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(img_str, 50, 30, False)
                    self._thumb.set_pixbuf(pb)
                except Exception:
                    pass


class ControlsWidget(Gtk.Box):
    """Symmetrical centered Oxocarbon control tray matching Noctalia's Media style."""

    def __init__(
        self,
        *,
        hud_mode: bool,
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_shuffle: Callable[[], None],
        on_loop: Callable[[], None],
        on_seek: Callable[[float], None],
        on_seek_relative: Callable[[float], None],
        on_volume: Callable[[int], None],
        on_open_selector: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("wb-controls-shell")
        if hud_mode:
            self.add_css_class("wb-hud-mode")
        self.set_size_request(760, -1)

        self._updating_vol = False
        self._last_play_icon = ""
        self._last_vol_icon = ""
        self._last_shuffle_active: bool | None = None
        self._last_loop_active: bool | None = None

        # ── Row 1: Track Header + Source Pill + Wallpapers Button ──
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.set_valign(Gtk.Align.CENTER)

        self._lbl_title = Gtk.Label(label="No wallpapers")
        self._lbl_title.add_css_class("wb-track-title")
        self._lbl_title.set_xalign(0.0)
        self._lbl_title.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl_title.set_max_width_chars(40)

        self._lbl_artist = Gtk.Label(label="")
        self._lbl_artist.add_css_class("wb-track-artist")
        self._lbl_artist.set_xalign(0.0)
        self._lbl_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self._lbl_artist.set_max_width_chars(28)
        self._lbl_artist.set_hexpand(True)

        self._badge = Gtk.Label(label="NO SONG")
        self._badge.add_css_class("wb-badge")
        self._badge.add_css_class("wb-badge-none")
        self._badge_class = "wb-badge-none"

        btn_sel = Gtk.Button()
        btn_sel.add_css_class("wb-pair-btn")
        btn_sel.set_focusable(False)
        btn_sel.set_tooltip_text("Open Wallpaper Selector (Super + Shift + M)")
        sel_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sel_row.set_valign(Gtk.Align.CENTER)
        sel_row.append(make_icon("grid", color="#dde1e6", size=13))
        sel_row.append(Gtk.Label(label="Wallpapers"))
        btn_sel.set_child(sel_row)
        btn_sel.connect("clicked", lambda _b: on_open_selector())

        header.append(self._lbl_title)
        header.append(self._lbl_artist)
        header.append(self._badge)
        header.append(btn_sel)

        # ── Row 2: Interactive Seekable Time Visualizer ──
        self.visualizer = TimeVisualizer(on_seek=on_seek, on_seek_relative=on_seek_relative)

        # ── Row 3: Perfectly Centered Symmetrical Transport Row (NO duplicate skip buttons) ──
        transport = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        transport.set_halign(Gtk.Align.CENTER)
        transport.set_valign(Gtk.Align.CENTER)

        self._shuffle_icon = make_icon("shuffle", color="#dde1e6", size=16)
        self._btn_shuffle = Gtk.Button()
        self._btn_shuffle.set_child(self._shuffle_icon)
        self._btn_shuffle.add_css_class("wb-ghost-btn")
        self._btn_shuffle.set_size_request(36, 36)
        self._btn_shuffle.set_valign(Gtk.Align.CENTER)
        self._btn_shuffle.set_focusable(False)
        self._btn_shuffle.set_tooltip_text("Shuffle")
        self._btn_shuffle.connect("clicked", lambda _b: on_shuffle())

        self._prev_preview = _PreviewCard("PREV", on_prev)
        self._prev_preview.set_tooltip_text("Previous song & wallpaper")

        self._play_icon = make_icon("play", color="#161616", size=20)
        self._btn_play = Gtk.Button()
        self._btn_play.set_child(self._play_icon)
        self._btn_play.add_css_class("wb-btn-play")
        self._btn_play.set_size_request(44, 44)
        self._btn_play.set_valign(Gtk.Align.CENTER)
        self._btn_play.set_focusable(False)
        self._btn_play.set_tooltip_text("Play / Pause")
        self._btn_play.connect("clicked", lambda _b: on_play_pause())

        self._next_preview = _PreviewCard("NEXT", on_next)
        self._next_preview.set_tooltip_text("Next song & wallpaper")

        self._loop_icon = make_icon("repeat", color="#dde1e6", size=16)
        self._btn_loop = Gtk.Button()
        self._btn_loop.set_child(self._loop_icon)
        self._btn_loop.add_css_class("wb-ghost-btn")
        self._btn_loop.set_size_request(36, 36)
        self._btn_loop.set_valign(Gtk.Align.CENTER)
        self._btn_loop.set_focusable(False)
        self._btn_loop.set_tooltip_text("Loop current song")
        self._btn_loop.connect("clicked", lambda _b: on_loop())

        for w in (
            self._btn_shuffle,
            self._prev_preview,
            self._btn_play,
            self._next_preview,
            self._btn_loop,
        ):
            transport.append(w)

        # ── Row 4: Centered Volume Bar Directly Below Play/Pause ──
        vol_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        vol_row.set_halign(Gtk.Align.CENTER)
        vol_row.set_valign(Gtk.Align.CENTER)
        vol_row.set_margin_top(2)

        self._vol_icon = make_icon("volume-high", color="#dde1e6", size=15)
        self._vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self._vol_scale.set_draw_value(False)
        self._vol_scale.add_css_class("wb-volume")
        self._vol_scale.set_size_request(280, -1)
        self._vol_scale.set_value(70)
        self._vol_scale.set_tooltip_text("Wallbeat volume (independent)")
        self._vol_scale.connect("value-changed", self._handle_volume_changed)
        self._on_volume = on_volume

        self._lbl_vol = Gtk.Label(label="70%")
        self._lbl_vol.add_css_class("wb-vol-label")
        self._lbl_vol.set_xalign(0.0)

        vol_row.append(self._vol_icon)
        vol_row.append(self._vol_scale)
        vol_row.append(self._lbl_vol)

        self.append(header)
        self.append(self.visualizer)
        self.append(transport)
        self.append(vol_row)

    def _handle_volume_changed(self, scale: Gtk.Scale) -> None:
        if self._updating_vol:
            return
        val = int(round(scale.get_value()))
        self._update_vol_visuals(val)
        self._on_volume(val)

    def _update_vol_visuals(self, val: int) -> None:
        self._lbl_vol.set_text(f"{val}%")
        icon_name = "volume-mute" if val <= 0 else ("volume-low" if val < 45 else "volume-high")
        if icon_name != self._last_vol_icon:
            self._last_vol_icon = icon_name
            set_icon(self._vol_icon, icon_name, color="#dde1e6", size=15)

    def sync(
        self,
        *,
        current: Slide | None,
        prev_slide: Slide | None,
        next_slide: Slide | None,
        state: PlaybackState,
        position: float,
        duration: float,
        shuffle: bool,
        loop: bool,
        volume: int,
    ) -> None:
        if current is None:
            self._lbl_title.set_text("Add wallpapers to ~/Pictures/Wallpapers")
            self._lbl_artist.set_text("")
            self._set_badge("NO SONG", "wb-badge-none")
            self.visualizer.set_track("empty", 0.0, 0.0, False)
        else:
            self._lbl_title.set_text(current.display_title if current.has_song else current.display_name)
            self._lbl_artist.set_text(current.display_artist)
            self._set_badge(current.source_badge, f"wb-badge-{current.song_source.value}")
            self.visualizer.set_track(
                current.id,
                position,
                duration if duration > 0 else current.duration,
                state == PlaybackState.PLAYING,
            )

        self._prev_preview.update_slide(prev_slide)
        self._next_preview.update_slide(next_slide)

        is_playing = state == PlaybackState.PLAYING
        play_icon_name = "pause" if is_playing else "play"
        if play_icon_name != self._last_play_icon:
            self._last_play_icon = play_icon_name
            set_icon(self._play_icon, play_icon_name, color="#161616", size=20)

        if shuffle != self._last_shuffle_active:
            self._last_shuffle_active = shuffle
            self._set_toggle(self._btn_shuffle, shuffle)
            set_icon(self._shuffle_icon, "shuffle", color="#33b1ff" if shuffle else "#dde1e6", size=16)

        if loop != self._last_loop_active:
            self._last_loop_active = loop
            self._set_toggle(self._btn_loop, loop)
            set_icon(self._loop_icon, "repeat", color="#33b1ff" if loop else "#dde1e6", size=16)

        if int(round(self._vol_scale.get_value())) != volume:
            self._updating_vol = True
            self._vol_scale.set_value(volume)
            self._update_vol_visuals(volume)
            self._updating_vol = False

    def _set_badge(self, text: str, css_cls: str) -> None:
        self._badge.set_text(text)
        if css_cls != self._badge_class:
            self._badge.remove_css_class(self._badge_class)
            self._badge.add_css_class(css_cls)
            self._badge_class = css_cls

    @staticmethod
    def _set_toggle(btn: Gtk.Button, active: bool) -> None:
        if active:
            btn.add_css_class("wb-active")
        else:
            btn.remove_css_class("wb-active")
