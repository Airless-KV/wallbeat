"""Layer-3 (overlay) Oxocarbon Wallpaper Selector + Song Pairer (Super + Shift + M)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GdkPixbuf, Gio, Gtk, Pango

from wallbeat.models import MediaType, Slide, SongSource
from wallbeat.ui.layer_helper import configure_layer_window, update_layer_monitor


class SelectorWindow(Gtk.ApplicationWindow):
    """Full-screen frosted overlay selector that closes immediately on wallpaper selection."""

    def __init__(
        self,
        app: Gtk.Application,
        *,
        monitor_name: str,
        music_dir: Path,
        on_select_slide: Callable[[str], None],
        on_pair_slide: Callable[[str, SongSource, str, str, str, bool], None],
        on_close: Callable[[], None],
    ) -> None:
        super().__init__(application=app, title="wallbeat-selector")
        self.add_css_class("wallbeat-window")
        self.set_decorated(False)
        self._music_dir = music_dir
        self._on_select_slide = on_select_slide
        self._on_pair_slide = on_pair_slide
        self._on_close = on_close

        self._slides: list[Slide] = []
        self._current_slide_id: str = ""
        self._editing_slide_id: str | None = None

        configure_layer_window(
            self,
            namespace="wallbeat-selector",
            layer="overlay",
            anchors=["top", "bottom", "left", "right"],
            margins={"top": 0, "bottom": 0, "left": 0, "right": 0},
            keyboard_mode="exclusive",
            monitor_name=monitor_name,
            exclusive_zone=-1,
        )

        # Backdrop box (clicking outside the centered card closes selector)
        backdrop = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        backdrop.add_css_class("wb-selector-backdrop")
        backdrop.set_hexpand(True)
        backdrop.set_vexpand(True)
        backdrop.set_halign(Gtk.Align.FILL)
        backdrop.set_valign(Gtk.Align.FILL)

        click_bg = Gtk.GestureClick()
        click_bg.connect("pressed", self._on_backdrop_click)
        backdrop.add_controller(click_bg)

        # Centered Oxocarbon frosted panel
        self._shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._shell.add_css_class("wb-selector-shell")
        self._shell.set_halign(Gtk.Align.CENTER)
        self._shell.set_valign(Gtk.Align.CENTER)
        self._shell.set_size_request(1100, 660)

        # Header row
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lbl_h = Gtk.Label(label="Wallbeat Selector")
        lbl_h.add_css_class("wb-selector-heading")
        lbl_h.set_xalign(0.0)
        self._lbl_sub = Gtk.Label(label="Enter or click to switch wallpaper  •  Esc to close")
        self._lbl_sub.add_css_class("wb-selector-sub")
        self._lbl_sub.set_xalign(0.0)
        title_box.append(lbl_h)
        title_box.append(self._lbl_sub)
        title_box.set_hexpand(True)

        self._search = Gtk.Entry()
        self._search.set_placeholder_text("Search wallpapers or songs...")
        self._search.add_css_class("wb-entry")
        self._search.set_width_chars(28)
        self._search.connect("changed", lambda _e: self._rebuild_grid())

        btn_close = Gtk.Button(label="✕")
        btn_close.add_css_class("wb-btn")
        btn_close.connect("clicked", lambda _b: self._on_close())

        header.append(title_box)
        header.append(self._search)
        header.append(btn_close)

        # Scrollable thumbnail grid
        self._flow = Gtk.FlowBox()
        self._flow.set_valign(Gtk.Align.START)
        self._flow.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._flow.set_max_children_per_line(4)
        self._flow.set_min_children_per_line(3)
        self._flow.set_row_spacing(12)
        self._flow.set_column_spacing(12)
        self._flow.set_homogeneous(True)
        self._flow.set_activate_on_single_click(False)
        self._flow.connect("child-activated", self._on_child_activated)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.set_child(self._flow)

        # Empty-state label
        self._empty_lbl = Gtk.Label(
            label="No wallpapers found.\nDrop images, GIFs, or videos into ~/Pictures/Wallpapers\nand optional local songs into ~/Music/Wallpapers."
        )
        self._empty_lbl.set_justify(Gtk.Justification.CENTER)
        self._empty_lbl.add_css_class("wb-selector-sub")
        self._empty_lbl.set_vexpand(True)
        self._empty_lbl.set_visible(False)

        # Inline Pair Song drawer (hidden unless editing a wallpaper's song)
        self._pair_panel = self._build_pair_panel()
        self._pair_panel.set_visible(False)

        self._shell.append(header)
        self._shell.append(self._empty_lbl)
        self._shell.append(scrolled)
        self._shell.append(self._pair_panel)

        backdrop.append(self._shell)
        self.set_child(backdrop)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

    def _build_pair_panel(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("wb-pair-panel")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._pair_heading = Gtk.Label(label="Pair Song")
        self._pair_heading.add_css_class("wb-card-title")
        self._pair_heading.set_xalign(0.0)
        self._pair_heading.set_hexpand(True)

        self._source_combo = Gtk.DropDown.new_from_strings(
            ["Local File", "YouTube URL", "Spotify URI", "Video Built-in Audio", "No Song"]
        )
        self._source_combo.connect("notify::selected", self._on_source_combo_changed)

        btn_browse = Gtk.Button(label="Browse File…")
        btn_browse.add_css_class("wb-pair-btn")
        btn_browse.connect("clicked", self._on_browse_audio)
        self._btn_browse = btn_browse

        top.append(self._pair_heading)
        top.append(self._source_combo)
        top.append(btn_browse)

        mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._uri_entry = Gtk.Entry()
        self._uri_entry.add_css_class("wb-entry")
        self._uri_entry.set_placeholder_text("File path, YouTube URL, or spotify:track:...")
        self._uri_entry.set_hexpand(True)

        self._title_entry = Gtk.Entry()
        self._title_entry.add_css_class("wb-entry")
        self._title_entry.set_placeholder_text("Optional Title")
        self._title_entry.set_width_chars(18)

        self._artist_entry = Gtk.Entry()
        self._artist_entry.add_css_class("wb-entry")
        self._artist_entry.set_placeholder_text("Optional Artist")
        self._artist_entry.set_width_chars(16)

        mid.append(self._uri_entry)
        mid.append(self._title_entry)
        mid.append(self._artist_entry)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._chk_cache = Gtk.CheckButton(label="Cache YouTube audio locally")
        self._chk_cache.set_hexpand(True)

        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.add_css_class("wb-pair-btn")
        btn_cancel.connect("clicked", lambda _b: self._pair_panel.set_visible(False))

        btn_clear = Gtk.Button(label="Clear Override")
        btn_clear.add_css_class("wb-danger-btn")
        btn_clear.connect("clicked", self._on_clear_pairing)

        btn_save = Gtk.Button(label="Save Pairing")
        btn_save.add_css_class("wb-primary-btn")
        btn_save.connect("clicked", self._on_save_pairing)

        bottom.append(self._chk_cache)
        bottom.append(btn_cancel)
        bottom.append(btn_clear)
        bottom.append(btn_save)

        box.append(top)
        box.append(mid)
        box.append(bottom)
        return box

    def _on_source_combo_changed(self, combo: Gtk.DropDown, _pspec: object) -> None:
        idx = combo.get_selected()
        self._btn_browse.set_visible(idx == 0)
        self._chk_cache.set_visible(idx == 1)
        self._uri_entry.set_sensitive(idx in (0, 1, 2))

    def _on_browse_audio(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose Audio File")
        if self._music_dir.exists():
            dialog.set_initial_folder(Gio.File.new_for_path(str(self._music_dir)))

        def _done(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                f = dlg.open_finish(res)
                if f is not None and f.get_path():
                    self._uri_entry.set_text(f.get_path())
            except Exception:
                pass

        dialog.open(self, None, _done)

    def _open_pair_editor(self, slide: Slide) -> None:
        self._editing_slide_id = slide.id
        self._pair_heading.set_text(f"Pair Song  →  {slide.display_name}")

        src_to_idx = {
            SongSource.LOCAL: 0,
            SongSource.YOUTUBE: 1,
            SongSource.SPOTIFY: 2,
            SongSource.VIDEO_AUDIO: 3,
            SongSource.NONE: 0,
        }
        self._source_combo.set_selected(src_to_idx.get(slide.song_source, 0))
        self._uri_entry.set_text(slide.song_uri)
        self._title_entry.set_text(slide.title)
        self._artist_entry.set_text(slide.artist)
        self._chk_cache.set_active(slide.cache_audio)
        self._on_source_combo_changed(self._source_combo, None)
        self._pair_panel.set_visible(True)
        self._uri_entry.grab_focus()

    def _on_save_pairing(self, _btn: Gtk.Button) -> None:
        if not self._editing_slide_id:
            return
        idx_to_src = {
            0: SongSource.LOCAL,
            1: SongSource.YOUTUBE,
            2: SongSource.SPOTIFY,
            3: SongSource.VIDEO_AUDIO,
            4: SongSource.NONE,
        }
        src = idx_to_src.get(self._source_combo.get_selected(), SongSource.NONE)
        uri = self._uri_entry.get_text().strip()
        if src == SongSource.LOCAL and uri:
            uri = str(Path(uri).expanduser())
        if src == SongSource.NONE:
            uri = ""
        self._on_pair_slide(
            self._editing_slide_id,
            src,
            uri,
            self._title_entry.get_text().strip(),
            self._artist_entry.get_text().strip(),
            self._chk_cache.get_active(),
        )
        self._pair_panel.set_visible(False)

    def _on_clear_pairing(self, _btn: Gtk.Button) -> None:
        if not self._editing_slide_id:
            return
        self._on_pair_slide(self._editing_slide_id, SongSource.NONE, "", "", "", False)
        self._pair_panel.set_visible(False)

    def _on_backdrop_click(self, _gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        alloc = self._shell.get_allocation()
        in_x = alloc.x <= x <= alloc.x + alloc.width
        in_y = alloc.y <= y <= alloc.y + alloc.height
        if not (in_x and in_y):
            self._on_close()

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            if self._pair_panel.get_visible():
                self._pair_panel.set_visible(False)
            else:
                self._on_close()
            return True
        if keyval == Gdk.KEY_slash and not self._search.has_focus() and not self._pair_panel.get_visible():
            self._search.grab_focus()
            return True
        return False

    def _on_child_activated(self, _flow: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        slide_id = getattr(child, "_wallbeat_slide_id", "")
        if slide_id:
            self._on_select_slide(slide_id)

    def set_slides(self, slides: list[Slide], current_slide_id: str) -> None:
        self._slides = list(slides)
        self._current_slide_id = current_slide_id
        paired = sum(1 for s in self._slides if s.has_song)
        self._lbl_sub.set_text(
            f"{len(self._slides)} wallpapers ({paired} with songs)  •  Click or Enter to apply  •  Esc to close"
        )
        self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        while True:
            child = self._flow.get_first_child()
            if child is None:
                break
            self._flow.remove(child)

        query = self._search.get_text().strip().lower()
        filtered = [
            s
            for s in self._slides
            if not query
            or query in s.display_name.lower()
            or query in s.display_title.lower()
            or query in s.display_artist.lower()
            or query in s.source_badge.lower()
        ]

        self._empty_lbl.set_visible(len(filtered) == 0)

        selected_child: Gtk.FlowBoxChild | None = None
        for slide in filtered:
            card_child = self._make_card(slide)
            self._flow.append(card_child)
            if slide.id == self._current_slide_id:
                selected_child = card_child

        if selected_child is not None:
            self._flow.select_child(selected_child)

    def _make_card(self, slide: Slide) -> Gtk.FlowBoxChild:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("wb-card")
        if slide.id == self._current_slide_id:
            box.add_css_class("wb-card-current")

        # Clickable image button (single click selects & closes immediately!)
        thumb_btn = Gtk.Button()
        thumb_btn.set_has_frame(False)
        thumb_btn.connect("clicked", lambda _b, sid=slide.id: self._on_select_slide(sid))

        overlay = Gtk.Overlay()
        pic = Gtk.Picture()
        pic.set_size_request(232, 130)
        pic.set_content_fit(Gtk.ContentFit.COVER)
        pic.set_can_shrink(True)

        img = slide.thumbnail_path or slide.poster_path or (
            slide.wallpaper_path if slide.media_type == MediaType.IMAGE else None
        )
        if img and img.exists():
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(img), 240, 135, False)
                pic.set_pixbuf(pb)
            except Exception:
                pass
        overlay.set_child(pic)

        if slide.media_type in (MediaType.GIF, MediaType.VIDEO):
            m_badge = Gtk.Label(label=slide.media_type.value.upper())
            m_badge.add_css_class("wb-badge")
            m_badge.add_css_class("wb-badge-video_audio")
            m_badge.set_halign(Gtk.Align.START)
            m_badge.set_valign(Gtk.Align.START)
            m_badge.set_margin_top(6)
            m_badge.set_margin_start(6)
            overlay.add_overlay(m_badge)

        thumb_btn.set_child(overlay)

        lbl_wp = Gtk.Label(label=slide.display_name)
        lbl_wp.add_css_class("wb-card-title")
        lbl_wp.set_xalign(0.0)
        lbl_wp.set_ellipsize(Pango.EllipsizeMode.END)
        lbl_wp.set_max_width_chars(24)

        song_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        badge = Gtk.Label(label=slide.source_badge)
        badge.add_css_class("wb-badge")
        badge.add_css_class(f"wb-badge-{slide.song_source.value}")

        lbl_song = Gtk.Label(label=slide.display_title)
        lbl_song.add_css_class("wb-card-song")
        lbl_song.set_xalign(0.0)
        lbl_song.set_hexpand(True)
        lbl_song.set_ellipsize(Pango.EllipsizeMode.END)
        lbl_song.set_max_width_chars(16)

        btn_pair = Gtk.Button(label="Pair")
        btn_pair.add_css_class("wb-pair-btn")
        btn_pair.set_tooltip_text("Pair or edit song for this wallpaper")
        btn_pair.connect("clicked", lambda _b, s=slide: self._open_pair_editor(s))

        song_row.append(badge)
        song_row.append(lbl_song)
        song_row.append(btn_pair)

        box.append(thumb_btn)
        box.append(lbl_wp)
        box.append(song_row)

        child = Gtk.FlowBoxChild()
        child.set_child(box)
        child._wallbeat_slide_id = slide.id  # type: ignore[attr-defined]
        return child

    def reset_for_show(self) -> None:
        self._pair_panel.set_visible(False)
        self._search.set_text("")
        self._rebuild_grid()

    def set_monitor(self, monitor_name: str) -> None:
        update_layer_monitor(self, monitor_name)
