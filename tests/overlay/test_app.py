"""The whole overlay app, offscreen: real relay, real vision engine, fake screen capture
(the real minimap screenshot with painted aircraft)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("VECTOR365_NO_UPDATE_CHECK", "1")   # no GitHub calls from tests

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from tests.overlay.conftest import paint_plane  # noqa: E402
from tests.overlay.live_relay import relay, wait_event  # noqa: E402,F401
from vector365.overlay.app import OverlayApp  # noqa: E402
from vector365.overlay.client import RelayClient  # noqa: E402
from vector365.overlay.login import dev_login  # noqa: E402
from vector365.overlay.projection import Projection  # noqa: E402
from vector365.overlay.settings import Settings  # noqa: E402
from vector365.overlay.ui.canvas import OverlayCanvas, Scene, DrawTag  # noqa: E402
from vector365.shared.grid import Similarity  # noqa: E402
from vector365.shared.world import World  # noqa: E402

NM = 0.05
SIZE = 400
# Put the capture over IRFD: grid = image pixel * NM + OFFSET
OFFSET = (20.79 - 420 * NM, 21.21 - 380 * NM)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def world():
    return World.load()


class FakeScreen:
    def __init__(self, minimap):
        self.minimap = minimap
        self.cam = (300, 250)
        self.planes = [(420, 380), (560, 470)]
        self.noise = False   # map covered / jumped: frames the tracker can't follow

    def grab(self, rect):
        if self.noise:
            return np.random.default_rng().integers(0, 255, (rect[3], rect[2], 3), dtype=np.uint8)
        img = self.minimap.copy()
        for x, y in self.planes:
            paint_plane(img, x, y)
        cx, cy = self.cam
        return img[cy:cy + rect[3], cx:cx + rect[2]].copy()


def pump(qapp, cond, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


@pytest.fixture
def overlay(qapp, world, relay, minimap, tmp_path, monkeypatch):
    monkeypatch.setenv("VECTOR365_HOME", str(tmp_path))
    monkeypatch.delenv("VECTOR365_RELAY", raising=False)
    settings = Settings(relay_url=relay.url)
    screen = FakeScreen(minimap)
    app = OverlayApp(qapp, settings, world, dev_login(relay.url, "Tom", "controller"),
                     grabber_factory=lambda: screen.grab)
    app.auto_connect_dialog = False
    app.find_game = lambda: None   # never touch a real game window from tests
    app.start()
    app.screen = screen
    yield app
    app.quit()


def line_up(app):
    app.start_lineup()
    app.on_area_selected(0, 0, SIZE, SIZE)
    assert app.mode == "align"
    cam = app.screen.cam
    app.canvas.align_projection = Projection(
        Similarity(NM, 0, cam[0] * NM + OFFSET[0], cam[1] * NM + OFFSET[1]), (0, 0, SIZE, SIZE), app.dpr)
    app.lock_lineup()
    assert app.mode == "normal" and app.lineup_key in app.settings.lineups


def test_tag_assume_and_handoff_through_the_overlay(qapp, overlay, relay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR", "frequency": "121.000"})
    pump(qapp, lambda: app.state.connected)
    assert app.topbar.station.text() == "IRFD_TWR"
    line_up(app)
    assert "IRFD_TWR" in app.settings.lineups   # saved per station

    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    scene = app.build_scene()
    assert len(scene.blips) == 2 and scene.banner is None

    # tag the aircraft at image pixel (420, 380): IRFD's airport position
    lid, gx, gy = min(app.worker.latest.sightings, key=lambda s: abs(s[1] - 20.79) + abs(s[2] - 21.21))
    assert (gx, gy) == pytest.approx((20.79, 21.21), abs=0.1)
    app.send({"type": "tag.create", "local_id": lid, "callsign": "DAL68", "x": gx, "y": gy})
    pump(qapp, lambda: app.state.tag_for_local(lid) is not None)
    tv = app.state.tag_for_local(lid)
    labels = {t.label: t.colour for t in app.build_scene().tags}
    assert labels == {"DAL68": "unassumed"}

    # Ctrl+click hit test finds it at its screen position
    sx, sy = app.projection().to_screen((gx, gy))
    track, hit_tag = app.hit(sx + 3, sy - 2)
    assert track.id == lid and hit_tag.id == tv.id

    app.do_action("assume", None, tv, track)
    pump(qapp, lambda: app.state.tag_view(tv.id).state == "mine")

    # Approach connects on another machine; the handoff goes to them
    other = RelayClient(relay.url, dev_login(relay.url, "Ann", "controller"))
    other.start()
    try:
        wait_event(other, "_status", state="online")
        other.send({"type": "connect", "callsign": "IRFD_APP"})
        pump(qapp, lambda: "IRFD_APP" in app.state.sessions)
        assert [c.station for c in app.state.handoff_choices()][0] == "IRFD_APP"
        app.do_action("handoff", "IRFD_APP", app.state.tag_view(tv.id), track)
        pump(qapp, lambda: app.state.tag_view(tv.id).state == "offered_by_me")
    finally:
        other.stop()


def test_pan_keeps_tag_on_the_aircraft(qapp, overlay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR"})
    pump(qapp, lambda: app.state.connected)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    before = sorted((round(x, 1), round(y, 1)) for _, x, y in app.worker.latest.sightings)
    app.screen.cam = (315, 258)   # the user drags the in-game map a little
    time.sleep(0.5)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    after = sorted((round(x, 1), round(y, 1)) for _, x, y in app.worker.latest.sightings)
    assert [c for p in after for c in p] == pytest.approx([c for p in before for c in p], abs=0.1)


def test_garbage_frame_shows_lost_banner_and_recentre_recovers(qapp, overlay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None)
    app.screen.noise = True
    pump(qapp, lambda: app.worker.view.lost)
    assert "Lost alignment" in app.build_scene().banner
    app.screen.noise = False
    app.recentre()
    pump(qapp, lambda: not app.worker.view.lost and app.build_scene().banner is None)


def test_canvas_paints_tags_and_sectors(qapp, world):
    canvas = OverlayCanvas(world)
    canvas.resize(400, 400)
    proj = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 16.0)
    canvas.set_scene(Scene(projection=proj, my_fir="IRFD", fir_labels={"IRFD": ("IRFD_CTR 124.850", True)},
                           tags=[DrawTag(200, 200, "DAL68", "mine")], blips=[(100, 100)]))
    img = canvas.grab().toImage()
    lit = sum(1 for x in range(0, 400, 4) for y in range(0, 400, 4) if img.pixelColor(x, y).alpha() > 0)
    assert lit > 20
    # line-up mode draws the airport outline instead
    canvas.align_projection = proj
    canvas.set_scene(Scene(mode="align"))
    assert canvas.grab().toImage().pixelColor(200, 200) is not None


def test_canvas_catches_the_mouse_only_when_interactive(qapp, world):
    """Windows sends clicks on fully transparent pixels to the window underneath, so while
    the overlay should take input (Ctrl or line-up) every pixel must have some alpha."""
    canvas = OverlayCanvas(world)
    canvas.resize(200, 200)
    canvas.set_scene(Scene())
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() == 0
    canvas.set_interactive(True)
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() > 0
    canvas.set_scene(Scene(mode="area"))
    assert canvas.grab().toImage().pixelColor(5, 5).alpha() > 0
    canvas.set_interactive(False)
    canvas.set_scene(Scene())
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() == 0


def test_bar_and_panels_are_owned_by_the_overlay(overlay):
    """Clicking the full-screen overlay raises it; owned windows always stay above their owner,
    so the overlay can never cover the top bar (Lock, Re-centre…) or the panels."""
    for w in (overlay.topbar, overlay.atc, overlay.wallops):
        assert w.isWindow() and w.parentWidget() is overlay.canvas


def test_line_up_by_clicking_airports(qapp, overlay):
    """Draw the box, click two airports where they are on the map, Lock: aircraft land on
    the right grid positions."""
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_APP"})
    pump(qapp, lambda: app.state.connected)
    app.start_lineup()
    app.on_area_selected(0, 0, SIZE, SIZE)
    order = app._airport_order()
    assert order[0] == "IRFD" and app.world.airport_fir[order[1]] == "IRFD"   # my FIR's airports first
    assert app.topbar.airport_box.currentText() == "IRFD"

    # where the airports really are on this capture (grid = (cam + pixel) * NM + OFFSET)
    cam = app.screen.cam
    def screen_of(icao):
        a = app.world.airports[icao]
        return ((a.x - OFFSET[0]) / NM - cam[0], (a.y - OFFSET[1]) / NM - cam[1])
    second = app.topbar.airport_box.currentText
    app.on_click(*screen_of("IRFD"), "left")
    nxt = second()
    assert nxt != "IRFD" and nxt == order[1]
    app.on_click(*screen_of(nxt), "left")
    scene = app.build_scene()
    assert [p[2] for p in scene.placed] == ["IRFD", nxt]
    app.lock_lineup()
    assert app.mode == "normal" and "IRFD_APP" in app.settings.lineups

    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    got = sorted((round(x, 2), round(y, 2)) for _, x, y in app.worker.latest.sightings)
    want = sorted((round(px * NM + OFFSET[0], 2), round(py * NM + OFFSET[1], 2)) for px, py in app.screen.planes)
    assert [c for p in got for c in p] == pytest.approx([c for p in want for c in p], abs=0.05)


def test_no_runway_centrelines_drawn(qapp, world):
    """The game already draws approach lines; the overlay mustn't add its own."""
    assert not hasattr(OverlayCanvas, "_paint_centrelines")
    assert "airport" not in Scene.__dataclass_fields__


