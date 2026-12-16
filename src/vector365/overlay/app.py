"""The overlay app: wires login, relay client, capture loop, model and windows together.

Timers on the Qt thread:
  30 ms   pointer over an aircraft -> click-through on/off
  16 ms   rebuild the Scene and repaint
  50 ms   drain relay events into ClientState
  1 s     send sightings (only while lined up and not lost)
  500 ms  handoff watcher + flashing
  2 s     find the game window and sit just above it (not above everything)
"""
from __future__ import annotations

import logging
import math
import os

from PyQt6.QtCore import QObject, QPoint, Qt, QTimer, QUrl
from PyQt6.QtGui import QCursor, QDesktopServices
from PyQt6.QtWidgets import (QApplication, QDialog, QInputDialog, QLabel, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

from vector365.shared.stations import Kind, Pos, parse_callsign
from vector365.shared.world import World

from . import gamewin
from .capture import CaptureWorker
from .client import RelayClient
from .handoff import HandoffWatcher
from .login import LoginListener
from . import updater
from .mousewatch import MouseWatch
from .menu import build_menu, handoff_prompt
from .model import ClientState, plan_summary
from .projection import Projection
from .settings import Lineup, Settings, box_key
from .vectoring import VectorAim, bearing, snap_heading
from .ui import win32
from .ui.canvas import DrawTag, OverlayCanvas, Scene
from .ui.panels import (
    STYLE,
    AtcListWindow,
    ConnectDialog,
    FlightPlanDialog,
    TopBar,
    WallopWindow,
    to_qmenu,
)
from .vision.engine import VisionEngine
from .vision.view import ViewModel

log = logging.getLogger("vector365.overlay")

HIT_RADIUS_PX = 14
NOTICE_MS = 6000
FREE_LINEUP = "free"   # line-up key for observers / supervisors without a station


_screenshot_mode = False   # True: our windows show in captures (and tracking is paused)


def protect(widget: QWidget) -> None:
    """Keep a window out of our own screen captures (unless screenshot mode is on)."""
    win32.exclude_from_capture(int(widget.winId()), not _screenshot_mode)


class LoginDialog(QDialog):
    """Waits for the Discord login to come back through the local listener."""

    def __init__(self, relay_url: str):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("vector365 — Log in")
        self.setStyleSheet(STYLE)
        self.relay_url = relay_url
        self.listener = LoginListener()
        self.token: str | None = None
        col = QVBoxLayout(self)
        self.url = self.listener.login_url(relay_url)
        col.addWidget(QLabel("Log in with Discord in your browser to use vector365.\n"
                             "This window closes by itself when you're done.\n\n"
                             "No browser? Copy the link and paste it into one."))
        again = QPushButton("Open the browser again")
        again.clicked.connect(self.open_browser)
        col.addWidget(again)
        copy = QPushButton("Copy login link")
        copy.clicked.connect(lambda: (QApplication.clipboard().setText(self.url), copy.setText("Copied")))
        col.addWidget(copy)
        self._timer = QTimer(self, interval=200, timeout=self._poll)
        self._timer.start()
        self.open_browser()

    def open_browser(self) -> None:
        log.info("opening login page %s", self.url)
        if not QDesktopServices.openUrl(QUrl(self.url)):
            log.warning("Qt couldn't open the browser, trying the system default")
            self.listener.open_browser(self.relay_url)

    def _poll(self) -> None:
        if self.listener.done:
            self.token = self.listener.token
            self.accept()

    def done(self, result: int) -> None:  # noqa: A003 - QDialog API
        self._timer.stop()
        self.listener.close()
        super().done(result)


class OverlayApp(QObject):
    def __init__(self, qapp: QApplication, settings: Settings, world: World, token: str,
                 relogin=None, grabber_factory=None):
        super().__init__()
        self.qapp = qapp
        self.settings = settings
        self.world = world
        self.token = token
        self.relogin = relogin   # callable returning a fresh token (or None to quit)
        self.state = ClientState(world)
        self.watcher = HandoffWatcher(world.airspace, settings.handoff_nm)
        self.mouse = MouseWatch()
        self.wheel = win32.WheelHook()
        engine = VisionEngine(ViewModel())
        self.worker = CaptureWorker(engine, **({"grabber_factory": grabber_factory} if grabber_factory else {}))
        self.client: RelayClient | None = None
        self.relay_status = "connecting"
        self.mode = "normal"            # normal | area | align
        self.show_sectors = True
        self.show_navaids = True
        self.flash_on = True
        self.area: tuple[int, int, int, int] | None = None
        self._notice_until = 0
        self._last_wallop_seen = 0
        self._menu = None
        self.placed: dict[str, tuple[float, float]] = {}   # line-up: airport -> clicked logical point
        self._painted = None
        self._ui_version = 0
        self.game_hwnd: int | None = None
        self.find_game = gamewin.find_game_window
        self.auto_connect_dialog = True   # open the connect box when the relay says hello
        self.auto_sup = True              # supervisors go online as SUP on login instead
        # Vectoring (double-click, drag or click): ("tag", tag_id) follows a tagged aircraft and a click
        # assigns the heading; ("free", (gx, gy)) is a Vector24-style measuring line.
        self.vectoring: tuple[str, object] | None = None
        self.cursor_pos = lambda: (QCursor.pos().x(), QCursor.pos().y())   # stubbed in tests

        screen = qapp.primaryScreen()
        self.dpr = screen.devicePixelRatio()
        self.canvas = OverlayCanvas(world)
        self.canvas.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                                   | Qt.WindowType.Tool)
        self.canvas.setGeometry(screen.geometry())
        # The bar and panels are owned by the canvas: Windows keeps owned windows above their
        # owner, so the full-screen overlay can never cover them (and swallow their clicks).
        self.topbar = TopBar(world, self.canvas)
        self.atc = AtcListWindow(self.state, self.canvas)
        self.wallops = WallopWindow(self.state, self.canvas)

        self.canvas.clicked.connect(self.on_click)
        self.canvas.double_clicked.connect(self.on_double_click)
        self.canvas.vector_released.connect(self.finish_vectoring)
        self.canvas.area_selected.connect(self.on_area_selected)
        tb = self.topbar
        tb.connect_clicked.connect(self.on_connect_clicked)
        tb.atc_clicked.connect(lambda: self._toggle(self.atc))
        tb.wallops_clicked.connect(self.on_wallops_clicked)
        tb.lineup_clicked.connect(self.start_lineup)
        tb.recentre_clicked.connect(self.recentre)
        tb.start_view_clicked.connect(self.start_view)
        tb.sectors_toggled.connect(self._set_sectors)
        tb.navaids_toggled.connect(self._set_navaids)
        tb.screenshot_toggled.connect(self.set_screenshot_mode)
        tb.lock_clicked.connect(self.lock_lineup)
        tb.cancel_clicked.connect(self.cancel_lineup)
        tb.airport_chosen.connect(self.choose_airport)
        tb.quit_clicked.connect(self.quit)
        tb.update_clicked.connect(self.on_update_clicked)
        self.updates = updater.Updates()
        self._update_shown = ""   # what the update button last showed
        self._installing = False
        self.wallops.ack.connect(lambda wid: self.send({"type": "wallop.ack", "wallop_id": wid}))
        self.wallops.resolve.connect(lambda wid: self.send({"type": "wallop.resolve", "wallop_id": wid}))

        self._timers = []
        for ms, fn in ((30, self._poll_ctrl), (16, self._repaint), (50, self._drain), (1000, self._send_sightings),
                       (500, self._slow_tick), (2000, self._follow_game)):
            t = QTimer(self, interval=ms, timeout=fn)
            self._timers.append(t)
        if not os.environ.get("VECTOR365_NO_UPDATE_CHECK"):
            self._timers.append(QTimer(self, interval=updater.CHECK_EVERY_S * 1000,
                                       timeout=self.updates.start_check))

    # --- lifecycle ---------------------------------------------------------------

    def start(self) -> None:
        self.canvas.show()
        hwnd = int(self.canvas.winId())
        win32.make_overlay(hwnd)
        win32.exclude_from_capture(hwnd)
        win32.click_through(hwnd, True)
        self.topbar.show()
        geo = self.qapp.primaryScreen().geometry()
        self.topbar.adjustSize()
        self.topbar.move(geo.x() + (geo.width() - self.topbar.width()) // 2, geo.y())
        for w in (self.topbar, self.atc, self.wallops):
            protect(w)
        self.apply_lineup(self.settings.lineups.get(self.lineup_key) or self.settings.lineups.get(FREE_LINEUP))
        self._follow_game()
        self.wheel.install()
        self._update_home()
        self.worker.start()
        self._start_client()
        for t in self._timers:
            t.start()
        if not os.environ.get("VECTOR365_NO_UPDATE_CHECK"):
            QTimer.singleShot(3000, self.updates.start_check)

    def _follow_game(self) -> None:
        """Sit just above the game window (owned by it) so other apps opened on top of the
        game also cover the overlay. Without the game, stay on top of everything."""
        hwnd = self.find_game()
        if hwnd != self.game_hwnd:
            self.game_hwnd = hwnd
            gamewin.attach_overlay(int(self.canvas.winId()), hwnd)

    def _start_client(self) -> None:
        self.client = RelayClient(self.settings.relay_url, self.token)
        self.client.start()

    def quit(self) -> None:
        for t in self._timers:
            t.stop()
        if self.client:
            if self.state.connected:
                self.client.send({"type": "disconnect"})
            self.client.stop()
        self.worker.stop()
        self.wheel.remove()
        self.settings.save()
        self.qapp.quit()

    def send(self, msg: dict) -> None:
        if self.client is not None:
            self.client.send(msg)

    def notice(self, text: str) -> None:
        self.topbar.notice.setText(text)
        self._notice_until = NOTICE_MS // 500
        self.topbar.adjustSize()

    # --- relay events ------------------------------------------------------------

    def _drain(self) -> None:
        if self.client is None:
            return
        changed = False
        while not self.client.events.empty():
            msg = self.client.events.get_nowait()
            changed = True
            if msg["type"] == "_status":
                self._on_status(msg["state"])
                continue
            was_connected, was_callsign = self.state.connected, self.state.callsign
            self.state.apply(msg)
            if msg["type"] == "hello" and not self.state.connected and not self.client.resume_msg:
                if self.state.is_supervisor and self.auto_sup:
                    self.go_sup()
                elif self.auto_connect_dialog:
                    QTimer.singleShot(0, self.on_connect_clicked)
            elif msg["type"] == "snapshot" and (not was_connected or self.state.callsign != was_callsign):
                self._on_connected()   # also a supervisor moving between SUP and a station
            elif msg["type"] in ("snapshot", "you.updated"):
                self._show_callsign()
            elif msg["type"] == "kicked":
                self._on_left_station()
        if self.state.notices:
            self.notice(self.state.notices[-1])
            self.state.notices.clear()
        if changed:
            self.touch()
            self._refresh_panels()

    def _on_status(self, status: str) -> None:
        self.relay_status = status
        text = {"connecting": "Connecting…", "online": "Online", "offline": "Disconnected, reconnecting…",
                "auth_failed": "Login expired", "stopped": "Offline"}.get(status, status)
        self.topbar.set_status(status, text)
        if status == "auth_failed":
            self.settings.token = ""
            self.settings.save()
            token = self.relogin() if self.relogin else None
            if not token:
                self.quit()
                return
            self.token = token
            self.settings.token = token
            self.settings.save()
            self._start_client()

    def _show_callsign(self) -> None:
        if self.state.on_sup:   # online as SUP: Connect opens the box to take a station
            self.topbar.station.setText("SUP (hidden)" if (self.state.you or {}).get("hidden") else "SUP")
            self.topbar.connect_btn.setText("Connect")
        else:
            self.topbar.station.setText(self.state.callsign or "")
            self.topbar.connect_btn.setText("Disconnect")

    def _on_connected(self) -> None:
        self._show_callsign()
        self.topbar.set_supervisor(self.state.is_supervisor)
        pos = self._my_pos()
        self._set_sectors(pos is None or pos in (Pos.DEP, Pos.APP, Pos.CTR))
        self.topbar.sectors_btn.setChecked(self.show_sectors)
        lineup = self.settings.lineups.get(self.lineup_key)
        if lineup is not None:
            self.apply_lineup(lineup)
        elif self.area is None:
            self.notice("Press Line up to align vector365 with the in-game map.")
        self._update_home()
        if self._home() is not None:
            self.notice("Map just opened? Click Start view.")
        self.watcher.reset()

    def _on_left_station(self) -> None:
        self.state.disconnected()
        self.topbar.station.setText("")
        self.topbar.connect_btn.setText("Connect")
        self.topbar.set_supervisor(False)
        self.watcher.reset()

    def _refresh_panels(self) -> None:
        if self.atc.isVisible():
            self.atc.refresh()
        if self.state.is_supervisor:
            self.topbar.set_wallop_count(len(self.state.wallops), self.state.new_wallops)
            if self.wallops.isVisible():
                self.wallops.refresh()

    # --- top bar actions ---------------------------------------------------------

    def go_sup(self) -> None:
        """Supervisor: be online as SUP (not controlling), hidden or not as last chosen."""
        self.send({"type": "connect", "callsign": self.state.sup_callsign, "frequency": "",
                   "hidden": self.settings.hide_sup})

    def set_sup_hidden(self, hidden: bool) -> None:
        """The connect box's "hide me" box: saved, and applied now if online."""
        self.settings.hide_sup = hidden
        self.settings.save()
        resume = self.client.resume_msg if self.client else None
        if resume is not None:
            resume["hidden"] = hidden   # a reconnect keeps the new choice
        if self.state.connected:
            self.send({"type": "visibility.set", "hidden": hidden})

    def on_connect_clicked(self) -> None:
        if self.state.connected and not self.state.on_sup:
            self.send({"type": "disconnect"})
            self._on_left_station()
            if self.state.is_supervisor:
                self.go_sup()   # leaving a station puts a supervisor back on SUP
            return
        role = self.state.role or "observer"
        sup = role == "supervisor"
        last = "" if sup and self.settings.last_callsign.endswith("_SUP") else self.settings.last_callsign
        dlg = ConnectDialog(self.world, role, last, self.settings.last_frequency, parent=self.canvas,
                            hidden=self.settings.hide_sup, on_hidden=self.set_sup_hidden if sup else None)
        protect(dlg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        msg = dlg.message()
        if sup:
            self.settings.hide_sup = msg["hidden"]
        if sup and (not msg["callsign"] or msg["callsign"].endswith("_SUP")):
            self.settings.save()
            self.go_sup()   # stay SUP (re-sent so a changed "hide me" takes effect)
            return
        self.settings.last_callsign, self.settings.last_frequency = msg["callsign"], msg["frequency"]
        self.settings.save()
        self.send(msg)

    def on_wallops_clicked(self) -> None:
        self.state.new_wallops = 0
        self.topbar.set_wallop_count(len(self.state.wallops), 0)
        self.wallops.refresh()
        self._toggle(self.wallops)

    def _toggle(self, w: QWidget) -> None:
        if w.isVisible():
            w.hide()
        else:
            if hasattr(w, "refresh"):
                w.refresh()
            w.show()
            protect(w)

    def _set_sectors(self, on: bool) -> None:
        self.show_sectors = on

    def _set_navaids(self, on: bool) -> None:
        self.show_navaids = on

    def set_screenshot_mode(self, on: bool) -> None:
        """Let screenshots and streams see the overlay. Our own capture would then see our
        tags too, so tracking pauses until it's off again."""
        global _screenshot_mode
        _screenshot_mode = on
        self.worker.paused = on
        for w in self.qapp.topLevelWidgets():
            if w.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
                win32.exclude_from_capture(int(w.winId()), not on)
        self.notice("Screenshot mode: tracking paused" if on else "Tracking on again")

    # --- line-up (spec 5.2) ------------------------------------------------------

    @property
    def lineup_key(self) -> str:
        return self.state.station or (self.settings.last_callsign if self._is_station(self.settings.last_callsign)
                                      and not self.state.connected else FREE_LINEUP)

    @staticmethod
    def _is_station(cs: str) -> bool:
        try:
            return parse_callsign(cs).kind is Kind.STATION
        except ValueError:
            return False

    def _my_pos(self) -> Pos | None:
        st = self.state.station
        return parse_callsign(st).pos if st else None

    def _home_airport(self) -> str:
        cs = self.state.station or self.settings.last_callsign
        if self._is_station(cs) and parse_callsign(cs).icao in self.world.airports:
            return parse_callsign(cs).icao
        return self.topbar.airport_box.currentText() or "IRFD"

    def _physical(self, area) -> tuple[int, int, int, int]:
        return tuple(int(round(v * self.dpr)) for v in area)

    def apply_lineup(self, lineup: Lineup | None) -> None:
        if lineup is None:
            return
        self.area = tuple(lineup.area)
        self.worker.set_area(self._physical(self.area))
        self.worker.lock_view(lineup.screen_to_grid)

    def start_lineup(self) -> None:
        self.mode = "area"
        self.vectoring = None
        self.worker.unlock()
        self.topbar.set_lineup_mode("area")
        self.notice("Drag a box over the in-game map (leave out the game's buttons).")

    def on_area_selected(self, x: int, y: int, w: int, h: int) -> None:
        if self.mode != "area":
            return
        area = (x, y, w, h)
        saved = self.settings.lineups.get(self.lineup_key)
        if saved is not None and tuple(saved.area) == area:
            self.canvas.align_projection = Projection(saved.screen_to_grid, area, self.dpr)
        else:
            self.canvas.align_projection = self._centred(area, self._home_airport(), 14.0)
        self.placed = {}
        self.mode = "align"
        self.topbar.set_lineup_mode("align")
        self.topbar.airport_box.setCurrentText(self._airport_order()[0])
        self._prompt_next_airport()

    def _centred(self, area, icao: str, span_nm: float) -> Projection:
        a = self.world.airports.get(icao) or next(iter(self.world.airports.values()))
        return Projection.centred(area, self.dpr, (a.x, a.y), span_nm)

    def _airport_order(self) -> list[str]:
        """Airports to click, best first: my own, then my FIR's farthest first (far-apart clicks
        pin the scale down; close ones magnify every pixel of click error), then the nearest others."""
        home = self._home_airport()
        fir = self.world.airport_fir.get(home)
        h = self.world.airports[home]
        def key(icao: str):
            a = self.world.airports[icao]
            dist = math.hypot(a.x - h.x, a.y - h.y)
            same_fir = self.world.airport_fir.get(icao) == fir
            return (icao != home, not same_fir, -dist if same_fir else dist)
        return sorted(self.world.airports, key=key)

    def choose_airport(self, icao: str) -> None:
        """The next click on the map places this airport."""
        self._prompt_next_airport()
        self.touch()

    def _prompt_next_airport(self) -> None:
        icao = self.topbar.airport_box.currentText()
        if len(self.placed) >= 2:
            self.notice(f"Placed {len(self.placed)} airports. Click {icao} too for accuracy, or Lock.")
        elif self.placed:
            self.notice(f"Now click {icao} on the in-game map (or scroll to fix the size), then Lock.")
        else:
            self.notice(f"Click {icao} on the in-game map. Pick another airport in the list if it isn't in view.")

    def place_airport(self, x: float, y: float) -> None:
        """The user clicked where the selected airport is on the in-game map."""
        proj = self.canvas.align_projection
        icao = self.topbar.airport_box.currentText()
        if proj is None or icao not in self.world.airports:
            return
        self.placed[icao] = (x, y)
        pairs = [(pt, (self.world.airports[i].x, self.world.airports[i].y)) for i, pt in self.placed.items()]
        fitted = Projection.fit(proj.area, self.dpr, pairs, proj)
        if len(pairs) >= 2 and fitted is proj:
            del self.placed[icao]
            self.notice(f"That click doesn't fit the airports already placed. Check it's {icao} and click again.")
            return
        self.canvas.align_projection = fitted
        nxt = next((i for i in self._airport_order() if i not in self.placed), icao)
        self.topbar.airport_box.setCurrentText(nxt)
        self._prompt_next_airport()
        self.touch()

    def lock_lineup(self) -> None:
        proj = self.canvas.align_projection
        if self.mode != "align" or proj is None:
            return
        lineup = Lineup(tuple(proj.area), Lineup.matrix_of(proj.capture_to_grid))
        self.settings.lineups[self.lineup_key] = lineup
        x, y, w, h = proj.area
        learn = self.topbar.start_box.isChecked() or self.topbar.centre_box.isChecked()
        fitted = len(self.placed) >= 2   # fewer clicks: the scale is still the starting guess
        if learn and fitted:
            if self.topbar.start_box.isChecked():
                self.settings.spans[box_key(proj.area)] = proj.nm_per_px * w
            if self.topbar.centre_box.isChecked():   # SUP / no station saves under the free key
                self.settings.spots[self.lineup_key] = proj.to_grid((x + w / 2, y + h / 2))
        self.topbar.start_box.setChecked(False)
        self.topbar.centre_box.setChecked(False)
        self.settings.save()
        self.apply_lineup(lineup)
        self._end_lineup()
        self._update_home()
        if learn and not fitted:
            self.notice("Locked, but Start view didn't learn anything: click at least 2 airports first.")
        else:
            self.notice("Locked. Pan and zoom the in-game map as usual.")

    def _home(self) -> tuple[tuple[float, float], float] | None:
        """(player spot, start span) for this station and map box, once both were learned."""
        spot = self.settings.spots.get(self.lineup_key)
        span = self.settings.span_for(self.area)
        return (tuple(spot), span) if spot is not None and span else None

    def _update_home(self) -> None:
        self.topbar.set_home_ready(self._home() is not None)

    def start_view(self) -> None:
        """Line up from the player spot at start zoom: right after logging on in the game."""
        home = self._home()
        if home is None:
            missing = []
            if self.settings.span_for(self.area) is None:
                missing.append("'Start zoom'")
            if self.lineup_key not in self.settings.spots:
                missing.append("'Centred on me'")
            self.notice(f"Not learned yet: press Line up, tick {' and '.join(missing)}, then Lock.")
            return
        proj = Projection.centred(self.area, self.dpr, home[0], home[1])
        self.worker.set_area(self._physical(self.area))
        self.worker.lock_view(proj.capture_to_grid)
        self.notice("Lined up from the start view.")
        self.touch()

    def cancel_lineup(self) -> None:
        self._end_lineup()
        self.apply_lineup(self.settings.lineups.get(self.lineup_key))

    def _end_lineup(self) -> None:
        self.mode = "normal"
        self.placed = {}
        self.canvas.align_projection = None
        self.topbar.set_lineup_mode(None)
        self.topbar.set_supervisor(self.state.is_supervisor)

    def recentre(self) -> None:
        spot = self.settings.spots.get(self.lineup_key)
        if spot is not None and self.area is not None and self.worker.view.screen_to_grid is not None:
            w, h = self.area[2] * self.dpr, self.area[3] * self.dpr
            self.worker.recentre_on(tuple(spot), (w / 2, h / 2))
            self.notice("Centred on you. Switch the map small → big first if you panned.")
            return
        if self.worker.view.reference is None:
            self.notice("Line up first.")
            return
        self.worker.recentre()
        self.notice("Re-centred on the saved view.")

    # --- per-frame ---------------------------------------------------------------

    def _poll_ctrl(self) -> None:
        # no Ctrl (people bind it to push-to-talk): take the mouse only over an aircraft
        interactive = (self.mode != "normal" or self.vectoring is not None or self.canvas.pressed
                       or self._over_aircraft())
        self.canvas.set_interactive(interactive)
        hwnd = int(self.canvas.winId())
        win32.click_through(hwnd, not interactive)
        # always: menus and panels stay open after the pointer moves away, and the game hides the
        # pointer over them (only touches the cursor over our own windows)
        if win32.keep_cursor_visible(hwnd):
            log.info("mouse pointer was hidden over the overlay (%s mode); shown again", self.mode)
        # follow drag/scroll on the in-game map (used for frames the image tracker can't read)
        if (self.mode == "normal" and not interactive and not _screenshot_mode and self.area is not None
                and self.worker.view.active):
            motion, ticks = self.mouse.poll(self._physical(self.area), win32.cursor_pos(), win32.left_down(),
                                            self.wheel.take(), self.settings.wheel_factor or 1.25)
            if motion is not None:
                self.worker.add_mouse(motion, ticks)
        else:
            self.wheel.take()
            self.mouse.reset()

    def _over_aircraft(self) -> bool:
        if self.area is None or _screenshot_mode:
            return False
        track, tv = self.hit(*self.cursor_pos())
        return track is not None or tv is not None

    def projection(self) -> Projection | None:
        view = self.worker.view
        if view.screen_to_grid is None or self.area is None:
            return None
        return Projection(view.screen_to_grid, self.area, self.dpr)

    def build_scene(self) -> Scene:
        proj = self.projection()
        result = self.worker.latest
        view = self.worker.view
        scene = Scene(mode=self.mode, projection=proj, lost=view.lost, show_sectors=self.show_sectors,
                      show_navaids=self.show_navaids,
                      my_fir=self.state.station_fir, flash_on=self.flash_on)
        if self.state.connected:
            scene.fir_labels = {fir: self.state.fir_label(fir) for fir in self.world.airspace.firs}
        online = self.relay_status == "online" and self.state.connected
        walloped = self.state.walloped_callsigns() if self.state.is_supervisor else set()
        shown: set[str] = set()
        if proj is not None and result is not None and not result.lost:
            for t in result.tracks:
                if t.missed:
                    continue
                x, y = proj.capture_to_screen((t.x, t.y))
                tv = self.state.tag_for_local(t.id) if online else None
                if tv is None:
                    scene.blips.append((x, y))
                    continue
                shown.add(tv.id)
                unsure = t.uncertain or t.merged
                colour = "uncertain" if unsure else tv.state
                scene.tags.append(DrawTag(x, y, tv.callsign + ("?" if unsure else ""), colour,
                                          flash=tv.state == "offered_to_me",
                                          walloped=self.state.is_supervisor and (
                                              tv.walloped or tv.callsign.replace(" ", "").upper() in walloped),
                                          heading=tv.heading, plan=plan_summary(self.state.plan_for(tv.callsign))))
        if proj is not None and not view.lost and self.state.connected:
            for tag_id in self.state.tags:
                if tag_id in shown:
                    continue
                tv = self.state.tag_view(tag_id)
                x, y = proj.to_screen((tv.x, tv.y))
                if proj.contains((x, y)):
                    scene.tags.append(DrawTag(x, y, tv.callsign, "remote" if online else "offline",
                                              flash=tv.state == "offered_to_me", heading=tv.heading,
                                              plan=plan_summary(self.state.plan_for(tv.callsign))))
        if self.mode == "align":
            scene.placed = [(x, y, icao) for icao, (x, y) in self.placed.items()]
            scene.next_airport = self.topbar.airport_box.currentText()
        scene.vector = self._aim(proj)
        scene.banner = self._banner(proj, view)
        return scene

    # --- vectoring -----------------------------------------------------------------

    def _tag_screen_pos(self, tag_id: str, proj: Projection) -> tuple[float, float] | None:
        """Where a tagged aircraft is now: its local track if we see it, else the relay position."""
        result = self.worker.latest
        if result is not None and not result.lost:
            for t in result.tracks:
                if not t.missed and self.state.local_to_tag.get(t.id) == tag_id:
                    return proj.capture_to_screen((t.x, t.y))
        tv = self.state.tag_view(tag_id)
        return proj.to_screen((tv.x, tv.y)) if tv else None

    def _aim(self, proj: Projection | None) -> VectorAim | None:
        if self.vectoring is None or proj is None or self.mode != "normal" or self.worker.view.lost:
            return None
        kind, ref = self.vectoring
        if kind == "tag":
            tv = self.state.tag_view(ref)
            origin = self._tag_screen_pos(ref, proj) if tv else None
            if origin is None:          # the tag was dropped or removed
                self.vectoring = None
                return None
            callsign, can_assign = tv.callsign, self.state.can_vector(tv)
        else:
            origin, callsign, can_assign = proj.to_screen(ref), None, False
        cx, cy = self.cursor_pos()
        a, b = proj.to_grid(origin), proj.to_grid((cx, cy))
        return VectorAim(origin[0], origin[1], cx, cy, snap_heading(bearing(a, b)),
                         math.dist(a, b), callsign, can_assign)

    def on_double_click(self, x: float, y: float) -> None:
        """Double-click: vector the tagged aircraft under the mouse (drag and let go, or click),
        or measure from here."""
        proj = self.projection()
        if self.mode != "normal" or proj is None or self.worker.view.lost:
            return
        _, tv = self.hit(x, y)
        self.vectoring = ("tag", tv.id) if tv is not None else ("free", proj.to_grid((x, y)))
        self.touch()

    def start_vectoring(self, tag_id: str) -> None:
        self.vectoring = ("tag", tag_id)
        self.touch()

    def finish_vectoring(self, x: float, y: float) -> None:
        """The click that ends vectoring: assign the heading if allowed."""
        aim = self._aim(self.projection())
        if aim is not None and aim.can_assign and self.vectoring and self.vectoring[0] == "tag":
            proj = self.projection()
            a, b = proj.to_grid((aim.ox, aim.oy)), proj.to_grid((x, y))
            self.send({"type": "heading.assign", "tag_id": self.vectoring[1],
                       "heading": snap_heading(bearing(a, b))})
        self.cancel_vectoring()

    def cancel_vectoring(self) -> None:
        self.vectoring = None
        self.touch()

    def _banner(self, proj, view) -> str | None:
        if self.worker.error:
            return self.worker.error
        if self.mode != "normal":
            return None
        if proj is None:
            return "Press Line up to align vector365 with the in-game map"
        if view.lost:
            return "Lost alignment: put the map back on the saved view and press Re-centre"
        if self.relay_status == "offline":
            return "Disconnected, reconnecting…"
        return None

    def _repaint(self) -> None:
        """Repaint only when something on screen could have changed. Repainting the full-screen
        see-through window costs real time, and it competes with tracking for the CPU."""
        key = (id(self.worker.latest), self.flash_on, self.mode, self.canvas.interactive, self.area,
               self.worker.view.lost, self.worker.error, self.relay_status, self.show_sectors, self.show_navaids, self._ui_version,
               self.cursor_pos() if self.vectoring else None)
        if key == self._painted:
            return
        self._painted = key
        self._place_canvas()
        self.canvas.set_scene(self.build_scene())

    def _place_canvas(self) -> None:
        """Whole screen while lining up (or before), just the map area otherwise."""
        screen = self.qapp.primaryScreen().geometry()
        if self.mode != "normal" or self.area is None:
            want = (screen.x(), screen.y(), screen.width(), screen.height())
        else:
            want = tuple(self.area)
        g = self.canvas.geometry()
        if (g.x(), g.y(), g.width(), g.height()) != want:
            self.canvas.setGeometry(*want)

    def touch(self) -> None:
        """Something the scene shows changed outside the tracked fields: repaint next tick."""
        self._ui_version += 1

    def _send_sightings(self) -> None:
        result = self.worker.latest
        if not self.state.connected or result is None or result.lost or not self.worker.view.active:
            return
        items = [{"local_id": lid, "x": x, "y": y} for lid, x, y in result.sightings][:500]
        if items:
            self.send({"type": "sightings", "items": items})

    def _slow_tick(self) -> None:
        self.flash_on = not self.flash_on
        if self._notice_until:
            self._notice_until -= 1
            if not self._notice_until:
                self.topbar.notice.setText("")
                self.topbar.adjustSize()   # shrink back once the notice is gone
        f = self.worker.engine.wheel.factor
        if f is not None and (self.settings.wheel_factor is None or abs(f - self.settings.wheel_factor) > 0.01):
            self.settings.wheel_factor = f
            self.settings.save()
        self._watch_handoffs()
        self._update_tick()

    # --- updates -------------------------------------------------------------------

    def _update_tick(self) -> None:
        up = self.updates
        rel = up.release
        if up.state == "available" and rel is not None:
            shown = (f"Update to {rel.version}", True,
                     "A new version is out. Click to update; the app closes and opens again.")
        elif up.state == "downloading":
            shown = (f"Updating… {int(up.progress * 100)}%", False, "Downloading the update")
        elif up.state == "failed":
            shown = ("Retry update", True, up.error)
        else:
            shown = None
        key = repr(shown)
        if key != self._update_shown:
            if up.state == "available" and self._update_shown in ("", "None"):
                self.notice(f"vector365 {rel.version} is out: click Update to {rel.version}.")
            if up.state == "failed":
                self.notice(f"Update failed: {up.error}")
            self._update_shown = key
            if shown:
                self.topbar.set_update(*shown)
            else:
                self.topbar.set_update(None)
        if up.state == "ready" and up.installer is not None and not self._installing:
            self._installing = True
            log.info("installing update %s", up.installer)
            try:
                updater.install(up.installer)
            except OSError as e:
                self._installing = False
                up.state, up.error = "failed", f"couldn't start the installer: {e}"
                return
            self.quit()

    def on_update_clicked(self) -> None:
        rel = self.updates.release
        if rel is None:
            return
        if not updater.can_self_update():
            # running from source: nothing to replace, show the release instead
            QDesktopServices.openUrl(QUrl(rel.page))
            self.notice("Running from source: get the new version from the release page.")
            return
        box = QMessageBox(QMessageBox.Icon.Question, "vector365 update",
                          f"Update to vector365 {rel.version}?\n\nIt downloads the update, closes, "
                          "installs it and opens again by itself.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self.canvas)
        box.setStyleSheet(STYLE)
        protect(box)
        if box.exec() == QMessageBox.StandardButton.Yes:
            self.updates.start_download()
            self._update_tick()

    def _watch_handoffs(self) -> None:
        me = self.state.station
        if not me:
            return
        mine = [(t["id"], t["callsign"], t["x"], t["y"]) for t in self.state.tags.values()
                if t["owner"] == me and not t["offer_to"]]
        for prompt in self.watcher.update(self.state.station_fir, mine):
            tv = self.state.tag_view(prompt.tag_id)
            if tv is None:
                continue
            self._popup(handoff_prompt(self.state, tv, prompt.fir_ahead), tv, None, self._tag_screen(tv))

    # --- clicks and menus (spec 6.1, 6.3) ----------------------------------------

    def _tag_screen(self, tv) -> QPoint:
        proj = self.projection()
        if proj is None:
            return self.canvas.geometry().center()
        x, y = proj.to_screen((tv.x, tv.y))
        return QPoint(int(x) + 20, int(y))

    def hit(self, x: float, y: float):
        """Nearest visible local track (or remote tag) under a click: (track, TagView)."""
        proj = self.projection()
        result = self.worker.latest
        if proj is None or result is None or self.worker.view.lost:
            return None, None
        best, best_d = None, HIT_RADIUS_PX
        for t in result.tracks:
            if t.missed:
                continue
            sx, sy = proj.capture_to_screen((t.x, t.y))
            d = math.hypot(sx - x, sy - y)
            if d <= best_d:
                best, best_d = t, d
        if best is not None:
            return best, self.state.tag_for_local(best.id)
        for tag_id in self.state.tags:
            tv = self.state.tag_view(tag_id)
            sx, sy = proj.to_screen((tv.x, tv.y))
            if math.hypot(sx - x, sy - y) <= HIT_RADIUS_PX:
                return None, tv
        return None, None

    def on_click(self, x: float, y: float, button: str) -> None:
        if self.mode == "align" and button == "left":
            self.place_airport(x, y)
            return
        if self.mode != "normal":
            return
        if self.vectoring is not None:
            if button == "left":
                self.finish_vectoring(x, y)
            else:
                self.cancel_vectoring()
            return
        track, tv = self.hit(x, y)
        if track is None and tv is None:
            return
        if button == "left" and tv is None and track is not None:
            self.do_action("tag.create", track.id, None, track)
            return
        items = build_menu(self.state, tv, track.id if track else None, uncertain=bool(track and track.uncertain))
        self._popup(items, tv, track, QPoint(int(x), int(y)))

    def _popup(self, items, tv, track, at: QPoint) -> None:
        if not items:
            return
        menu = to_qmenu(items, lambda action, arg: self.do_action(action, arg, tv, track), self.canvas)
        protect(menu)
        self._menu = menu   # keep a reference while it's open
        menu.popup(at)   # `at` is already in screen coordinates

    def _ask(self, title: str, label: str, text: str = "") -> str | None:
        dlg = QInputDialog(self.canvas)
        dlg.setStyleSheet(STYLE)
        dlg.setWindowTitle(title)
        dlg.setLabelText(label)
        dlg.setTextValue(text)
        protect(dlg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return dlg.textValue().strip()

    def do_action(self, action: str, arg, tv, track) -> None:
        if action == "tag.create":
            if not (self.state.is_staff and self.state.connected) or track is None:
                return
            callsign = self._ask("Tag aircraft", "Callsign:")
            if callsign:
                result = self.worker.latest
                pos = next(((gx, gy) for lid, gx, gy in (result.sightings if result else []) if lid == track.id), None)
                if pos is None:
                    self.notice("That aircraft moved out of view.")
                    return
                self.send({"type": "tag.create", "local_id": track.id, "callsign": callsign.upper()[:16],
                           "x": pos[0], "y": pos[1]})
        elif action == "plan":
            dlg = FlightPlanDialog(self.state.plan_for(tv.callsign), tv.callsign, self.canvas)
            protect(dlg)
            dlg.exec()
        elif action == "confirm":
            self.worker.confirm(arg)
        elif action in ("assume", "release"):
            self.send({"type": action, "tag_id": tv.id})
        elif action == "accept":
            self.send({"type": "handoff.accept", "tag_id": tv.id})
        elif action == "refuse":
            self.send({"type": "handoff.refuse", "tag_id": tv.id})
        elif action == "handoff":
            self.send({"type": "handoff.offer", "tag_id": tv.id, "to_station": arg})
        elif action == "wallop":
            reason = self._ask(f"Wallop {tv.callsign}", "Reason (optional):")
            if reason is not None:
                self.send({"type": "wallop.create", "tag_id": tv.id, "reason": reason[:200]})
        elif action == "tag.edit":
            callsign = self._ask("Edit tag", "Callsign:", tv.callsign)
            if callsign:
                self.send({"type": "tag.edit", "tag_id": tv.id, "callsign": callsign.upper()[:16]})
        elif action == "tag.remove":
            self.send({"type": "tag.remove", "tag_id": tv.id})
        elif action == "vector":
            self.start_vectoring(tv.id)
        elif action == "heading.clear":
            self.send({"type": "heading.assign", "tag_id": tv.id, "heading": None})
