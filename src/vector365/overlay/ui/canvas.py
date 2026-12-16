"""The full-screen transparent overlay that draws over the in-game map (spec 3.1, 5.6).

It paints a `Scene` that the app rebuilds about 30 times a second. Layers, back to
front: sector lines and labels, untagged blip boxes, tags (with assigned-heading lines),
the vector tool / vectoring line, then line-up helpers and banners.

Everything is in *screen* (logical) coordinates: the window can be the whole screen
(line-up) or just the map area (normal use, much cheaper to repaint), and painting and
mouse positions are translated by the window's position.

Mouse input only arrives while the window isn't click-through (pointer over an aircraft,
vectoring, or line-up; no Ctrl, people use it for push-to-talk). Signals:
  clicked(x, y, button)        a short click ("left" / "right") at logical x, y. On the
                               map a left click waits out the double-click interval, so the
                               first half of a double-click never opens a menu or dialog.
  double_clicked(x, y)         double-click on the map (starts vectoring)
  vector_released(x, y)        the button let go after double-click-and-drag (assigns)
  area_selected(x, y, w, h)    the map-area rectangle drawn during line-up
  projection_changed()         the line-up outline was dragged or zoomed
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication, QWidget

from vector365.shared.world import World

from ..handoff import heading_distance
from ..projection import Projection
from ..vectoring import VectorAim, heading_end, heading_line_px
from . import theme
from .theme import halo_pen, halo_text

DRAG_THRESHOLD_PX = 4
# Windows only sends the mouse to pixels of a transparent window that have some alpha.
# While the overlay should take input, it's covered with this near-invisible layer.
CATCH_MOUSE = QColor(0, 0, 0, 1)
AREA_TINT = QColor(0, 0, 0, 60)   # line-up step 1: obvious that the overlay is waiting for a box

COLOURS = {
    "mine": QColor(90, 255, 140),
    "other": QColor(235, 235, 235),
    "unassumed": QColor(240, 215, 110),
    "offered_to_me": QColor(255, 90, 255),
    "offered_by_me": QColor(110, 220, 255),
    "uncertain": QColor(255, 165, 60),
    "remote": QColor(180, 180, 180),
    "offline": QColor(130, 130, 130),
}
SECTOR = QColor(120, 200, 255, 150)
SECTOR_MINE = QColor(120, 220, 255, 230)
SECTOR_STAFFED = QColor(120, 255, 170, 190)
TMA = QColor(120, 200, 255, 90)
OUTLINE = QColor(255, 255, 255, 220)
BLIP_BOX = QColor(255, 255, 255, 140)
PLACED = QColor(90, 255, 140)
NEXT_AIRPORT = QColor(255, 215, 90)
VECTOR = QColor(255, 255, 255)
VECTOR_ASSIGN = QColor(90, 255, 140)
READOUT_BG = theme.PANEL
NAVAID = QColor(190, 190, 200, 170)       # waypoints and VORs: dim, under the traffic


@dataclass
class DrawTag:
    x: float
    y: float
    label: str
    colour: str = "unassumed"
    flash: bool = False
    walloped: bool = False
    heading: int | None = None   # assigned heading: "H270" under the callsign + dashed line
    plan: str = ""               # "FL350 IRFD-ITKO" under the callsign (filed flight plan)


@dataclass
class Scene:
    mode: str = "normal"                       # normal | area | align
    projection: Projection | None = None
    lost: bool = False
    show_sectors: bool = True
    show_navaids: bool = True
    my_fir: str | None = None
    fir_labels: dict[str, tuple[str, bool]] = field(default_factory=dict)
    placed: list[tuple[float, float, str]] = field(default_factory=list)   # line-up: clicked airports
    next_airport: str | None = None            # line-up: the airport the next click places
    tags: list[DrawTag] = field(default_factory=list)
    blips: list[tuple[float, float]] = field(default_factory=list)
    banner: str | None = None
    flash_on: bool = True
    vector: VectorAim | None = None            # vectoring in progress (double-click)


class OverlayCanvas(QWidget):
    clicked = pyqtSignal(float, float, str)
    double_clicked = pyqtSignal(float, float)
    vector_released = pyqtSignal(float, float)
    area_selected = pyqtSignal(int, int, int, int)
    projection_changed = pyqtSignal()

    def __init__(self, world: World, parent=None):
        super().__init__(parent)
        self.world = world
        self.scene = Scene()
        self.align_projection: Projection | None = None
        self._press: QPointF | None = None
        self._press_button = ""
        self._drag_now: QPointF | None = None
        self._dragging = False
        self._vector_press: QPointF | None = None   # second press of a double-click, still held
        self.interactive = False
        self._single = QTimer(self)          # pending single left click (may become a double)
        self._single.setSingleShot(True)
        self._single.timeout.connect(self._emit_single)
        self._single_at: QPointF | None = None
        self._firs = {k: list(p.exterior.coords) for k, p in world.airspace.firs.items()}
        self._fir_anchor = {k: p.representative_point().coords[0] for k, p in world.airspace.firs.items()}
        self._tmas = {k: list(p.exterior.coords) for k, p in world.airspace.tmas.items()}
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(False)

    # --- drawing ----------------------------------------------------------------

    def set_scene(self, scene: Scene) -> None:
        self.scene = scene
        self.update()

    def set_interactive(self, on: bool) -> None:
        """Take the mouse (over an aircraft, vectoring or line-up) or let it fall through to the game."""
        if on != self.interactive:
            self.interactive = on
            self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
            self.update()

    def _projection(self) -> Projection | None:
        if self.scene.mode == "align":
            return self.align_projection
        return self.scene.projection

    def paintEvent(self, event):  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.scene
        proj = self._projection()
        p.setFont(theme.LABEL_FONT)
        p.translate(-self.x(), -self.y())   # draw in screen coordinates

        if self.interactive:
            p.fillRect(QRectF(self.geometry()), AREA_TINT if s.mode == "area" else CATCH_MOUSE)
        if s.mode == "area" or (s.mode == "align" and proj is not None):
            self._paint_area_frame(p, proj)
        if proj is not None and s.mode == "align":
            self._paint_sectors(p, proj, labels=False, outline=True)
            self._paint_airports(p, proj)
        if s.mode == "align":
            self._paint_placed(p)
        elif proj is not None and not s.lost and s.mode == "normal":
            p.setClipRect(QRectF(*proj.area))
            if s.show_sectors:
                self._paint_sectors(p, proj, labels=True, outline=False)
            if s.show_navaids:
                self._paint_navaids(p, proj)
            self._paint_blips(p)
            self._paint_tags(p, proj)
            self._paint_vector(p, proj)
            self._paint_vectoring(p)
            p.setClipping(False)
        if s.mode == "area" and self._press is not None and self._drag_now is not None:
            p.setPen(QPen(OUTLINE, 2, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(self._press, self._drag_now).normalized())
        if s.banner:
            self._paint_banner(p, s.banner, proj)
        p.end()

    def _poly(self, proj: Projection, coords) -> QPolygonF:
        m = proj.logical_to_grid.inverse()
        return QPolygonF([QPointF(*m.apply(c)) for c in coords])

    def _paint_sectors(self, p: QPainter, proj: Projection, labels: bool, outline: bool) -> None:
        s = self.scene
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(TMA, 1, Qt.PenStyle.DashLine))
        for coords in self._tmas.values():
            p.drawPolygon(self._poly(proj, coords))
        for fir, coords in self._firs.items():
            staffed = s.fir_labels.get(fir, ("", False))[1]
            if outline:
                pen = QPen(OUTLINE, 1.5)
            elif fir == s.my_fir:
                pen = QPen(SECTOR_MINE, 3)
            else:
                pen = QPen(SECTOR_STAFFED if staffed else SECTOR, 1.5)
            p.setPen(pen)
            p.drawPolygon(self._poly(proj, coords))
        p.setPen(QPen(TMA, 1, Qt.PenStyle.DotLine))     # old border inside a shared sector (ISKP/IBTH)
        for line in self.world.airspace.inner_borders:
            p.drawPolyline(self._poly(proj, line))
        if labels:
            for fir, (text, staffed) in s.fir_labels.items():
                if fir not in self._fir_anchor:
                    continue
                x, y = proj.to_screen(self._fir_anchor[fir])
                w = p.fontMetrics().horizontalAdvance(text)
                colour = QColor(SECTOR_STAFFED if staffed else SECTOR)
                colour.setAlpha(235)
                halo_text(p, QPointF(x - w / 2, y), text, colour, 2.5)

    def _paint_airports(self, p: QPainter, proj: Projection) -> None:
        for icao, a in self.world.airports.items():
            x, y = proj.to_screen((a.x, a.y))
            p.setPen(QPen(OUTLINE, 2))
            p.drawEllipse(QPointF(x, y), 4, 4)
            halo_text(p, QPointF(x + 7, y - 6), icao, OUTLINE)
            if icao == self.scene.next_airport:
                p.setPen(QPen(NEXT_AIRPORT, 2))
                p.drawEllipse(QPointF(x, y), 10, 10)

    def _paint_navaids(self, p: QPainter, proj: Projection) -> None:
        """Waypoints as small triangles, VORs as hexagons, each with its name (24SPY data)."""
        font = p.font()
        p.setFont(theme.NAVAID_FONT)
        p.setPen(QPen(NAVAID, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        x0, y0, w, h = proj.area
        for n in self.world.navaids:
            x, y = proj.to_screen((n.x, n.y))
            if not (x0 - 40 <= x <= x0 + w + 40 and y0 - 20 <= y <= y0 + h + 20):
                continue
            if n.kind == "vor":
                p.drawPolygon(QPolygonF([QPointF(x + 5 * math.cos(a), y + 5 * math.sin(a))
                                         for a in (k * math.pi / 3 for k in range(6))]))
                p.drawPoint(QPointF(x, y))
            else:
                p.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y + 3), QPointF(x - 4, y + 3)]))
            r = p.fontMetrics().horizontalAdvance(n.ident)
            p.drawText(QPointF(x - r / 2, y + 14), n.ident)
        p.setFont(font)

    def _paint_placed(self, p: QPainter) -> None:
        """Where the user clicked each airport on the in-game map."""
        p.setPen(QPen(PLACED, 2))
        for x, y, icao in self.scene.placed:
            p.drawLine(QPointF(x - 8, y), QPointF(x + 8, y))
            p.drawLine(QPointF(x, y - 8), QPointF(x, y + 8))
            halo_text(p, QPointF(x + 8, y + 18), icao, PLACED)

    def _paint_blips(self, p: QPainter) -> None:
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x, y in self.scene.blips:
            for pen in halo_pen(BLIP_BOX, 1):
                p.setPen(pen)
                p.drawRect(QRectF(x - 7, y - 7, 14, 14))

    def _paint_tags(self, p: QPainter, proj: Projection) -> None:
        """Target box, a short leader, then the data block: callsign, filed plan, assigned heading."""
        s = self.scene
        under_box = QPen(theme.HALO, 3.5)
        for t in s.tags:
            colour = COLOURS.get(t.colour, COLOURS["other"])
            if (t.flash or t.walloped) and not s.flash_on:
                continue
            soft = QColor(colour)
            soft.setAlpha(215)
            box = QRectF(t.x - 7, t.y - 7, 14, 14)
            p.setBrush(Qt.BrushStyle.NoBrush)
            if t.heading is not None:
                under, over = halo_pen(colour, 1.5, Qt.PenStyle.DashLine)
                end = QPointF(*heading_end(t.x, t.y, t.heading, heading_line_px(proj.nm_per_px)))
                for pen in (under, over):
                    p.setPen(pen)
                    p.drawLine(QPointF(t.x, t.y), end)
            for pen in (under_box, QPen(colour, 1.5)):
                p.setPen(pen)
                p.drawRect(box)
            if t.walloped:
                for pen in (QPen(theme.HALO, 4), QPen(QColor(theme.ALERT), 2)):
                    p.setPen(pen)
                    p.drawEllipse(QPointF(t.x, t.y), 13, 13)
            for pen in halo_pen(colour, 1):
                p.setPen(pen)
                p.drawLine(QPointF(t.x + 7, t.y - 7), QPointF(t.x + 15, t.y - 15))
            x = t.x + 18
            p.setFont(theme.TAG_FONT)
            halo_text(p, QPointF(x, t.y - 17), t.label, colour)
            p.setFont(theme.TAG_SMALL)
            line_y = t.y - 4
            for text in filter(None, [t.plan, f"H{t.heading:03d}" if t.heading is not None else ""]):
                halo_text(p, QPointF(x, line_y), text, soft)
                line_y += 13
        p.setFont(theme.LABEL_FONT)

    def _readout(self, p: QPainter, at: QPointF, rows: list[tuple[str, object, QColor]], edge: QColor) -> None:
        """A small console panel with a coloured edge. rows: (text, font, colour)."""
        pad, gap = 10, 3
        sizes = [QFontMetricsF(f) for _, f, _ in rows]
        w = max(m.horizontalAdvance(t) for (t, _, _), m in zip(rows, sizes)) + 2 * pad + 3
        h = sum(m.height() for m in sizes) + gap * (len(rows) - 1) + 2 * pad - 4
        box = QRectF(at.x(), at.y(), w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(READOUT_BG)
        p.drawRoundedRect(box, 3, 3)
        p.setBrush(edge)
        p.drawRect(QRectF(box.x(), box.y(), 3, h))
        y = box.y() + pad - 2
        for (text, f, colour), m in zip(rows, sizes):
            p.setFont(f)
            p.setPen(colour)
            p.drawText(QPointF(box.x() + pad + 3, y + m.ascent()), text)
            y += m.height() + gap
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(theme.LABEL_FONT)

    def _paint_vectoring(self, p: QPainter) -> None:
        v = self.scene.vector
        if v is None:
            return
        colour = VECTOR_ASSIGN if v.can_assign else VECTOR
        for pen in halo_pen(colour, 2):
            p.setPen(pen)
            p.drawLine(QPointF(v.ox, v.oy), QPointF(v.cx, v.cy))
            p.drawEllipse(QPointF(v.ox, v.oy), 4, 4)
        rows = []
        if v.callsign:
            rows.append((v.callsign, theme.TAG_FONT, colour))
        rows.append((f"{v.heading:03d}°", theme.PANEL_BIG, colour))
        rows.append((f"{v.distance:.1f} nm", theme.PANEL_FONT, QColor(theme.INK)))
        rows.append(("Click to assign, right-click to cancel" if v.can_assign else "Click to finish",
                     theme.TAG_SMALL, theme.MUTED))
        self._readout(p, QPointF(v.cx + 16, v.cy + 10), rows, colour)

    def _paint_vector(self, p: QPainter, proj: Projection) -> None:
        if not (self._dragging and self.scene.mode == "normal" and self._press_button == "left"):
            return
        a, b = self._press, self._drag_now
        for pen in halo_pen(VECTOR, 1.5):
            p.setPen(pen)
            p.drawLine(a, b)
        hdg, dist = heading_distance(proj.to_grid((a.x(), a.y())), proj.to_grid((b.x(), b.y())))
        halo_text(p, QPointF(b.x() + 10, b.y() + 4), f"{hdg}°  {dist:.1f} nm", VECTOR)

    def _paint_area_frame(self, p: QPainter, proj: Projection | None) -> None:
        if proj is None:
            return
        p.setPen(QPen(QColor(255, 255, 255, 160), 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(*proj.area))

    def _paint_banner(self, p: QPainter, text: str, proj: Projection | None) -> None:
        if proj is not None:
            x, y, w, _ = proj.area
        else:
            x, y, w = self.x(), self.y() + 60, self.width()
        p.setFont(theme.PANEL_FONT)
        m = QFontMetricsF(theme.PANEL_FONT)
        bw = min(m.horizontalAdvance(text) + 40, max(w - 20, 120))
        rect = QRectF(x + w / 2 - bw / 2, y + 20, bw, m.height() + 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.PANEL)
        p.drawRoundedRect(rect, 3, 3)
        p.setBrush(theme.PANEL_EDGE)
        p.drawRect(QRectF(rect.x(), rect.y(), 3, rect.height()))
        p.setPen(QColor(theme.INK))
        p.drawText(rect.adjusted(8, 0, -6, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
        p.setFont(theme.LABEL_FONT)

    # --- mouse ------------------------------------------------------------------

    def mousePressEvent(self, e):  # noqa: N802
        self._vector_press = None   # a new press: any double-click hold is over
        self._press = e.globalPosition()
        self._drag_now = e.globalPosition()
        self._press_button = "right" if e.button() == Qt.MouseButton.RightButton else "left"
        self._dragging = False

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._press is None:
            return
        prev = self._drag_now
        self._drag_now = e.globalPosition()
        if not self._dragging:
            moved = self._drag_now - self._press
            self._dragging = abs(moved.x()) + abs(moved.y()) > DRAG_THRESHOLD_PX
        if self._dragging and self.scene.mode == "align" and self.align_projection is not None:
            d = self._drag_now - prev
            self.align_projection = self.align_projection.panned(d.x(), d.y())
            self.projection_changed.emit()
        self.update()

    @property
    def pressed(self) -> bool:
        return self._press is not None or self._vector_press is not None

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._vector_press is not None:
            start, end = self._vector_press, e.globalPosition()
            self._vector_press = None
            moved = end - start
            if abs(moved.x()) + abs(moved.y()) > DRAG_THRESHOLD_PX:
                self.vector_released.emit(end.x(), end.y())
            return
        if self._press is None:
            return
        start, end = self._press, e.globalPosition()
        was_drag, button = self._dragging, self._press_button
        self._press = self._drag_now = None
        self._dragging = False
        if self.scene.mode == "area" and was_drag:
            r = QRectF(start, end).normalized()
            if r.width() > 50 and r.height() > 50:
                self.area_selected.emit(int(r.x()), int(r.y()), int(r.width()), int(r.height()))
        elif not was_drag:
            if button == "left" and self.scene.mode == "normal" and self.scene.vector is None:
                self._single_at = end   # wait: this may be the first half of a double-click
                self._single.start(QApplication.styleHints().mouseDoubleClickInterval())
            else:
                self.clicked.emit(end.x(), end.y(), button)
        self.update()

    def _emit_single(self) -> None:
        if self._single_at is not None:
            at, self._single_at = self._single_at, None
            self.clicked.emit(at.x(), at.y(), "left")

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton or self.scene.mode != "normal":
            return
        self._single.stop()
        self._single_at = None
        self._press = self._drag_now = None
        pos = e.globalPosition()
        self._vector_press = pos
        self.double_clicked.emit(pos.x(), pos.y())

    def wheelEvent(self, e):  # noqa: N802
        if self.scene.mode != "align" or self.align_projection is None:
            return
        steps = e.angleDelta().y() / 120
        factor = 1.1 ** steps
        pos = e.globalPosition()
        self.align_projection = self.align_projection.zoomed(factor, (pos.x(), pos.y()))
        self.projection_changed.emit()
        self.update()