def _tagged_and_assumed(qapp, app, callsign="DAL68"):
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR"})
    pump(qapp, lambda: app.state.connected)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    lid, gx, gy = min(app.worker.latest.sightings, key=lambda s: abs(s[1] - 20.79) + abs(s[2] - 21.21))
    app.send({"type": "tag.create", "local_id": lid, "callsign": callsign, "x": gx, "y": gy})
    pump(qapp, lambda: app.state.tag_for_local(lid) is not None)
    tv = app.state.tag_for_local(lid)
    app.do_action("assume", None, tv, None)
    pump(qapp, lambda: app.state.tag_view(tv.id).state == "mine")
    return tv, app.projection().to_screen((gx, gy))


def test_double_click_aircraft_aim_and_click_assigns_heading(qapp, overlay):
    app = overlay
    tv, (sx, sy) = _tagged_and_assumed(qapp, app)
    app.cursor_pos = lambda: (sx + 80, sy + 1)            # cursor due east of the aircraft
    app.on_double_click(sx + 2, sy - 1)
    aim = app.build_scene().vector
    assert aim.callsign == "DAL68" and aim.can_assign
    assert aim.heading == 90 and (aim.ox, aim.oy) == pytest.approx((sx, sy), abs=2)
    assert aim.distance == pytest.approx(80 * app.projection().nm_per_px, rel=0.05)
    # aim moves with the cursor; the click assigns the snapped heading
    app.cursor_pos = lambda: (sx - 57, sy + 57)           # south-west: 225
    assert app.build_scene().vector.heading == 225
    app.on_click(sx - 57, sy + 57, "left")
    assert app.vectoring is None and app.build_scene().vector is None
    pump(qapp, lambda: app.state.tag_view(tv.id).heading == 225)
    drawn = [t for t in app.build_scene().tags if t.label == "DAL68"]
    assert drawn and drawn[0].heading == 225
    # the tag menu offers to clear it
    from vector365.overlay.menu import build_menu
    actions = [i.action for i in build_menu(app.state, app.state.tag_view(tv.id))]
    assert "vector" in actions and "heading.clear" in actions
    app.do_action("heading.clear", None, app.state.tag_view(tv.id), None)
    pump(qapp, lambda: app.state.tag_view(tv.id).heading is None)


