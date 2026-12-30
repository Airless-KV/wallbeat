"""Bundled Lucide-style monochrome SVG icons matching Noctalia's Media panel."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from wallbeat.config import CACHE_DIR

ICON_CACHE_DIR = CACHE_DIR / "icons"

# Clean Lucide-style vector definitions on a 24x24 viewBox
_SVG_TEMPLATES: dict[str, str] = {
    "play": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        '<path fill="{color}" d="M7 4.8v14.4c0 .8.9 1.3 1.6.9l11.2-7.2c.6-.4.6-1.4 0-1.8L8.6 3.9C7.9 3.5 7 4 7 4.8z"/>'
        "</svg>"
    ),
    "pause": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        '<rect x="6" y="4" width="4.2" height="16" rx="1.3" fill="{color}"/>'
        '<rect x="13.8" y="4" width="4.2" height="16" rx="1.3" fill="{color}"/>'
        "</svg>"
    ),
    "skip-back": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        '<path fill="{color}" d="M5.5 5.5h2.2v13H5.5zm3.8 6.5 9.2 6.5v-13z"/>'
        "</svg>"
    ),
    "skip-forward": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        '<path fill="{color}" d="M16.3 5.5h2.2v13h-2.2zM5.5 18.5 14.7 12 5.5 5.5z"/>'
        "</svg>"
    ),
    "shuffle": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m18 14 4 4-4 4"/><path d="m18 2 4 4-4 4"/>'
        '<path d="M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22"/>'
        '<path d="M2 6h1.972a4 4 0 0 1 3.6 2.2"/>'
        '<path d="M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45"/>'
        "</svg>"
    ),
    "repeat": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/>'
        '<path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>'
        "</svg>"
    ),
    "volume-high": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>'
        '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>'
        '<path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>'
        "</svg>"
    ),
    "volume-low": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>'
        '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>'
        "</svg>"
    ),
    "volume-mute": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>'
        '<line x1="22" y1="9" x2="16" y2="15"/><line x1="16" y1="9" x2="22" y2="15"/>'
        "</svg>"
    ),
    "grid": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>'
        "</svg>"
    ),
}

_PATH_CACHE: dict[tuple[str, str], Path] = {}


def get_svg_path(name: str, color: str = "#dde1e6") -> Path:
    key = (name, color)
    cached = _PATH_CACHE.get(key)
    if cached is not None and cached.exists():
        return cached

    ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_color = color.lstrip("#").lower()
    out = ICON_CACHE_DIR / f"{name}-{safe_color}.svg"
    tmpl = _SVG_TEMPLATES[name]
    svg_text = tmpl.format(color=color)
    if not out.exists() or out.read_text(encoding="utf-8") != svg_text:
        out.write_text(svg_text, encoding="utf-8")
    _PATH_CACHE[key] = out
    return out


def make_icon(name: str, *, color: str = "#dde1e6", size: int = 16) -> Gtk.Image:
    """Create a pixel-centered Gtk.Image backed by a crisp cached SVG."""
    img = Gtk.Image.new_from_file(str(get_svg_path(name, color)))
    img.set_pixel_size(size)
    img.set_halign(Gtk.Align.CENTER)
    img.set_valign(Gtk.Align.CENTER)
    return img


def set_icon(img: Gtk.Image, name: str, *, color: str = "#dde1e6", size: int = 16) -> None:
    """Swap an existing Gtk.Image to another cached SVG icon/color."""
    img.set_from_file(str(get_svg_path(name, color)))
    img.set_pixel_size(size)
