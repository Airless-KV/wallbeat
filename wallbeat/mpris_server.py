"""Native MPRIS2 D-Bus service (org.mpris.MediaPlayer2.wallbeat) via Gio.DBus.

Keeps Noctalia's top-bar media widget and XF86AudioPlay/Next/Prev hardware keys
perfectly in sync with Wallbeat's wallpaper carousel & pause timers.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gi.repository import Gio, GLib

from wallbeat.models import PlaybackState

if TYPE_CHECKING:
    from wallbeat.controller import WallbeatController

log = logging.getLogger(__name__)

MPRIS_BUS_NAME = "org.mpris.MediaPlayer2.wallbeat"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"

MPRIS_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek">
      <arg direction="in" name="Offset" type="x"/>
    </method>
    <method name="SetPosition">
      <arg direction="in" name="TrackId" type="o"/>
      <arg direction="in" name="Position" type="x"/>
    </method>
    <signal name="Seeked">
      <arg name="Position" type="x"/>
    </signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""


class MprisServer:
    """Publishes Wallbeat state over MPRIS2 on the session bus."""

    def __init__(self, controller: WallbeatController) -> None:
        self._controller = controller
        self._conn: Gio.DBusConnection | None = None
        self._owner_id: int = 0
        self._reg_ids: list[int] = []
        self._node_info = Gio.DBusNodeInfo.new_for_xml(MPRIS_XML)

    def start(self) -> None:
        try:
            self._owner_id = Gio.bus_own_name(
                Gio.BusType.SESSION,
                MPRIS_BUS_NAME,
                Gio.BusNameOwnerFlags.REPLACE,
                self._on_bus_acquired,
                None,
                None,
            )
        except Exception as exc:
            log.warning("Failed to own MPRIS D-Bus name: %s", exc)

    def _on_bus_acquired(self, conn: Gio.DBusConnection, _name: str) -> None:
        self._conn = conn
        for iface in self._node_info.interfaces:
            reg_id = conn.register_object(
                MPRIS_OBJECT_PATH,
                iface,
                self._on_method_call,
                self._on_get_property,
                self._on_set_property,
            )
            self._reg_ids.append(reg_id)

    def _playback_status(self) -> str:
        st = self._controller.state
        if st == PlaybackState.PLAYING:
            return "Playing"
        if st == PlaybackState.PAUSED:
            return "Paused"
        return "Stopped"

    def _metadata_dict(self) -> dict[str, GLib.Variant]:
        cur = self._controller.current_slide
        if cur is None or self._controller.state == PlaybackState.IDLE:
            return {}
        track_idx = self._controller.current_index
        meta: dict[str, GLib.Variant] = {
            "mpris:trackid": GLib.Variant("o", f"/org/wallbeat/track/{track_idx}"),
            "xesam:title": GLib.Variant("s", cur.display_title),
            "xesam:artist": GLib.Variant("as", [cur.display_artist]),
        }
        dur_us = int(max(0.0, self._controller.duration) * 1_000_000)
        if dur_us > 0:
            meta["mpris:length"] = GLib.Variant("x", dur_us)
        art: Path | None = cur.thumbnail_path or cur.poster_path or cur.wallpaper_path
        if art and art.exists():
            meta["mpris:artUrl"] = GLib.Variant("s", art.as_uri())
        return meta

    def _on_method_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        iface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        ctrl = self._controller
        if iface == "org.mpris.MediaPlayer2":
            if method == "Raise":
                ctrl.on_super_m()
        elif iface == "org.mpris.MediaPlayer2.Player":
            if method == "PlayPause":
                ctrl.toggle_play_pause()
            elif method == "Play":
                ctrl.resume()
            elif method == "Pause":
                ctrl.pause()
            elif method == "Stop":
                ctrl.hard_stop(hide_hud=True)
            elif method == "Next":
                ctrl.media_skip(+1)
            elif method == "Previous":
                ctrl.media_skip(-1)
            elif method == "Seek":
                offset_us = params.unpack()[0]
                ctrl.seek_relative(offset_us / 1_000_000.0)
            elif method == "SetPosition":
                _track_id, pos_us = params.unpack()
                ctrl.seek(pos_us / 1_000_000.0)
        invocation.return_value(None)

    def _on_get_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        iface: str,
        prop: str,
    ) -> GLib.Variant | None:
        ctrl = self._controller
        if iface == "org.mpris.MediaPlayer2":
            props: dict[str, GLib.Variant] = {
                "CanQuit": GLib.Variant("b", False),
                "CanRaise": GLib.Variant("b", True),
                "HasTrackList": GLib.Variant("b", False),
                "Identity": GLib.Variant("s", "Wallbeat"),
                "DesktopEntry": GLib.Variant("s", "wallbeat"),
                "SupportedUriSchemes": GLib.Variant("as", ["file", "http", "https"]),
                "SupportedMimeTypes": GLib.Variant("as", ["audio/mpeg", "audio/flac", "audio/ogg"]),
            }
            return props.get(prop)

        if iface == "org.mpris.MediaPlayer2.Player":
            has_slides = len(ctrl.slides) > 0
            pprops: dict[str, GLib.Variant] = {
                "PlaybackStatus": GLib.Variant("s", self._playback_status()),
                "LoopStatus": GLib.Variant("s", "Track" if ctrl.config.loop else "None"),
                "Rate": GLib.Variant("d", 1.0),
                "Shuffle": GLib.Variant("b", ctrl.config.shuffle),
                "Metadata": GLib.Variant("a{sv}", self._metadata_dict()),
                "Volume": GLib.Variant("d", ctrl.config.volume / 100.0),
                "Position": GLib.Variant("x", int(max(0.0, ctrl.position) * 1_000_000)),
                "MinimumRate": GLib.Variant("d", 1.0),
                "MaximumRate": GLib.Variant("d", 1.0),
                "CanGoNext": GLib.Variant("b", has_slides),
                "CanGoPrevious": GLib.Variant("b", has_slides),
                "CanPlay": GLib.Variant("b", has_slides),
                "CanPause": GLib.Variant("b", True),
                "CanSeek": GLib.Variant("b", True),
                "CanControl": GLib.Variant("b", True),
            }
            return pprops.get(prop)
        return None

    def _on_set_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        iface: str,
        prop: str,
        value: GLib.Variant,
    ) -> bool:
        if iface != "org.mpris.MediaPlayer2.Player":
            return False
        ctrl = self._controller
        val: Any = value.unpack()
        if prop == "Volume":
            ctrl.set_volume(int(round(float(val) * 100)))
            return True
        if prop == "Shuffle":
            if bool(val) != ctrl.config.shuffle:
                ctrl.toggle_shuffle()
            return True
        if prop == "LoopStatus":
            want_loop = str(val) != "None"
            if want_loop != ctrl.config.loop:
                ctrl.toggle_loop()
            return True
        return False

    def emit_properties_changed(self) -> None:
        if self._conn is None:
            return
        changed = {
            "PlaybackStatus": GLib.Variant("s", self._playback_status()),
            "LoopStatus": GLib.Variant("s", "Track" if self._controller.config.loop else "None"),
            "Shuffle": GLib.Variant("b", self._controller.config.shuffle),
            "Volume": GLib.Variant("d", self._controller.config.volume / 100.0),
            "Metadata": GLib.Variant("a{sv}", self._metadata_dict()),
        }
        try:
            self._conn.emit_signal(
                None,
                MPRIS_OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", ("org.mpris.MediaPlayer2.Player", changed, [])),
            )
        except Exception as exc:
            log.debug("MPRIS PropertiesChanged failed: %s", exc)

    def emit_seeked(self, position_sec: float) -> None:
        if self._conn is None:
            return
        try:
            self._conn.emit_signal(
                None,
                MPRIS_OBJECT_PATH,
                "org.mpris.MediaPlayer2.Player",
                "Seeked",
                GLib.Variant("(x)", (int(max(0.0, position_sec) * 1_000_000),)),
            )
        except Exception:
            pass

    def shutdown(self) -> None:
        if self._conn is not None:
            for reg_id in self._reg_ids:
                try:
                    self._conn.unregister_object(reg_id)
                except Exception:
                    pass
            self._reg_ids.clear()
        if self._owner_id:
            try:
                Gio.bus_unown_name(self._owner_id)
            except Exception:
                pass
            self._owner_id = 0