def test_right_click_cancels_vectoring_without_sending(qapp, overlay):
    app = overlay
    tv, (sx, sy) = _tagged_and_assumed(qapp, app)
    app.cursor_pos = lambda: (sx, sy - 60)
    app.on_double_click(sx, sy)
    assert app.build_scene().vector.heading == 360
    app.on_click(sx, sy - 60, "right")
    assert app.vectoring is None
    time.sleep(0.3)
    pump(qapp, lambda: True)
    assert app.state.tag_view(tv.id).heading is None


def test_double_click_empty_map_is_a_free_measuring_vector(qapp, overlay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None)
    app.cursor_pos = lambda: (150, 50)
    app.on_double_click(50, 50)                       # nothing there
    aim = app.build_scene().vector
    assert aim.callsign is None and not aim.can_assign and aim.heading == 90
    assert aim.distance == pytest.approx(100 * app.projection().nm_per_px, rel=0.02)
    app.on_click(150, 50, "left")
    assert app.vectoring is None


def test_canvas_double_click_does_not_fire_single_click(qapp, world):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    canvas = OverlayCanvas(world)
    canvas.resize(300, 300)
    canvas.show()
    singles, doubles = [], []
    canvas.clicked.connect(lambda x, y, b: singles.append(b))
    canvas.double_clicked.connect(lambda x, y: doubles.append((x, y)))
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    QTest.qWait(QApplication.styleHints().mouseDoubleClickInterval() + 150)
    assert len(doubles) == 1 and singles == []
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(120, 120))
    assert singles == []                              # held back for the double-click interval
    QTest.qWait(QApplication.styleHints().mouseDoubleClickInterval() + 150)
    assert singles == ["left"]
    QTest.mouseClick(canvas, Qt.MouseButton.RightButton, pos=QPoint(120, 120))
    assert singles == ["left", "right"]               # right clicks aren't delayed
    canvas.close()


