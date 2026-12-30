"""Subtle Oxocarbon Layer-3 toast pill for status notices ('No song paired', 'Stream unavailable')."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from wallbeat.ui.layer_helper import configure_layer_window, update_layer_monitor


class ToastWindow(Gtk.ApplicationWindow):
    """Auto-dismissing overlay pill below the Noctalia top bar."""

    def __init__(self, app: Gtk.Application, *, monitor_name: str) -> None:
        super().__init__(application=app, title="wallbeat-toast")
        self.add_css_class("wallbeat-window")
        self.set_decorated(False)
        self.set_resizable(False)
        self._hide_source_id: int = 0

        configure_layer_window(
            self,
            namespace="wallbeat-toast",
            layer="overlay",
            anchors=["top"],
            margins={"top": 52},
            keyboard_mode="none",
            monitor_name=monitor_name,
            exclusive_zone=0,
        )

        gutter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        gutter.add_css_class("wb-toast-gutter")
        self._label = Gtk.Label(label="")
        self._label.add_css_class("wb-toast-pill")
        gutter.append(self._label)
        self.set_child(gutter)

    def show_message(self, message: str, duration_ms: int = 2400) -> None:
        if self._hide_source_id:
            GLib.source_remove(self._hide_source_id)
            self._hide_source_id = 0

        self._label.set_text(message)
        self.set_visible(True)
        self.present()
        self._hide_source_id = GLib.timeout_add(duration_ms, self._on_hide_timeout)

    def _on_hide_timeout(self) -> bool:
        self._hide_source_id = 0
        self.set_visible(False)
        return False

    def set_monitor(self, monitor_name: str) -> None:
        update_layer_monitor(self, monitor_name)
