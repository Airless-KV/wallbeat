"""Interactive Oxocarbon Cairo time visualizer with click/drag rewind & seek."""

from __future__ import annotations

import hashlib
import math
from typing import Callable

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def format_mmss(seconds: float) -> str:
    s = max(0, int(seconds))
    m, sec = divmod(s, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def _build_waveform(seed_text: str, count: int = 76) -> list[float]:
    """Generate a smooth, deterministic bar profile for a given slide/track."""
    digest = hashlib.sha256((seed_text or "wallbeat").encode("utf-8")).digest()
    raw: list[float] = []
    for i in range(count):
        b = digest[i % len(digest)]
        wave = 0.5 + 0.5 * math.sin(i * 0.42 + (b / 255.0) * math.tau)
        val = 0.22 + 0.68 * (0.55 * (b / 255.0) + 0.45 * wave)
        raw.append(val)
    # Slight smoothing pass for a clean modern waveform silhouette
    smooth: list[float] = []
    for i in range(count):
        lo = raw[max(0, i - 1)]
        hi = raw[min(count - 1, i + 1)]
        smooth.append(max(0.18, min(0.98, 0.25 * lo + 0.5 * raw[i] + 0.25 * hi)))
    return smooth


class TimeVisualizer(Gtk.Box):
    """Seekable waveform timeline with elapsed / total timestamps."""

    def __init__(
        self,
        *,
        on_seek: Callable[[float], None],
        on_seek_relative: Callable[[float], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._on_seek = on_seek
        self._on_seek_relative = on_seek_relative

        self._position: float = 0.0
        self._duration: float = 0.0
        self._playing: bool = False
        self._phase: float = 0.0
        self._seed: str = ""
        self._bars: list[float] = _build_waveform("wallbeat")
        self._hover_ratio: float | None = None
        self._dragging: bool = False

        self._lbl_elapsed = Gtk.Label(label="00:00")
        self._lbl_elapsed.add_css_class("wb-time-label")
        self._lbl_elapsed.set_xalign(1.0)

        self._lbl_total = Gtk.Label(label="00:00")
        self._lbl_total.add_css_class("wb-time-label")
        self._lbl_total.set_xalign(0.0)

        self._area = Gtk.DrawingArea()
        self._area.set_content_width(600)
        self._area.set_content_height(28)
        self._area.set_hexpand(True)
        self._area.set_draw_func(self._on_draw)

        self._setup_gestures()

        self.append(self._lbl_elapsed)
        self.append(self._area)
        self.append(self._lbl_total)

    def _setup_gestures(self) -> None:
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_pressed)
        self._area.add_controller(click)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self._area.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self._area.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self._area.add_controller(scroll)

    def _ratio_from_x(self, x: float) -> float:
        w = max(1, self._area.get_width())
        return max(0.0, min(1.0, x / w))

    def _emit_seek_ratio(self, ratio: float) -> None:
        if self._duration <= 0:
            return
        target = ratio * self._duration
        self._position = target
        self._lbl_elapsed.set_text(format_mmss(target))
        self._area.queue_draw()
        self._on_seek(target)

    def _on_pressed(self, _gesture: Gtk.GestureClick, _n: int, x: float, _y: float) -> None:
        self._emit_seek_ratio(self._ratio_from_x(x))

    def _on_drag_begin(self, _gesture: Gtk.GestureDrag, x: float, _y: float) -> None:
        self._dragging = True
        self._drag_start_x = x
        self._hover_ratio = self._ratio_from_x(x)
        self._area.queue_draw()

    def _on_drag_update(self, _gesture: Gtk.GestureDrag, offset_x: float, _offset_y: float) -> None:
        if not self._dragging:
            return
        ratio = self._ratio_from_x(self._drag_start_x + offset_x)
        self._hover_ratio = ratio
        if self._duration > 0:
            self._lbl_elapsed.set_text(format_mmss(ratio * self._duration))
        self._area.queue_draw()

    def _on_drag_end(self, _gesture: Gtk.GestureDrag, offset_x: float, _offset_y: float) -> None:
        if not self._dragging:
            return
        self._dragging = False
        ratio = self._ratio_from_x(self._drag_start_x + offset_x)
        self._emit_seek_ratio(ratio)

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, _y: float) -> None:
        self._hover_ratio = self._ratio_from_x(x)
        self._area.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        if not self._dragging:
            self._hover_ratio = None
            self._area.queue_draw()

    def _on_scroll(self, _ctrl: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        if self._duration <= 0:
            return False
        delta = -5.0 if dy > 0 else 5.0
        self._on_seek_relative(delta)
        return True

    def set_track(self, seed: str, position: float, duration: float, playing: bool) -> None:
        if seed != self._seed:
            self._seed = seed
            self._bars = _build_waveform(seed)
        if not self._dragging:
            self._position = max(0.0, position)
            self._lbl_elapsed.set_text(format_mmss(self._position))
        self._duration = max(0.0, duration)
        self._playing = playing
        self._lbl_total.set_text(format_mmss(self._duration))
        self._area.queue_draw()

    def tick_animation(self) -> None:
        if not self._playing:
            return
        self._phase = (self._phase + 0.22) % math.tau
        self._area.queue_draw()

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, width: int, height: int) -> None:
        if width <= 4 or height <= 4:
            return

        n = len(self._bars)
        gap = 3.0
        bar_w = max(2.0, (width - gap * (n - 1)) / n)
        mid_y = height / 2.0
        max_h = height - 4.0

        progress = (self._position / self._duration) if self._duration > 0 else 0.0
        if self._dragging and self._hover_ratio is not None:
            progress = self._hover_ratio
        progress = max(0.0, min(1.0, progress))

        for i, base_amp in enumerate(self._bars):
            x = i * (bar_w + gap)
            ratio = (i + 0.5) / n
            amp = base_amp
            if self._playing:
                # Subtle lively motion strongest near the playhead
                dist = abs(ratio - progress)
                boost = max(0.0, 1.0 - dist * 5.0)
                pulse = 0.14 * math.sin(self._phase * 1.6 + i * 0.65) * (0.35 + 0.65 * boost)
                amp = max(0.16, min(1.0, base_amp + pulse))

            h = max(3.0, amp * max_h)
            y = mid_y - h / 2.0

            if ratio <= progress:
                # Noctalia Oxocarbon Blue (#33b1ff) -> Teal (#3ddbd9) gradient along played bars
                t = ratio / max(0.01, progress)
                r = (0x33 + (0x3D - 0x33) * t) / 255.0
                g = (0xB1 + (0xDB - 0xB1) * t) / 255.0
                b = (0xFF + (0xD9 - 0xFF) * t) / 255.0
                cr.set_source_rgba(r, g, b, 0.96)
            elif self._hover_ratio is not None and ratio <= self._hover_ratio:
                cr.set_source_rgba(0x82 / 255.0, 0xCF / 255.0, 0xFF / 255.0, 0.48)
            else:
                cr.set_source_rgba(0x52 / 255.0, 0x52 / 255.0, 0x52 / 255.0, 0.65)

            radius = min(bar_w / 2.0, h / 2.0)
            self._rounded_rect(cr, x, y, bar_w, h, radius)
            cr.fill()

        # Playhead indicator
        if self._duration > 0:
            px = max(2.0, min(width - 2.0, progress * width))
            cr.set_source_rgba(0xF2 / 255.0, 0xF4 / 255.0, 0xF8 / 255.0, 0.95)
            self._rounded_rect(cr, px - 1.5, 1.0, 3.0, height - 2.0, 1.5)
            cr.fill()

    @staticmethod
    def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