def test_canvas_paints_vectoring_and_heading_lines(qapp, world):
    from vector365.overlay.vectoring import VectorAim
    canvas = OverlayCanvas(world)
    canvas.resize(400, 400)
    proj = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 16.0)
    base = Scene(projection=proj, show_sectors=False, show_navaids=False)
    canvas.set_scene(base)
    empty = canvas.grab().toImage()
    canvas.set_scene(Scene(projection=proj, show_sectors=False, show_navaids=False,
                           tags=[DrawTag(200, 200, "DAL68", "mine", heading=90)],
                           vector=VectorAim(100, 300, 300, 300, 90, 4.2, "SWA1", True)))
    img = canvas.grab().toImage()
    def painted(image, xs, y):
        return any(image.pixelColor(x, y).alpha() > 0 for x in xs)
    # 16 nm across 400 px: the 0.95 nm heading line reaches about 24 px east of the tag
    assert not painted(empty, range(210, 222), 200)
    assert painted(img, range(210, 222), 200)            # dashed heading line east of the tag
    assert not painted(img, range(235, 260), 200)        # ...and no further
    assert img.pixelColor(200, 300).alpha() > 0          # the vectoring line
    zoomed = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 4.0)
    canvas.set_scene(Scene(projection=zoomed, show_sectors=False, show_navaids=False,
                           tags=[DrawTag(200, 200, "DAL68", "mine", heading=90)]))
    assert painted(canvas.grab().toImage(), range(270, 290), 200)   # zoomed in: longer on screen


def test_hidden_pointer_check_runs_every_tick(overlay, monkeypatch):
    """Menus and panels stay open after Ctrl is let go, so the check runs every tick.
    keep_cursor_visible itself only acts over our own windows (the click-through map
    overlay isn't hit by WindowFromPoint, so the game keeps its pointer there)."""
    from vector365.overlay.ui import win32
    calls = []
    monkeypatch.setattr(win32, "ctrl_down", lambda: False)
    monkeypatch.setattr(win32, "keep_cursor_visible", lambda hwnd: calls.append(hwnd) or False)
    overlay._poll_ctrl()
    assert calls == [int(overlay.canvas.winId())]


def test_canvas_paints_navaids_unless_turned_off(qapp, world):
    canvas = OverlayCanvas(world)
    canvas.resize(400, 400)
    proj = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 8.0)
    rfd = next(n for n in world.navaids if n.ident == "RFD")
    x, y = (round(v) for v in proj.to_screen((rfd.x, rfd.y)))

    def near_vor(image):
        return any(image.pixelColor(x + dx, y + dy).alpha() > 0 for dx in range(-6, 7) for dy in range(-6, 7))
    canvas.set_scene(Scene(projection=proj, show_sectors=False, show_navaids=False))
    assert not near_vor(canvas.grab().toImage())
    canvas.set_scene(Scene(projection=proj, show_sectors=False))
    assert near_vor(canvas.grab().toImage())


def test_navaids_button_toggles_them_in_the_scene(overlay):
    assert overlay.build_scene().show_navaids
    overlay.topbar.navaids_btn.setChecked(False)
    assert not overlay.build_scene().show_navaids
    overlay.topbar.navaids_btn.setChecked(True)


