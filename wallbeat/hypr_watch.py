"""Hyprland visibility watcher (pauses mpvpaper when covered) & login1 lock/suspend watcher."""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)


def is_desktop_covered() -> bool:
    """Return True if any mapped window exists on the active workspace of every monitor."""
    try:
        proc_mon = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        proc_cli = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc_mon.returncode != 0 or proc_cli.returncode != 0:
            return False
        monitors = json.loads(proc_mon.stdout)
        clients = json.loads(proc_cli.stdout)
        active_ws_ids = {
            m.get("activeWorkspace", {}).get("id")
            for m in monitors
            if m.get("activeWorkspace", {}).get("id") is not None
        }
        if not active_ws_ids:
            return False

        # Desktop is covered when EVERY active monitor workspace has at least one visible window
        covered_ws: set[int] = set()
        for c in clients:
            if not c.get("mapped", False) or c.get("hidden", False):
                continue
            ws_id = c.get("workspace", {}).get("id")
            if ws_id in active_ws_ids:
                covered_ws.add(ws_id)
        return active_ws_ids.issubset(covered_ws)
    except Exception:
        return False


class SystemWatchers:
    """Watches Hyprland IPC events and systemd-logind lock/suspend signals."""

    def __init__(
        self,
        *,
        on_desktop_covered_changed: Callable[[bool], None],
        on_lock_or_suspend: Callable[[], None],
        on_monitors_changed: Callable[[], None],
    ) -> None:
        self._on_covered = on_desktop_covered_changed
        self._on_lock = on_lock_or_suspend
        self._on_monitors = on_monitors_changed
        self._stop_evt = threading.Event()
        self._hypr_thread: threading.Thread | None = None
        self._last_covered: bool | None = None
        self._sys_bus: Gio.DBusConnection | None = None
        self._sub_ids: list[int] = []

    def start(self) -> None:
        self._start_hypr_ipc()
        self._start_login1_dbus()

    def _start_hypr_ipc(self) -> None:
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        runtime = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
        if not sig:
            return
        sock_path = Path(runtime) / "hypr" / sig / ".socket2.sock"
        if not sock_path.exists():
            return

        self._hypr_thread = threading.Thread(
            target=self._hypr_loop,
            args=(sock_path,),
            daemon=True,
            name="wallbeat-hypr-ipc",
        )
        self._hypr_thread.start()

    def _hypr_loop(self, sock_path: Path) -> None:
        relevant = {
            "workspace",
            "workspacev2",
            "focusedmon",
            "focusedmonv2",
            "openwindow",
            "closewindow",
            "movewindow",
            "movewindowv2",
            "fullscreen",
            "changefloatingmode",
            "openlayer",
            "closelayer",
            "monitoradded",
            "monitorremoved",
        }
        while not self._stop_evt.is_set():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(2.0)
                    s.connect(str(sock_path))
                    self._check_and_emit_covered()
                    buf = b""
                    while not self._stop_evt.is_set():
                        try:
                            chunk = s.recv(4096)
                            if not chunk:
                                break
                            buf += chunk
                            while b"\n" in buf:
                                raw, buf = buf.split(b"\n", 1)
                                line = raw.decode("utf-8", errors="ignore")
                                ev, _, payload = line.partition(">>")
                                if ev in ("openlayer",) and "lock" in payload.lower():
                                    GLib.idle_add(self._on_lock)
                                if ev in ("monitoradded", "monitorremoved"):
                                    GLib.idle_add(self._on_monitors)
                                if ev in relevant:
                                    self._check_and_emit_covered()
                        except socket.timeout:
                            continue
            except OSError:
                time.sleep(2.0)

    def _check_and_emit_covered(self) -> None:
        covered = is_desktop_covered()
        if covered != self._last_covered:
            self._last_covered = covered
            GLib.idle_add(self._on_covered, covered)

    def _start_login1_dbus(self) -> None:
        """Subscribe to PrepareForSleep and Session Lock signals on the system bus."""
        try:
            self._sys_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except Exception as exc:
            log.debug("Could not connect to system D-Bus for lock/suspend: %s", exc)
            return

        # PrepareForSleep(bool active)
        sub1 = self._sys_bus.signal_subscribe(
            "org.freedesktop.login1",
            "org.freedesktop.login1.Manager",
            "PrepareForSleep",
            "/org/freedesktop/login1",
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_prepare_for_sleep,
        )
        self._sub_ids.append(sub1)

        # Any Session Lock signal for this user's session
        sub2 = self._sys_bus.signal_subscribe(
            "org.freedesktop.login1",
            "org.freedesktop.login1.Session",
            "Lock",
            None,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_session_lock,
        )
        self._sub_ids.append(sub2)

    def _on_prepare_for_sleep(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        params: GLib.Variant,
    ) -> None:
        going_to_sleep = bool(params.unpack()[0])
        if going_to_sleep:
            GLib.idle_add(self._on_lock)

    def _on_session_lock(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        _params: GLib.Variant,
    ) -> None:
        GLib.idle_add(self._on_lock)

    def shutdown(self) -> None:
        self._stop_evt.set()
        if self._sys_bus is not None:
            for sid in self._sub_ids:
                try:
                    self._sys_bus.signal_unsubscribe(sid)
                except Exception:
                    pass
            self._sub_ids.clear()
