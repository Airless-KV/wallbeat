"""Layer-3 (overlay) slanted parallelogram wallpaper carousel picker (Super + Alt + Left/Right).

Architecture for locked 60 FPS scrolling:
- Zero pure-Python pixel loops: loads pre-scaled 440x400 cached PNGs directly in C via
  cairo.ImageSurface.create_from_png().
- Zero main-thread disk I/O inside _on_draw(): missing PNGs/surfaces load asynchronously on a
  background thread and trigger queue_draw() when ready.
- Smooth scroll accumulator supporting both discrete mouse wheels and continuous touchpads.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from wallbeat.models import Slide, SongSource
from wallbeat.ui.layer_helper import configure_layer_window, find_gdk_monitor, update_layer_monitor
from wallbeat.wallpaper import generate_carousel_png

log = logging.getLogger(__name__)

SOURCE_COLORS: dict[SongSource, tuple[float, float, float]] = {
    SongSource.LOCAL: (0x3D / 255.0, 0xDB / 255.0, 0xD9 / 255.0),
    SongSource.VIDEO_AUDIO: (0x82 / 255.0, 0xCF / 255.0, 0xFF / 255.0),
    SongSource.YOUTUBE: (0xEE / 255.0, 0x53 / 255.0, 0x96 / 255.0),
    SongSource.SPOTIFY: (0xBE / 255.0, 0x95 / 255.0, 0xFF / 255.0),
    SongSource.NONE: (0x52 / 255.0, 0x52 / 255.0, 0x52 / 255.0),
}


class CarouselWindow(Gtk.ApplicationWindow):
    """Full-width slanted parallelogram wallpaper carousel picker on Layer 3 overlay."""

    STRIP_HEIGHT = 400
    SKEW_PX = 82.0
    SLICE_GAP = 8.0
    DWELL_MS = 1500  # 1.5 seconds auto-confirm on highlighted slice

    def __init__(
        self,
        app: Gtk.Application,
        *,
        monitor_name: str,
        on_step: Callable[[int], None],
        on_select_index: Callable[[int], None],
        on_confirm: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        super().__init__(application=app, title="wallbeat-carousel")
        self.add_css_class("wallbeat-window")
        self.set_decorated(False)
        # Must remain resizable so gtk4-layer-shell stretches left+right anchors to full monitor width
        self.set_resizable(True)

        self._on_step = on_step
        self._on_select_index = on_select_index
        self._on_confirm = on_confirm
        self._on_cancel = on_cancel

        self._slides: list[Slide] = []
        self._selected_index: int = 0
        self._anim_offset: float = 0.0
        self._anim_timer_id: int = 0
        self._scroll_accum: float = 0.0

        # Unified 1.5s dwell selection (works for BOTH keyboard highlight AND mouse hover)
        self._hovered_slot: int | None = None
        self._hovered_slide_idx: int | None = None
        self._dwell_target_slot: int | None = None
        self._dwell_target_slide_idx: int | None = None
        self._dwell_start: float = 0.0
        self._dwell_timer_id: int = 0
        self._last_pointer_xy: tuple[float, float] | None = None

        # Pre-decoded Cairo ImageSurfaces (C-level PNG decode, never blocks _on_draw)
        self._surface_cache: dict[str, cairo.ImageSurface] = {}
        self._loading_ids: set[str] = set()
        self._hit_regions: list[tuple[int, int, float, float, float, float]] = []

        configure_layer_window(
            self,
            namespace="wallbeat-carousel",
            layer="overlay",
            anchors=["left", "right"],
            margins={"left": 0, "right": 0},
            keyboard_mode="exclusive",
            monitor_name=monitor_name,
            exclusive_zone=-1,
        )
        self._apply_monitor_width(monitor_name)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_hexpand(True)
        root.set_halign(Gtk.Align.FILL)
        root.set_valign(Gtk.Align.CENTER)

        self._area = Gtk.DrawingArea()
        self._area.set_content_height(self.STRIP_HEIGHT)
        self._area.set_hexpand(True)
        self._area.set_halign(Gtk.Align.FILL)
        self._area.set_draw_func(self._on_draw)

        self._hint = Gtk.Label(
            label="← / →  Hold or scroll to slide   •   Pause / Hover 1.5s or Click to choose   •   Esc  Cancel"
        )
        self._hint.add_css_class("wb-carousel-hint")
        self._hint.set_halign(Gtk.Align.CENTER)

        root.append(self._area)
        root.append(self._hint)
        self.set_child(root)

        self._setup_input()

    def _setup_input(self) -> None:
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_clicked)
        self._area.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_enter)
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self._area.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_scroll)
        self._area.add_controller(scroll)

    # ------------------------------------------------------------------
    # Async C-Level Surface Pre-loading (Zero Blocking in _on_draw)
    # ------------------------------------------------------------------

    @staticmethod
    def _surface_key(slide: Slide) -> str:
        try:
            st = slide.wallpaper_path.stat()
            return f"{slide.id}:{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            return slide.id

    def prewarm_surfaces_async(self, slides: list[Slide]) -> None:
        """Decode cached 440x400 PNGs into Cairo surfaces off the main thread."""
        to_load: list[tuple[str, Slide]] = []
        for s in slides:
            key = self._surface_key(s)
            if key not in self._surface_cache and key not in self._loading_ids:
                to_load.append((key, s))
                self._loading_ids.add(key)
        if not to_load:
            return

        def _worker() -> None:
            for key, slide in to_load:
                try:
                    png_path = slide.carousel_png_path
                    if png_path is None or not png_path.exists():
                        png_path = generate_carousel_png(slide)
                    surf: cairo.ImageSurface | None = None
                    if png_path is not None and png_path.exists():
                        surf = cairo.ImageSurface.create_from_png(str(png_path))
                    if surf is not None:
                        GLib.idle_add(self._store_surface, key, surf)
                except Exception as exc:
                    log.debug("Carousel PNG load failed for %s: %s", slide.id, exc)
                finally:
                    GLib.idle_add(self._loading_ids.discard, key)

        threading.Thread(target=_worker, daemon=True, name="wallbeat-carousel-tex").start()

    def _store_surface(self, cache_key: str, surf: cairo.ImageSurface) -> bool:
        if len(self._surface_cache) > 64:
            self._surface_cache.clear()
        self._surface_cache[cache_key] = surf
        if self.get_visible():
            self._area.queue_draw()
        return False

    # ------------------------------------------------------------------
    # Unified 1.5-Second Dwell Auto-Confirm (Highlighted Slice + Hover)
    # ------------------------------------------------------------------

    def _cancel_dwell(self) -> None:
        if self._dwell_timer_id:
            GLib.source_remove(self._dwell_timer_id)
            self._dwell_timer_id = 0
        self._dwell_start = 0.0
        self._dwell_target_slot = None
        self._dwell_target_slide_idx = None

    def _start_dwell(self, rel_slot: int, slide_idx: int) -> None:
        self._cancel_dwell()
        self._dwell_target_slot = rel_slot
        self._dwell_target_slide_idx = slide_idx
        self._dwell_start = time.monotonic()
        self._dwell_timer_id = GLib.timeout_add(30, self._on_dwell_tick)

    def _on_dwell_tick(self) -> bool:
        if not self.get_visible() or self._dwell_target_slide_idx is None:
            self._dwell_timer_id = 0
            self._dwell_start = 0.0
            return False

        elapsed_ms = (time.monotonic() - self._dwell_start) * 1000.0
        if elapsed_ms >= self.DWELL_MS:
            target_idx = self._dwell_target_slide_idx
            self._cancel_dwell()
            self._hovered_slot = None
            self._hovered_slide_idx = None
            if target_idx == self._selected_index:
                self._on_confirm()
            else:
                self._on_select_index(target_idx)
            return False

        self._area.queue_draw()
        return True

    # ------------------------------------------------------------------
    # Input Handlers (Native Hold-to-Repeat + Smooth Scroll Accumulator)
    # ------------------------------------------------------------------

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval in (Gdk.KEY_Left, Gdk.KEY_h, Gdk.KEY_H):
            self._hovered_slot = None
            self._hovered_slide_idx = None
            self._on_step(-1)
            return True
        if keyval in (Gdk.KEY_Right, Gdk.KEY_l, Gdk.KEY_L):
            self._hovered_slot = None
            self._hovered_slide_idx = None
            self._on_step(+1)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self._cancel_dwell()
            self._on_confirm()
            return True
        if keyval == Gdk.KEY_Escape:
            self._cancel_dwell()
            self._on_cancel()
            return True
        return False

    def _on_scroll(self, _ctrl: Gtk.EventControllerScroll, dx: float, dy: float) -> bool:
        delta = dy if abs(dy) >= abs(dx) else dx
        if delta == 0.0:
            return False
        # Accumulate smooth touchpad deltas while firing immediately on discrete wheel clicks (±1.0)
        self._scroll_accum += delta
        step = 0
        if self._scroll_accum >= 0.65:
            step = +1
            self._scroll_accum = 0.0
        elif self._scroll_accum <= -0.65:
            step = -1
            self._scroll_accum = 0.0
        if step != 0:
            self._hovered_slot = None
            self._hovered_slide_idx = None
            self._on_step(step)
        return True

    def _hit_test(self, x: float, y: float) -> tuple[int, int] | None:
        for rel_slot, slide_idx, bx, w, top_y, bot_y in reversed(self._hit_regions):
            if not (top_y <= y <= bot_y):
                continue
            t = (y - top_y) / max(1.0, bot_y - top_y)
            skew_at_y = self.SKEW_PX * (1.0 - t)
            left_edge = bx + skew_at_y
            right_edge = left_edge + w
            if left_edge <= x <= right_edge:
                return rel_slot, slide_idx
        return None

    def _on_enter(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        self._last_pointer_xy = (x, y)

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if self._last_pointer_xy is not None:
            dx = x - self._last_pointer_xy[0]
            dy = y - self._last_pointer_xy[1]
            if dx * dx + dy * dy < 16.0 and self._hovered_slot is None:
                return
        self._last_pointer_xy = (x, y)

        hit = self._hit_test(x, y)
        if hit is None:
            if self._hovered_slot is not None:
                self._hovered_slot = None
                self._hovered_slide_idx = None
                self._start_dwell(0, self._selected_index)
                self._area.queue_draw()
            return

        rel_slot, slide_idx = hit
        if rel_slot != self._hovered_slot:
            self._hovered_slot = rel_slot
            self._hovered_slide_idx = slide_idx
            self._start_dwell(rel_slot, slide_idx)
            self._area.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        self._last_pointer_xy = None
        if self._hovered_slot is not None:
            self._hovered_slot = None
            self._hovered_slide_idx = None
            if self.get_visible() and self._slides:
                self._start_dwell(0, self._selected_index)
            self._area.queue_draw()

    def _on_clicked(self, _gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        self._cancel_dwell()
        hit = self._hit_test(x, y)
        if hit is not None:
            self._on_select_index(hit[1])
        else:
            self._on_cancel()

    def set_visible(self, visible: bool) -> None:
        if not visible:
            self._cancel_dwell()
            self._hovered_slot = None
            self._hovered_slide_idx = None
            self._last_pointer_xy = None
            self._scroll_accum = 0.0
        super().set_visible(visible)

    def _apply_monitor_width(self, monitor_name: str | None) -> None:
        mon = find_gdk_monitor(monitor_name)
        width = mon.get_geometry().width if mon is not None else 1920
        self.set_default_size(max(800, width), self.STRIP_HEIGHT + 44)

    def set_monitor(self, monitor_name: str) -> None:
        update_layer_monitor(self, monitor_name)
        self._apply_monitor_width(monitor_name)

    def sync_carousel(self, slides: list[Slide], active_index: int, *, animate: bool = True) -> None:
        self._slides = list(slides)
        n = len(self._slides)
        if n == 0:
            self._cancel_dwell()
            self._area.queue_draw()
            return

        prev_idx = self._selected_index
        self._selected_index = active_index % n
        self._hovered_slot = None
        self._hovered_slide_idx = None

        # Kick off background PNG surface loading for any not-yet-cached slides
        self.prewarm_surfaces_async(self._slides)

        if animate and self.get_visible() and n > 1:
            diff = self._selected_index - prev_idx
            if diff > n / 2:
                diff -= n
            elif diff < -n / 2:
                diff += n
            # Clamp accumulated offset so rapid key-repeat stays ultra-snappy
            self._anim_offset = max(-2.5, min(2.5, self._anim_offset + diff))
            self._ensure_anim_running()
        else:
            self._anim_offset = 0.0

        # Always start/reset the 1.5s dwell countdown on the newly highlighted slice
        self._start_dwell(0, self._selected_index)
        self._area.queue_draw()

    def _ensure_anim_running(self) -> None:
        if self._anim_timer_id:
            return
        self._anim_timer_id = GLib.timeout_add(16, self._on_anim_frame)

    def _on_anim_frame(self) -> bool:
        if not self.get_visible():
            self._anim_timer_id = 0
            self._anim_offset = 0.0
            return False
        if abs(self._anim_offset) < 0.01:
            self._anim_offset = 0.0
            self._anim_timer_id = 0
            self._area.queue_draw()
            return False
        # Fast exponential ease-out (~60 FPS)
        self._anim_offset *= 0.64
        self._area.queue_draw()
        return True

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, width: int, height: int) -> None:
        self._hit_regions.clear()
        n = len(self._slides)
        if n == 0 or width <= 20 or height <= 20:
            return

        top_y = 14.0
        bot_y = height - 14.0
        slice_h = bot_y - top_y
        skew = self.SKEW_PX

        # Translucent Oxocarbon dark ribbon behind the slanted slices
        cr.set_source_rgba(0x16 / 255.0, 0x16 / 255.0, 0x16 / 255.0, 0.72)
        cr.rectangle(0, top_y - 6, width, slice_h + 12)
        cr.fill()

        visible_slots = [-3, -2, -1, 0, 1, 2, 3]
        base_w = min(295.0, max(200.0, (width + skew) / 6.6))
        active_w = base_w * 1.30
        center_x = width / 2.0

        ordered_slots = sorted(visible_slots, key=lambda r: (r == 0, -abs(r)))

        for rel in ordered_slots:
            slide_idx = (self._selected_index + rel) % n
            slide = self._slides[slide_idx]
            eff_rel = rel + self._anim_offset

            is_active = rel == 0
            is_hovered = self._hovered_slot == rel
            is_dwell_target = self._dwell_target_slot == rel and self._dwell_start > 0.0

            w = active_w if is_active else base_w
            if eff_rel == 0:
                cx = center_x
            else:
                step = base_w + self.SLICE_GAP
                extra = (active_w - base_w) / 2.0
                cx = center_x + eff_rel * step + math.copysign(extra, eff_rel) * min(1.0, abs(eff_rel))

            bx = cx - (w + skew) / 2.0
            self._hit_regions.append((rel, slide_idx, bx, w, top_y, bot_y))

            cr.save()
            self._parallelogram_path(cr, bx, top_y, w, slice_h, skew)
            cr.clip()

            surf = self._surface_cache.get(self._surface_key(slide))
            if surf is not None:
                sw, sh = surf.get_width(), surf.get_height()
                box_w = w + skew
                scale = max(box_w / max(1, sw), slice_h / max(1, sh))
                cr.save()
                cr.translate(bx + box_w / 2.0, top_y + slice_h / 2.0)
                cr.scale(scale, scale)
                cr.set_source_surface(surf, -sw / 2.0, -sh / 2.0)
                cr.paint()
                cr.restore()
            else:
                cr.set_source_rgba(0x26 / 255.0, 0x26 / 255.0, 0x26 / 255.0, 0.95)
                cr.paint()

            if not is_active:
                dim = 0.12 if is_hovered else 0.34
                cr.set_source_rgba(0x16 / 255.0, 0x16 / 255.0, 0x16 / 255.0, dim)
                cr.paint()

            if is_active or is_hovered:
                grad = cairo.LinearGradient(0, bot_y - 105, 0, bot_y)
                grad.add_color_stop_rgba(0.0, 0x16 / 255.0, 0x16 / 255.0, 0x16 / 255.0, 0.0)
                grad.add_color_stop_rgba(1.0, 0x16 / 255.0, 0x16 / 255.0, 0x16 / 255.0, 0.90)
                cr.set_source(grad)
                cr.rectangle(bx, bot_y - 105, w + skew, 105)
                cr.fill()

                self._draw_slice_caption(cr, slide, bx + 16.0, bot_y - 18.0, w - 26.0)

            # 1.5s Oxocarbon dwell progress bar along the bottom edge of the highlighted slice
            if is_dwell_target:
                dwell_ratio = min(
                    1.0,
                    max(0.0, ((time.monotonic() - self._dwell_start) * 1000.0) / self.DWELL_MS),
                )
                bar_h = 5.0
                bar_y = bot_y - bar_h
                cr.set_source_rgba(0x39 / 255.0, 0x39 / 255.0, 0x39 / 255.0, 0.85)
                cr.rectangle(bx, bar_y, w, bar_h)
                cr.fill()

                pgrad = cairo.LinearGradient(bx, bar_y, bx + w, bar_y)
                pgrad.add_color_stop_rgba(0.0, 0x78 / 255.0, 0xA9 / 255.0, 0xFF / 255.0, 0.98)
                pgrad.add_color_stop_rgba(1.0, 0x3D / 255.0, 0xDB / 255.0, 0xD9 / 255.0, 0.98)
                cr.set_source(pgrad)
                cr.rectangle(bx, bar_y, w * dwell_ratio, bar_h)
                cr.fill()

            cr.restore()

            # Crisp Oxocarbon diagonal border
            cr.save()
            self._parallelogram_path(cr, bx, top_y, w, slice_h, skew)
            if is_active:
                bgrad = cairo.LinearGradient(bx, top_y, bx + w + skew, bot_y)
                bgrad.add_color_stop_rgba(0.0, 0x78 / 255.0, 0xA9 / 255.0, 0xFF / 255.0, 0.98)
                bgrad.add_color_stop_rgba(1.0, 0x3D / 255.0, 0xDB / 255.0, 0xD9 / 255.0, 0.98)
                cr.set_source(bgrad)
                cr.set_line_width(3.2)
            elif is_hovered:
                cr.set_source_rgba(0xBE / 255.0, 0x95 / 255.0, 0xFF / 255.0, 0.85)
                cr.set_line_width(2.2)
            else:
                cr.set_source_rgba(0x39 / 255.0, 0x39 / 255.0, 0x39 / 255.0, 0.85)
                cr.set_line_width(1.2)
            cr.stroke()
            cr.restore()

    @staticmethod
    def _parallelogram_path(
        cr: cairo.Context,
        bx: float,
        top_y: float,
        w: float,
        h: float,
        skew: float,
    ) -> None:
        cr.new_path()
        cr.move_to(bx + skew, top_y)
        cr.line_to(bx + skew + w, top_y)
        cr.line_to(bx + w, top_y + h)
        cr.line_to(bx, top_y + h)
        cr.close_path()

    @staticmethod
    def _draw_slice_caption(
        cr: cairo.Context,
        slide: Slide,
        x: float,
        baseline_y: float,
        max_w: float,
    ) -> None:
        # Use PangoCairo for full Fontconfig CJK/Japanese/Emoji font fallback & native ellipsis
        dot_r, dot_g, dot_b = SOURCE_COLORS.get(slide.song_source, (0.5, 0.5, 0.5))
        cr.set_source_rgba(dot_r, dot_g, dot_b, 0.98)
        cr.arc(x + 4.5, baseline_y - 5.0, 4.0, 0, math.tau)
        cr.fill()

        # Subtitle row (source badge + song title)
        sub_layout = PangoCairo.create_layout(cr)
        sub_layout.set_font_description(Pango.FontDescription.from_string("Sans 9"))
        sub_layout.set_width(int(max(40.0, max_w - 16.0) * Pango.SCALE))
        sub_layout.set_ellipsize(Pango.EllipsizeMode.END)
        sub_layout.set_text(f"{slide.source_badge}  ·  {slide.display_title}", -1)
        _sub_w, sub_h = sub_layout.get_pixel_size()
        cr.set_source_rgba(0xDD / 255.0, 0xE1 / 255.0, 0xE6 / 255.0, 0.92)
        cr.move_to(x + 14.0, baseline_y - sub_h + 2.0)
        PangoCairo.show_layout(cr, sub_layout)

        # Title row (wallpaper name)
        title_layout = PangoCairo.create_layout(cr)
        title_layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 10.5"))
        title_layout.set_width(int(max(40.0, max_w) * Pango.SCALE))
        title_layout.set_ellipsize(Pango.EllipsizeMode.END)
        title_layout.set_text(slide.display_name, -1)
        _title_w, title_h = title_layout.get_pixel_size()
        cr.set_source_rgba(0xF2 / 255.0, 0xF4 / 255.0, 0xF8 / 255.0, 0.98)
        cr.move_to(x, baseline_y - sub_h - title_h - 1.0)
        PangoCairo.show_layout(cr, title_layout)