def test_connect_box_fills_the_frequency_for_the_station_typed(qapp, world):
    from PyQt6.QtTest import QTest
    from vector365.overlay.ui.panels import ConnectDialog
    # reopened with last time's station and frequency, the frequency still follows the station
    dlg = ConnectDialog(world, "controller", "IRFD_TWR", "121.000")
    assert dlg.frequency.text() == "121.000"
    dlg.callsign.clear()
    QTest.keyClicks(dlg.callsign, "irfd_gnd")
    assert dlg.callsign.text() == "IRFD_GND" and dlg.frequency.text() == "118.100"
    dlg.callsign.clear()
    QTest.keyClicks(dlg.callsign, "IRFD_CTR")
    assert dlg.frequency.text() == "124.850"


def test_connect_box_keeps_a_frequency_typed_by_hand(qapp, world):
    from PyQt6.QtTest import QTest
    from vector365.overlay.ui.panels import ConnectDialog
    dlg = ConnectDialog(world, "controller")
    QTest.keyClicks(dlg.callsign, "IRFD_TWR")
    assert dlg.frequency.text() == "121.000"
    dlg.frequency.clear()
    QTest.keyClicks(dlg.frequency, "199.998")
    dlg.callsign.clear()
    QTest.keyClicks(dlg.callsign, "IRFD_GND")
    assert dlg.frequency.text() == "199.998"


def test_supervisor_goes_online_as_sup_then_takes_and_leaves_a_station(qapp, world, relay, minimap, tmp_path,
                                                                     monkeypatch):
    monkeypatch.setenv("VECTOR365_HOME", str(tmp_path))
    monkeypatch.delenv("VECTOR365_RELAY", raising=False)
    screen = FakeScreen(minimap)
    app = OverlayApp(qapp, Settings(relay_url=relay.url), world, dev_login(relay.url, "Sam", "supervisor"),
                     grabber_factory=lambda: screen.grab)
    app.auto_connect_dialog = False
    app.find_game = lambda: None
    app.start()
    try:
        pump(qapp, lambda: app.state.on_sup)
        assert app.state.callsign == "SAM_SUP" and app.topbar.station.text() == "SUP"
        assert [(r.callsign, r.name) for r in app.state.atc_rows("All ATC")] == [("SUP", "Sam")]
        app.send({"type": "connect", "callsign": "IRFD_CTR", "frequency": "124.850", "hidden": False})
        pump(qapp, lambda: app.state.station == "IRFD_CTR")
        assert app.topbar.station.text() == "IRFD_CTR" and app.topbar.connect_btn.text() == "Disconnect"
        assert [(r.callsign, r.sup) for r in app.state.atc_rows("All ATC")] == [("IRFD_CTR", True)]
        app.on_connect_clicked()   # Disconnect: back to SUP
        pump(qapp, lambda: app.state.on_sup)
        assert app.topbar.connect_btn.text() == "Connect"
    finally:
        app.quit()


def test_hide_box_applies_at_once(qapp, world, relay, minimap, tmp_path, monkeypatch):
    monkeypatch.setenv("VECTOR365_HOME", str(tmp_path))
    monkeypatch.delenv("VECTOR365_RELAY", raising=False)
    screen = FakeScreen(minimap)
    app = OverlayApp(qapp, Settings(relay_url=relay.url), world, dev_login(relay.url, "Sam", "supervisor"),
                     grabber_factory=lambda: screen.grab)
    app.auto_connect_dialog = False
    app.find_game = lambda: None
    app.start()
    other = RelayClient(relay.url, dev_login(relay.url, "Ann", "controller"))
    other.start()
    try:
        pump(qapp, lambda: app.state.on_sup)
        wait_event(other, "_status", state="online")
        other.send({"type": "connect", "callsign": "IRFD_APP"})
        wait_event(other, "snapshot")
        app.set_sup_hidden(True)
        pump(qapp, lambda: app.topbar.station.text() == "SUP (hidden)")
        wait_event(other, "session.left", callsign="SAM_SUP")
        assert app.settings.hide_sup and app.client.resume_msg["hidden"] is True
        app.set_sup_hidden(False)
        wait_event(other, "session.joined")
        pump(qapp, lambda: app.topbar.station.text() == "SUP")
    finally:
        other.stop()
        app.quit()


