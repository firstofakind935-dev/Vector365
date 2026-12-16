"""The 1.2.0 look: top bar states and the canvas painting with the new theme."""
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication
import pytest

from vector365.overlay.projection import Projection
from vector365.overlay.ui import panels, theme
from vector365.overlay.ui.canvas import DrawTag, OverlayCanvas, Scene
from vector365.overlay.vectoring import VectorAim
from vector365.shared.world import World


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def world():
    return World.load()


def test_station_strip_only_shows_with_a_station(qapp, world):
    bar = panels.TopBar(world)
    assert bar.station.isHidden()
    bar.station.setText("IRFD_TWR")
    assert not bar.station.isHidden() and bar.station.text() == "IRFD_TWR"
    bar.station.setText("")
    assert bar.station.isHidden()


def test_status_colour_follows_relay_state(qapp, world):
    bar = panels.TopBar(world)
    bar.set_status("online", "Online")
    assert bar.status.text() == "Online" and bar.status.property("state") == "online"
    bar.set_status("offline", "Disconnected, reconnecting…")
    assert bar.status.property("state") == "warn"


def test_unseen_wallops_turn_the_button_red(qapp, world):
    bar = panels.TopBar(world)
    bar.set_wallop_count(3, 1)
    assert bar.wallops_btn.text() == "Wallops 3" and bar.wallops_btn.property("role") == "alert"
    bar.set_wallop_count(3, 0)
    assert bar.wallops_btn.property("role") == ""


def test_dividers_hide_with_their_group(qapp, world):
    bar = panels.TopBar(world)
    bar.set_lineup_mode("align")
    shown = [r for r, _ in bar._dividers if not r.isHidden()]
    bar.set_lineup_mode(None)
    assert len(shown) < len([r for r, _ in bar._dividers if not r.isHidden()])


def test_flight_plan_dialog_puts_the_callsign_on_a_strip(qapp):
    dlg = panels.FlightPlanDialog({"callsign": "TEST1", "departing": "IRFD"}, "TEST1")
    strips = [w for w in dlg.findChildren(panels.QLabel) if w.objectName() == "planstrip"]
    assert [s.text() for s in strips] == ["TEST1"]


def test_canvas_paints_tags_readout_and_banner(qapp, world):
    c = OverlayCanvas(world)
    c.setGeometry(0, 0, 400, 300)
    a = world.airports["IRFD"]
    s = Scene(projection=Projection.centred((0, 0, 400, 300), 1.0, (a.x, a.y), 60.0), banner="Press Line up")
    s.tags = [DrawTag(100, 150, "TEST1", "mine", heading=90, plan="FL350 IRFD-ITKO"), DrawTag(250, 100, "TEST2")]
    s.blips = [(300, 200)]
    s.vector = VectorAim(100, 150, 200, 120, 75, 4.2, "TEST1", True)
    c.set_scene(s)
    img = QImage(400, 300, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    c.render(p, QPoint(0, 0))
    p.end()
    # the tag's callsign is drawn in its colour, edged with the dark halo
    near = [QColor(img.pixel(x, y)) for x in range(115, 160) for y in range(122, 136)]
    green = QColor(*[int(v) for v in (90, 255, 140)])
    assert any(abs(q.green() - green.green()) < 30 and q.red() < 140 and q.alpha() > 200 for q in near)
    assert any(q.alpha() > 150 and q.lightness() < 40 for q in near)
    # the readout panel sits right-below the cursor
    assert QColor(img.pixel(260, 150)).alpha() > 200
    assert theme.STYLE.count("{") == theme.STYLE.count("}")
