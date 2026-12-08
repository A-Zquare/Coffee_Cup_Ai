"""Compact Cairo-animated Coffee pet widget for the popup header."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402


class CoffeePetWidget(Gtk.DrawingArea):
    """Lightweight animated Coffee cup companion (0% CPU when hidden)."""

    def __init__(self, on_pet: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.set_content_width(44)
        self.set_content_height(44)
        self.set_tooltip_text("Coffee — Click to say hi!")
        self._state = "idle"
        self._phase = 0.0
        self._happy_ticks = 0
        self._timer_id = 0
        self._on_pet = on_pet

        self.set_draw_func(self._on_draw)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_clicked)
        self.add_controller(click)

    @property
    def state(self) -> str:
        """Current animation mood ('idle', 'thinking', 'happy', 'sleepy', 'error')."""
        return self._state

    def set_state(self, state: str) -> None:
        """Update Coffee's animation mood."""
        if state not in ("idle", "thinking", "happy", "sleepy", "error"):
            state = "idle"
        self._state = state
        if state == "happy":
            self._happy_ticks = 20  # ~1.7s at 12fps
        if state in ("thinking", "happy") and self.get_mapped():
            self._ensure_timer()
        elif state not in ("thinking", "happy"):
            self._stop_timer()
        self.queue_draw()

    def _on_clicked(self, _gesture: Gtk.GestureClick, _n: int, _x: float, _y: float) -> None:
        self.set_state("happy")
        if self._on_pet is not None:
            self._on_pet()

    def _ensure_timer(self) -> None:
        if self._timer_id == 0:
            self._timer_id = GLib.timeout_add(85, self._on_tick)

    def _stop_timer(self) -> None:
        if self._timer_id != 0:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    def _on_map(self, _widget: Gtk.Widget) -> None:
        if self._state in ("thinking", "happy"):
            self._ensure_timer()

    def _on_unmap(self, _widget: Gtk.Widget) -> None:
        self._stop_timer()

    def _on_tick(self) -> bool:
        step = 0.28 if self._state == "thinking" else 0.14
        self._phase = (self._phase + step) % (math.tau * 100.0)
        if self._happy_ticks > 0:
            self._happy_ticks -= 1
            if self._happy_ticks == 0 and self._state == "happy":
                self._state = "idle"
                self._timer_id = 0
                self.queue_draw()
                return False
        self.queue_draw()
        return True

    def _on_draw(self, _area: Gtk.DrawingArea, cr: Any, width: int, height: int) -> None:
        cx = width * 0.48
        bob_amp = 2.0 if self._state in ("thinking", "happy") else 1.0
        bob_speed = 2.5 if self._state in ("thinking", "happy") else 1.0
        bob = math.sin(self._phase * bob_speed) * bob_amp
        cy = height * 0.58 + bob

        # Soft saucer shadow
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.25)
        self._ellipse(cr, cx, height * 0.86, 13.0, 3.0)
        cr.fill()

        # Cup handle (right side)
        cr.set_line_width(2.4)
        cr.set_source_rgba(0.92, 0.84, 0.75, 0.95)
        cr.arc(cx + 10.5, cy + 1.0, 4.6, -math.pi * 0.48, math.pi * 0.48)
        cr.stroke()

        # Cup body (rounded mug)
        cup_w, cup_h = 21.0, 16.5
        left = cx - cup_w / 2.0
        top = cy - cup_h / 2.0
        self._rounded_cup(cr, left, top, cup_w, cup_h, 5.5)
        cr.set_source_rgb(0.94, 0.87, 0.78)
        cr.fill_preserve()
        cr.set_line_width(1.2)
        cr.set_source_rgba(0.45, 0.30, 0.20, 0.7)
        cr.stroke()

        # Coffee crema rim
        cr.set_source_rgb(0.36, 0.20, 0.11)
        self._ellipse(cr, cx, top + 1.5, cup_w * 0.44, 2.6)
        cr.fill()

        # Expressive eyes
        self._draw_eyes(cr, cx, cy + 1.5)

        # Cheek blush when happy or thinking
        if self._state in ("happy", "thinking"):
            cr.set_source_rgba(0.95, 0.50, 0.48, 0.55)
            self._ellipse(cr, cx - 6.2, cy + 4.2, 2.0, 1.1)
            cr.fill()
            self._ellipse(cr, cx + 6.2, cy + 4.2, 2.0, 1.1)
            cr.fill()

        # Animated steam wisps
        self._draw_steam(cr, cx, top - 2.0)

    def _draw_eyes(self, cr: Any, cx: float, ey: float) -> None:
        cr.set_source_rgb(0.20, 0.12, 0.08)
        cr.set_line_width(1.6)
        blink = (int(self._phase * 6) % 45) == 0

        if self._state == "happy":
            for dx in (-4.0, 4.0):
                cr.arc(cx + dx, ey + 0.8, 2.1, math.pi * 1.1, math.pi * 1.9)
                cr.stroke()
            return

        if self._state == "sleepy" or blink:
            for dx in (-4.0, 4.0):
                cr.move_to(cx + dx - 2.0, ey)
                cr.line_to(cx + dx + 2.0, ey)
                cr.stroke()
            if self._state == "sleepy":
                z_y = ey - 12.0 - (self._phase * 2.0 % 6.0)
                cr.set_source_rgba(0.85, 0.85, 0.95, 0.8)
                cr.select_font_face("Sans", 0, 1)
                cr.set_font_size(8.0)
                cr.move_to(cx + 9.0, z_y)
                cr.show_text("z")
            return

        if self._state == "error":
            for dx in (-4.0, 4.0):
                cr.move_to(cx + dx - 1.6, ey - 1.6)
                cr.line_to(cx + dx + 1.6, ey + 1.6)
                cr.move_to(cx + dx + 1.6, ey - 1.6)
                cr.line_to(cx + dx - 1.6, ey + 1.6)
                cr.stroke()
            return

        look_x = math.sin(self._phase * 1.8) * 1.1 if self._state == "thinking" else 0.0
        for dx in (-4.0, 4.0):
            cr.arc(cx + dx + look_x, ey, 1.6, 0, math.tau)
            cr.fill()

    def _draw_steam(self, cr: Any, cx: float, base_y: float) -> None:
        cr.set_line_width(1.4)
        count = 3 if self._state == "thinking" else 2
        for idx in range(count):
            offset = idx * 1.4
            progress = ((self._phase * 0.45) + offset) % 1.0
            sx = cx + (idx - (count - 1) / 2.0) * 5.0 + math.sin(progress * math.tau) * 1.8
            sy = base_y - progress * 9.5
            alpha = (1.0 - progress) * (0.85 if self._state == "thinking" else 0.55)
            cr.set_source_rgba(0.95, 0.88, 0.80, alpha)
            cr.move_to(sx, sy + 3.0)
            cr.curve_to(sx - 2.0, sy + 1.5, sx + 2.0, sy, sx, sy - 2.0)
            cr.stroke()

    @staticmethod
    def _ellipse(cr: Any, cx: float, cy: float, rx: float, ry: float) -> None:
        cr.save()
        cr.translate(cx, cy)
        cr.scale(rx, ry)
        cr.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        cr.restore()

    @staticmethod
    def _rounded_cup(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
        cr.new_sub_path()
        cr.move_to(x, y)
        cr.line_to(x + w, y)
        cr.line_to(x + w, y + h - r)
        cr.arc(x + w - r, y + h - r, r, 0.0, math.pi * 0.5)
        cr.line_to(x + r, y + h)
        cr.arc(x + r, y + h - r, r, math.pi * 0.5, math.pi)
        cr.close_path()


class CoffeePourLoader(Gtk.DrawingArea):
    """Compact Cairo animation showing coffee pouring into a cup while loading."""

    def __init__(self) -> None:
        super().__init__()
        self.set_content_width(170)
        self.set_content_height(38)
        self._phase = 0.0
        self._timer_id = 0
        self.set_draw_func(self._on_draw)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    def _on_map(self, _widget: Gtk.Widget) -> None:
        if self._timer_id == 0:
            self._timer_id = GLib.timeout_add(72, self._on_tick)

    def _on_unmap(self, _widget: Gtk.Widget) -> None:
        if self._timer_id != 0:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    def _on_tick(self) -> bool:
        self._phase = (self._phase + 0.055) % 1.0
        self.queue_draw()
        return True

    def _on_draw(self, _area: Gtk.DrawingArea, cr: Any, _w: int, height: int) -> None:
        # Cycle: 0.0..0.75 fill cup, 0.75..1.0 gentle simmer
        fill = min(1.0, self._phase / 0.75)

        # Tilted carafe spout (top-left)
        cr.save()
        cr.translate(14.0, 10.0)
        cr.rotate(0.45 + math.sin(self._phase * math.tau) * 0.05)
        cr.set_source_rgba(0.88, 0.82, 0.76, 0.92)
        cr.rectangle(-6.0, -5.0, 12.0, 10.0)
        cr.fill()
        cr.move_to(6.0, -3.5)
        cr.line_to(11.0, -1.0)
        cr.line_to(6.0, 2.0)
        cr.close_path()
        cr.fill()
        cr.restore()

        # Pouring espresso stream
        stream_alpha = 0.95 if fill < 0.95 else (1.0 - (self._phase - 0.75) * 4.0)
        if stream_alpha > 0.05:
            cr.set_source_rgba(0.45, 0.24, 0.12, max(0.0, stream_alpha))
            cr.set_line_width(2.4)
            wobble = math.sin(self._phase * math.tau * 3.0) * 0.8
            cr.move_to(24.0, 12.0)
            cr.curve_to(27.5 + wobble, 17.0, 28.0 - wobble, 22.0, 28.0, 27.0)
            cr.stroke()

        # Cup outline (bottom-center-left)
        cx, cy = 28.0, height - 10.0
        cup_w, cup_h = 18.0, 13.0
        left, top = cx - cup_w / 2.0, cy - cup_h / 2.0

        # Rising coffee fill clipped inside cup
        cr.save()
        CoffeePetWidget._rounded_cup(cr, left, top, cup_w, cup_h, 4.0)
        cr.clip()
        fill_h = cup_h * (0.2 + 0.72 * fill)
        cr.set_source_rgb(0.40, 0.21, 0.10)
        cr.rectangle(left, top + cup_h - fill_h, cup_w, fill_h)
        cr.fill()
        # Crema ripple line
        cr.set_source_rgb(0.80, 0.58, 0.38)
        cr.rectangle(left, top + cup_h - fill_h, cup_w, 2.0)
        cr.fill()
        cr.restore()

        # Cup border & handle
        CoffeePetWidget._rounded_cup(cr, left, top, cup_w, cup_h, 4.0)
        cr.set_source_rgba(0.94, 0.88, 0.80, 0.95)
        cr.set_line_width(1.5)
        cr.stroke()
        cr.arc(cx + 9.2, cy, 3.2, -math.pi * 0.45, math.pi * 0.45)
        cr.stroke()

        # Label beside animation
        cr.set_source_rgba(0.92, 0.88, 0.84, 0.85)
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(11.5)
        cr.move_to(48.0, height * 0.62)
        dots = "." * (int(self._phase * 4) % 4)
        cr.show_text(f"Pouring reply{dots}")
