"""Layer-1 (bottom) desktop controls window — always stays behind opened apps."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from wallbeat.ui.controls import ControlsWidget
from wallbeat.ui.layer_helper import configure_layer_window, update_layer_monitor


class DockWindow(Gtk.ApplicationWindow):
    """Desktop-layer Oxocarbon control dock pinned on the primary monitor."""

    def __init__(
        self,
        app: Gtk.Application,
        *,
        monitor_name: str,
        on_hover_changed: Callable[[bool], None],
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
        super().__init__(application=app, title="wallbeat-dock")
        self.add_css_class("wallbeat-window")
        self.set_decorated(False)
        self.set_resizable(False)

        configure_layer_window(
            self,
            namespace="wallbeat-dock",
            layer="bottom",
            anchors=["bottom"],
            # Inner shadow gutter adds 16px bottom padding -> clean 28px clearance above dock trigger
            margins={"bottom": 12},
            keyboard_mode="none",
            monitor_name=monitor_name,
            exclusive_zone=0,
        )

        # Transparent outer gutter prevents GTK4 from clipping drop shadows at square window corners
        gutter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        gutter.add_css_class("wb-shadow-gutter")

        self.controls = ControlsWidget(
            hud_mode=False,
            on_play_pause=on_play_pause,
            on_prev=on_prev,
            on_next=on_next,
            on_shuffle=on_shuffle,
            on_loop=on_loop,
            on_seek=on_seek,
            on_seek_relative=on_seek_relative,
            on_volume=on_volume,
            on_open_selector=on_open_selector,
        )
        gutter.append(self.controls)
        self.set_child(gutter)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_a: on_hover_changed(True))
        motion.connect("leave", lambda *_a: on_hover_changed(False))
        self.controls.add_controller(motion)

    def set_monitor(self, monitor_name: str) -> None:
        update_layer_monitor(self, monitor_name)
