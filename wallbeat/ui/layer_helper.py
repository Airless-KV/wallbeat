"""Helpers for gtk4-layer-shell initialization and single-monitor targeting."""

from __future__ import annotations

import logging
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

log = logging.getLogger(__name__)

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LayerShell  # type: ignore[attr-defined]

    HAS_LAYER_SHELL = True
except (ValueError, ImportError) as exc:
    LayerShell = None  # type: ignore[assignment]
    HAS_LAYER_SHELL = False
    log.warning("Gtk4LayerShell typelib unavailable: %s", exc)


def load_oxocarbon_css() -> None:
    """Install Wallbeat's Oxocarbon Soft Frosted Glass stylesheet on the default display."""
    css_path = Path(__file__).with_name("style.css")
    if not css_path.exists():
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(css_path))
    Gtk.StyleContext.add_provider_for_display(
        display,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )


def find_gdk_monitor(connector_name: str | None) -> Gdk.Monitor | None:
    """Match a Hyprland monitor connector name (e.g. 'eDP-1') to a Gdk.Monitor."""
    display = Gdk.Display.get_default()
    if display is None:
        return None
    monitors = display.get_monitors()
    n = monitors.get_n_items()
    if n == 0:
        return None
    if connector_name:
        for i in range(n):
            mon = monitors.get_item(i)
            if isinstance(mon, Gdk.Monitor) and mon.get_connector() == connector_name:
                return mon
    first = monitors.get_item(0)
    return first if isinstance(first, Gdk.Monitor) else None


def configure_layer_window(
    window: Gtk.Window,
    *,
    namespace: str,
    layer: str,
    anchors: list[str] | None = None,
    margins: dict[str, int] | None = None,
    keyboard_mode: str = "none",
    monitor_name: str | None = None,
    exclusive_zone: int = 0,
) -> bool:
    """Attach a Gtk.Window to Wayland wlr-layer-shell if available."""
    if not HAS_LAYER_SHELL or LayerShell is None:
        return False
    if not LayerShell.is_supported():
        log.warning("wlr-layer-shell protocol not supported by this compositor")
        return False

    LayerShell.init_for_window(window)
    LayerShell.set_namespace(window, namespace)

    layer_map = {
        "background": LayerShell.Layer.BACKGROUND,
        "bottom": LayerShell.Layer.BOTTOM,
        "top": LayerShell.Layer.TOP,
        "overlay": LayerShell.Layer.OVERLAY,
    }
    LayerShell.set_layer(window, layer_map.get(layer, LayerShell.Layer.BOTTOM))
    LayerShell.set_exclusive_zone(window, exclusive_zone)

    kb_map = {
        "none": LayerShell.KeyboardMode.NONE,
        "on_demand": LayerShell.KeyboardMode.ON_DEMAND,
        "exclusive": LayerShell.KeyboardMode.EXCLUSIVE,
    }
    LayerShell.set_keyboard_mode(window, kb_map.get(keyboard_mode, LayerShell.KeyboardMode.NONE))

    edge_map = {
        "top": LayerShell.Edge.TOP,
        "bottom": LayerShell.Edge.BOTTOM,
        "left": LayerShell.Edge.LEFT,
        "right": LayerShell.Edge.RIGHT,
    }
    for edge_name in anchors or []:
        edge = edge_map.get(edge_name)
        if edge is not None:
            LayerShell.set_anchor(window, edge, True)
    for edge_name, px in (margins or {}).items():
        edge = edge_map.get(edge_name)
        if edge is not None:
            LayerShell.set_margin(window, edge, px)

    mon = find_gdk_monitor(monitor_name)
    if mon is not None:
        LayerShell.set_monitor(window, mon)
    return True


def update_layer_monitor(window: Gtk.Window, monitor_name: str | None) -> None:
    if not HAS_LAYER_SHELL or LayerShell is None or not LayerShell.is_supported():
        return
    mon = find_gdk_monitor(monitor_name)
    if mon is not None:
        LayerShell.set_monitor(window, mon)
