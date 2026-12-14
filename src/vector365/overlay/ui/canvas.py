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
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication, QWidget

from vector365.shared.world import World

from ..handoff import heading_distance
from ..projection import Projection
from ..vectoring import VectorAim, heading_end, heading_line_px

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
READOUT_BG = QColor(20, 20, 24, 200)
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
        font = QFont("Segoe UI", 9)
        font.setBold(True)
        p.setFont(font)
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
                p.setPen(SECTOR_STAFFED if staffed else SECTOR)
                p.drawText(QPointF(x - 40, y), text)

    def _paint_airports(self, p: QPainter, proj: Projection) -> None:
        for icao, a in self.world.airports.items():
            x, y = proj.to_screen((a.x, a.y))
            p.setPen(QPen(OUTLINE, 2))
            p.drawEllipse(QPointF(x, y), 4, 4)
            p.drawText(QPointF(x + 6, y - 6), icao)
            if icao == self.scene.next_airport:
                p.setPen(QPen(NEXT_AIRPORT, 2))
                p.drawEllipse(QPointF(x, y), 10, 10)

    def _paint_navaids(self, p: QPainter, proj: Projection) -> None:
        """Waypoints as small triangles, VORs as hexagons, each with its name (24SPY data)."""
        font = p.font()
        small = QFont("Segoe UI", 7)
        p.setFont(small)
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
            p.drawText(QPointF(x + 8, y + 16), icao)

    def _paint_blips(self, p: QPainter) -> None:
        p.setPen(QPen(BLIP_BOX, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x, y in self.scene.blips:
            p.drawRect(QRectF(x - 7, y - 7, 14, 14))

    def _paint_tags(self, p: QPainter, proj: Projection) -> None:
        s = self.scene
        font = p.font()
        small = QFont(font)
        small.setBold(False)
        for t in s.tags:
            colour = COLOURS.get(t.colour, COLOURS["other"])
            if (t.flash or t.walloped) and not s.flash_on:
                continue
            p.setPen(QPen(colour, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(t.x - 8, t.y - 8, 16, 16))
            if t.walloped:
                p.setPen(QPen(QColor(255, 230, 0), 2))
                p.drawEllipse(QPointF(t.x, t.y), 13, 13)
            p.setPen(QPen(colour, 1))
            p.drawLine(QPointF(t.x + 8, t.y - 8), QPointF(t.x + 16, t.y - 16))
            p.drawText(QPointF(t.x + 18, t.y - 18), t.label)
            line_y = t.y - 4
            if t.plan:
                p.setFont(small)
                p.drawText(QPointF(t.x + 18, line_y), t.plan)
                p.setFont(font)
                line_y += 13
            if t.heading is not None:
                p.drawText(QPointF(t.x + 18, line_y), f"H{t.heading:03d}")
                p.setPen(QPen(colour, 1.5, Qt.PenStyle.DashLine))
                length = heading_line_px(proj.nm_per_px)
                p.drawLine(QPointF(t.x, t.y), QPointF(*heading_end(t.x, t.y, t.heading, length)))

    def _paint_vectoring(self, p: QPainter) -> None:
        v = self.scene.vector
        if v is None:
            return
        colour = VECTOR_ASSIGN if v.can_assign else VECTOR
        p.setPen(QPen(colour, 2))
        p.drawLine(QPointF(v.ox, v.oy), QPointF(v.cx, v.cy))
        p.drawEllipse(QPointF(v.ox, v.oy), 4, 4)
        lines = [f"{v.heading:03d}°   {v.distance:.1f} nm"]
        if v.callsign:
            lines.insert(0, v.callsign)
        lines.append("click: assign   right-click: cancel" if v.can_assign else "click to finish")
        box = QRectF(v.cx + 14, v.cy + 8, 200, 18 * len(lines) + 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(READOUT_BG)
        p.drawRoundedRect(box, 5, 5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i, line in enumerate(lines):
            p.setPen(colour if i < len(lines) - 1 else QColor(200, 200, 200))
            p.drawText(QPointF(box.x() + 8, box.y() + 20 + 18 * i), line)

    def _paint_vector(self, p: QPainter, proj: Projection) -> None:
        if not (self._dragging and self.scene.mode == "normal" and self._press_button == "left"):
            return
        a, b = self._press, self._drag_now
        p.setPen(QPen(QColor(255, 255, 255), 1.5))
        p.drawLine(a, b)
        hdg, dist = heading_distance(proj.to_grid((a.x(), a.y())), proj.to_grid((b.x(), b.y())))
        p.drawText(QPointF(b.x() + 10, b.y() + 4), f"{hdg}°  {dist:.1f} nm")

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
        rect = QRectF(x + w / 2 - 260, y + 20, 520, 34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 24, 210))
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(QColor(255, 255, 255))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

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