def test_screenshot_mode_pauses_tracking_and_toggles_back(qapp, overlay):
    overlay.topbar.screenshot_btn.setChecked(True)
    assert overlay.worker.paused
    assert "paused" in overlay.topbar.notice.text()
    overlay.topbar.screenshot_btn.setChecked(False)
    assert not overlay.worker.paused



def test_lock_learns_home_and_start_view_lines_up_without_clicks(qapp, overlay):
    from vector365.overlay.settings import box_key
    overlay.topbar.start_box.setChecked(True)
    overlay.topbar.centre_box.setChecked(True)
    overlay.start_lineup()
    overlay.on_area_selected(0, 0, SIZE, SIZE)
    proj = Projection(Similarity(NM, 0, 3.0, 4.0), (0, 0, SIZE, SIZE), overlay.dpr)
    overlay.canvas.align_projection = proj
    overlay.placed = {"IRFD": (1, 1), "IPPH": (2, 2)}   # two airports clicked
    overlay.lock_lineup()
    key = overlay.lineup_key
    x, y, w, h = proj.area
    assert overlay.settings.spans[box_key(proj.area)] == pytest.approx(proj.nm_per_px * w)
    assert overlay.settings.spots[key] == pytest.approx(proj.to_grid((x + w / 2, y + h / 2)))
    assert not overlay.topbar.start_box.isChecked()


def test_start_view_uses_spot_and_span(qapp, overlay):
    from vector365.overlay.settings import box_key
    overlay.area = (0, 0, 400, 300)
    overlay.settings.spots[overlay.lineup_key] = (10.0, 20.0)
    overlay.settings.spans[box_key(overlay.area)] = 40.0
    overlay.start_view()
    proj = overlay.projection()
    assert proj.to_grid((200, 150)) == pytest.approx((10.0, 20.0))
    assert proj.nm_per_px == pytest.approx(0.1)


def test_recentre_with_spot_keeps_zoom(qapp, overlay):
    from vector365.overlay.settings import box_key
    from vector365.shared.grid import Similarity
    overlay.area = (0, 0, 400, 300)
    overlay.settings.spots[overlay.lineup_key] = (10.0, 20.0)
    overlay.settings.spans[box_key(overlay.area)] = 40.0
    overlay.start_view()
    view = overlay.worker.view
    view.screen_to_grid = view.screen_to_grid.then(Similarity(2.0, 0.0, 5.0, 5.0))
    overlay.recentre()
    proj = overlay.projection()
    assert proj.to_grid((200, 150)) == pytest.approx((10.0, 20.0))
    assert proj.nm_per_px == pytest.approx(0.2)


def test_start_view_says_what_is_missing(qapp, overlay):
    overlay.area = (0, 0, 400, 300)
    overlay.settings.spots.clear()
    overlay.settings.spans.clear()
    overlay.start_view()
    assert "Start zoom" in overlay.topbar.notice.text() and "Centred on me" in overlay.topbar.notice.text()


def test_lock_without_two_airports_learns_nothing(qapp, overlay):
    overlay.settings.spots.clear()
    overlay.settings.spans.clear()
    overlay.topbar.start_box.setChecked(True)
    overlay.topbar.centre_box.setChecked(True)
    line_up(overlay)   # sets the projection directly, no airports clicked
    assert overlay.settings.spans == {} and overlay.settings.spots == {}
    assert "at least 2 airports" in overlay.topbar.notice.text()


def test_overlay_takes_the_mouse_only_over_aircraft_without_ctrl(qapp, overlay, monkeypatch):
    """No Ctrl (people use it as push-to-talk): the map overlay takes the mouse while the
    pointer is over an aircraft, or while vectoring, and lets it through everywhere else."""
    from vector365.overlay.ui import win32
    monkeypatch.setattr(win32, "ctrl_down", lambda: True)          # held for PTT: ignored
    app = overlay
    tv, (sx, sy) = _tagged_and_assumed(qapp, app)
    app.cursor_pos = lambda: (sx + 300, sy + 300)
    app._poll_ctrl()
    assert not app.canvas.interactive
    app.cursor_pos = lambda: (sx + 2, sy - 1)
    app._poll_ctrl()
    assert app.canvas.interactive
    app.start_vectoring(tv.id)
    app.cursor_pos = lambda: (sx + 300, sy + 300)
    app._poll_ctrl()
    assert app.canvas.interactive                                    # aiming anywhere
    app.cancel_vectoring()
    app._poll_ctrl()
    assert not app.canvas.interactive


