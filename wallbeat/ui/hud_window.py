"""Layer-3 (overlay) pull-up Controls HUD summoned by Super + M."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

from wallbeat.ui.controls import ControlsWidget
from wallbeat.ui.layer_helper import configure_layer_window, update_layer_monitor


class HudWindow(Gtk.ApplicationWindow):
    """Foreground Oxocarbon HUD pulled over open windows on Super + M (drops to bottom after 4s)."""

    def __init__(
        self,
        app: Gtk.Application,
        *,
        monitor_name: str,
        on_hover_changed: Callable[[bool], None],
        on_dismiss: Callable[[], None],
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
        super().__init__(application=app, title="wallbeat-hud")
        self.add_css_class("wallbeat-window")
        self.set_decorated(False)
        self.set_resizable(False)
        self._on_dismiss = on_dismiss
        self._on_play_pause = on_play_pause
        self._on_seek_relative = on_seek_relative

        configure_layer_window(
            self,
            namespace="wallbeat-hud",
            layer="overlay",
            anchors=["bottom"],
            # Identical alignment to DockWindow so dropping Layer 3 -> Layer 1 stays locked in place
            margins={"bottom": 12},
            keyboard_mode="on_demand",
            monitor_name=monitor_name,
            exclusive_zone=0,
        )

        # Transparent outer gutter prevents square corner clipping of rounded border & drop shadow
        gutter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        gutter.add_css_class("wb-shadow-gutter")

        self.controls = ControlsWidget(
            hud_mode=True,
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

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self._on_dismiss()
            return True
        if keyval == Gdk.KEY_space:
            self._on_play_pause()
            return True
        if keyval == Gdk.KEY_Left:
            self._on_seek_relative(-5.0)
            return True
        if keyval == Gdk.KEY_Right:
            self._on_seek_relative(5.0)
            return True
        return False

    def set_monitor(self, monitor_name: str) -> None:
        update_layer_monitor(self, monitor_name)