def test_canvas_double_click_and_drag_releases_a_vector(qapp, world):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    canvas = OverlayCanvas(world)
    canvas.resize(300, 300)
    canvas.show()
    doubles, released, singles = [], [], []
    canvas.double_clicked.connect(lambda x, y: doubles.append((x, y)))
    canvas.vector_released.connect(lambda x, y: released.append((x, y)))
    canvas.clicked.connect(lambda x, y, b: singles.append(b))
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QMouseEvent

    def send(kind, x, held):
        pos = QPointF(x, 100)
        btn = Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
        buttons = Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton
        QApplication.sendEvent(canvas, QMouseEvent(kind, pos, canvas.mapToGlobal(pos), btn, buttons,
                                                   Qt.KeyboardModifier.NoModifier))
    T = QEvent.Type
    send(T.MouseButtonPress, 100, True)
    send(T.MouseButtonRelease, 100, False)
    send(T.MouseButtonDblClick, 100, True)          # second press of the double-click
    send(T.MouseMove, 160, True)                    # drag out to aim
    send(T.MouseButtonRelease, 160, False)          # let go: assign
    assert len(doubles) == 1 and len(released) == 1
    # a plain double-click (no drag) only starts vectoring; the next click finishes it
    send(T.MouseButtonPress, 100, True)
    send(T.MouseButtonRelease, 100, False)
    send(T.MouseButtonDblClick, 100, True)
    send(T.MouseButtonRelease, 100, False)
    assert len(doubles) == 2 and len(released) == 1
    QTest.qWait(QApplication.styleHints().mouseDoubleClickInterval() + 150)
    assert singles == []
    canvas.close()


def test_tag_shows_plan_line_under_callsign(qapp, overlay):
    app = overlay
    tv, _ = _tagged_and_assumed(qapp, app)
    app.state.plans["DAL68"] = {"key": "DAL68", "callsign": "DAL68", "flight_level": "350",
                                "departing": "IRFD", "arriving": "ITKO"}
    drawn = [t for t in app.build_scene().tags if t.label == "DAL68"]
    assert drawn and drawn[0].plan == "FL350 IRFD-ITKO"



def test_update_button_shows_progress_and_installs(overlay, monkeypatch, tmp_path):
    from vector365.overlay import updater
    rel = updater.Release("9.0.0", "https://github.com/x/releases/tag/v9.0.0", "u", 3, None, "")
    up = overlay.updates
    up.release, up.state = rel, "available"
    overlay._update_tick()
    assert not overlay.topbar.update_btn.isHidden() and overlay.topbar.update_btn.text() == "Update to 9.0.0"
    up.state, up.progress = "downloading", 0.42
    overlay._update_tick()
    assert overlay.topbar.update_btn.text() == "Updating… 42%" and not overlay.topbar.update_btn.isEnabled()
    started, quit_called = [], []
    monkeypatch.setattr(updater, "install", lambda path: started.append(path))
    monkeypatch.setattr(overlay, "quit", lambda: quit_called.append(1))
    up.state, up.installer = "ready", tmp_path / "setup.exe"
    overlay._update_tick()
    overlay._update_tick()                      # only once
    assert started == [tmp_path / "setup.exe"] and quit_called == [1]


def test_update_from_source_opens_release_page(overlay, monkeypatch):
    from vector365.overlay import app as app_mod, updater
    opened = []
    monkeypatch.setattr(updater, "can_self_update", lambda: False)
    monkeypatch.setattr(app_mod.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    overlay.updates.release = updater.Release("9.0.0", "https://github.com/x/releases/tag/v9.0.0", "u", 3, None, "")
    overlay.updates.state = "available"
    overlay.on_update_clicked()
    assert opened == ["https://github.com/x/releases/tag/v9.0.0"] and overlay.updates.state == "available"


def test_no_update_button_without_a_release(overlay):
    overlay._update_tick()
    assert overlay.topbar.update_btn.isHidden()
