"""The overlay's small windows: top bar, connect box, ATC list, wallops, flight plan
(spec 3.1, 4.2, 6.3, 7.4, 9, 10). They only read `ClientState` and report what the
user chose through signals or callbacks; the app sends the relay messages.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vector365.shared.stations import Kind, Pos, parse_callsign
from vector365.shared.world import World

from ..menu import MenuItem
from ..model import FILTERS, ClientState

STYLE = """
QWidget { background: #1e1f22; color: #e8e8e8; font-family: 'Segoe UI'; font-size: 9pt; }
QPushButton { background: #2b2d31; border: 1px solid #3a3c42; padding: 3px 9px; border-radius: 3px; }
QPushButton:hover { background: #35373c; }
QPushButton:checked { background: #3d5a80; }
QLineEdit, QComboBox { background: #2b2d31; border: 1px solid #3a3c42; padding: 3px; }
QTableWidget { gridline-color: #2b2d31; }
QHeaderView::section { background: #2b2d31; border: none; padding: 3px; }
QMenu { background: #1e1f22; border: 1px solid #3a3c42; }
QMenu::item:selected { background: #3d5a80; }
"""


def station_options(world: World) -> list[str]:
    """Autocomplete list for the connect box: every airport x position, plus OBS/SUP examples."""
    out = []
    for icao in sorted(world.airports):
        fir = world.airport_fir.get(icao)
        for pos in Pos:
            if pos in (Pos.DEP, Pos.APP, Pos.CTR) and fir != icao and not world.frequency(f"{icao}_{pos.name}"):
                continue
            if f"{icao}_{pos.name}" in world.unavailable_stations:
                continue
            if pos is Pos.APRON and not world.frequency(f"{icao}_APRON"):
                continue   # only airports with their own apron station
            out.append(f"{icao}_{pos.name}")
    return out


def default_frequency(world: World, callsign: str) -> str:
    try:
        cs = parse_callsign(callsign)
    except ValueError:
        return ""
    if cs.kind is not Kind.STATION:
        return ""
    return world.frequency(cs.raw) or ""


class TopBar(QWidget):
    """Slim always-clickable bar: status, station, notices and buttons."""
    connect_clicked = pyqtSignal()
    atc_clicked = pyqtSignal()
    wallops_clicked = pyqtSignal()
    lineup_clicked = pyqtSignal()
    recentre_clicked = pyqtSignal()
    start_view_clicked = pyqtSignal()
    sectors_toggled = pyqtSignal(bool)
    navaids_toggled = pyqtSignal(bool)
    screenshot_toggled = pyqtSignal(bool)
    lock_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()
    airport_chosen = pyqtSignal(str)
    quit_clicked = pyqtSignal()
    update_clicked = pyqtSignal()

    def __init__(self, world: World, parent: QWidget | None = None):
        # Owned by the overlay canvas (parent), so Windows always keeps it above the overlay.
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setStyleSheet(STYLE)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        title = QLabel("vector365")
        title.setStyleSheet("font-weight: bold; color: #7fc8ff;")
        self.status = QLabel("Offline")
        self.station = QLabel("")
        self.station.setStyleSheet("font-weight: bold;")
        self.notice = QLabel("")
        self.notice.setStyleSheet("color: #ffd27f;")
        self.connect_btn = QPushButton("Connect")
        self.atc_btn = QPushButton("ATC")
        self.wallops_btn = QPushButton("Wallops")
        self.sectors_btn = QPushButton("Sectors")
        self.sectors_btn.setCheckable(True)
        self.sectors_btn.setChecked(True)
        self.navaids_btn = QPushButton("Navaids")
        self.navaids_btn.setCheckable(True)
        self.navaids_btn.setChecked(True)
        self.screenshot_btn = QPushButton("Screenshot")
        self.screenshot_btn.setCheckable(True)
        self.screenshot_btn.setToolTip("Show the overlay in screenshots and streams. Tracking pauses while on.")
        self.lineup_btn = QPushButton("Line up")
        self.recentre_btn = QPushButton("Re-centre")
        self.start_view_btn = QPushButton("Start view")
        self.start_box = QCheckBox("Start zoom (just logged on)")
        self.centre_box = QCheckBox("Centred on me (small → big)")
        self.airport_box = QComboBox()
        self.airport_box.addItems(sorted(world.airports))
        self.lock_btn = QPushButton("Lock")
        self.lock_btn.setStyleSheet("background: #2f6b3d;")
        self.cancel_btn = QPushButton("Cancel")
        self.update_btn = QPushButton("Update")
        self.update_btn.setStyleSheet("background: #2f6b3d;")
        self.update_btn.setVisible(False)
        quit_btn = QPushButton("✕")
        for w in (title, self.status, self.station, self.notice):
            row.addWidget(w)
        row.addSpacing(16)   # small fixed gap: the bar stays only as wide as its contents
        for w in (self.airport_box, self.start_box, self.centre_box, self.lock_btn, self.cancel_btn,
                  self.connect_btn, self.atc_btn, self.wallops_btn, self.sectors_btn, self.navaids_btn,
                  self.screenshot_btn, self.lineup_btn, self.recentre_btn, self.start_view_btn, self.update_btn,
                  quit_btn):
            row.addWidget(w)
        self.connect_btn.clicked.connect(self.connect_clicked)
        self.atc_btn.clicked.connect(self.atc_clicked)
        self.wallops_btn.clicked.connect(self.wallops_clicked)
        self.lineup_btn.clicked.connect(self.lineup_clicked)
        self.recentre_btn.clicked.connect(self.recentre_clicked)
        self.start_view_btn.clicked.connect(self.start_view_clicked)
        self.sectors_btn.toggled.connect(self.sectors_toggled)
        self.navaids_btn.toggled.connect(self.navaids_toggled)
        self.screenshot_btn.toggled.connect(self.screenshot_toggled)
        self.lock_btn.clicked.connect(self.lock_clicked)
        self.cancel_btn.clicked.connect(self.cancel_clicked)
        self.airport_box.textActivated.connect(self.airport_chosen)
        quit_btn.clicked.connect(self.quit_clicked)
        self.update_btn.clicked.connect(self.update_clicked)
        self.set_lineup_mode(None)
        self.set_supervisor(False)
        self._drag: QPoint | None = None

    def set_lineup_mode(self, mode: str | None) -> None:
        aligning = mode == "align"
        self.lock_btn.setVisible(aligning)
        self.airport_box.setVisible(aligning)
        self.start_box.setVisible(aligning)
        self.centre_box.setVisible(aligning)
        self.cancel_btn.setVisible(mode is not None)
        for w in (self.connect_btn, self.atc_btn, self.lineup_btn, self.recentre_btn, self.sectors_btn,
                  self.navaids_btn, self.start_view_btn):
            w.setVisible(mode is None)

    def set_home_ready(self, ready: bool) -> None:
        # stays clickable: when it isn't ready, clicking says what's missing
        self.start_view_btn.setStyleSheet("" if ready else "color: #888;")
        self.start_view_btn.setToolTip(
            "Line up from your spot at start zoom. Use right after logging on in the game." if ready else
            "Line up once with 'Start zoom' and 'Centred on me' ticked to use this.")

    def set_update(self, text: str | None, enabled: bool = True, tip: str = "") -> None:
        """The update button: hidden with None, else shows `text`."""
        self.update_btn.setVisible(text is not None)
        if text is not None:
            self.update_btn.setText(text)
            self.update_btn.setEnabled(enabled)
            self.update_btn.setToolTip(tip)
        self.adjustSize()

    def set_supervisor(self, sup: bool) -> None:
        self.wallops_btn.setVisible(sup and not self.lock_btn.isVisible())

    def set_wallop_count(self, n: int, unseen: int) -> None:
        self.wallops_btn.setText(f"Wallops ({n})" + (" ●" if unseen else ""))
        self.wallops_btn.setStyleSheet("background: #7a2e2e;" if unseen else "")

    # drag the bar around by its empty space
    def mousePressEvent(self, e):  # noqa: N802
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None


class ConnectDialog(QDialog):
    """IVAO-style connect box: callsign (autocomplete), frequency, and for supervisors
    "hide me" (not listed as SUP; shown as plain ATC while controlling). A supervisor who
    leaves the callsign empty stays online as SUP."""

    def __init__(self, world: World, role: str, callsign: str = "", frequency: str = "", parent=None,
                 hidden: bool = False, on_hidden=None):
        super().__init__(parent)
        self.setWindowTitle("vector365 — Connect")
        self.setStyleSheet(STYLE)
        self.world = world
        form = QFormLayout(self)
        self.callsign = QLineEdit(callsign)
        self.callsign.setPlaceholderText("e.g. IRFD_TWR, or empty to stay SUP" if role == "supervisor"
                                         else "e.g. IRFD_TWR, NAME_OBS")
        completer = QCompleter(station_options(world), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.callsign.setCompleter(completer)
        self.frequency = QLineEdit(frequency or default_frequency(world, callsign))
        self.hidden = QCheckBox("Hide me as supervisor (show as normal ATC when controlling)")
        self.hidden.setChecked(hidden)
        if on_hidden is not None:   # applied straight away, not only when Connect is pressed
            self.hidden.toggled.connect(on_hidden)
        self.hidden.setVisible(role == "supervisor")
        form.addRow("Callsign", self.callsign)
        form.addRow("Frequency", self.frequency)
        form.addRow("", self.hidden)
        buttons = QDialogButtonBox()
        connect = buttons.addButton("Connect", QDialogButtonBox.ButtonRole.AcceptRole)
        connect.setDefault(True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.callsign.textEdited.connect(self._callsign_changed)
        self.callsign.textChanged.connect(lambda _: self._callsign_changed(self.callsign.text(), autocomplete=True))
        # The saved frequency from last time doesn't count as typed: picking another station
        # fills in that station's frequency. Only typing in the frequency box stops that.
        self._freq_touched = False
        self.frequency.textEdited.connect(lambda _: setattr(self, "_freq_touched", True))

    def _callsign_changed(self, text: str, autocomplete: bool = False) -> None:
        upper = text.upper()
        if upper != text and not autocomplete:
            pos = self.callsign.cursorPosition()
            self.callsign.setText(upper)
            self.callsign.setCursorPosition(pos)
        if not self._freq_touched:
            self.frequency.setText(default_frequency(self.world, upper))

    def message(self) -> dict:
        return {"type": "connect", "callsign": self.callsign.text().strip().upper(),
                "frequency": self.frequency.text().strip(), "hidden": self.hidden.isChecked()}


class AtcListWindow(QWidget):
    """Callsign · Frequency · Name with filters, top-down (spec 7.4)."""

    def __init__(self, state: ClientState, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.Tool)
        self.state = state
        self.setWindowTitle("ATC")
        self.setStyleSheet(STYLE)
        self.resize(340, 300)
        col = QVBoxLayout(self)
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Callsign", "Frequency", "Name"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        col.addWidget(self.filter)
        col.addWidget(self.table)
        self.filter.currentTextChanged.connect(lambda _: self.refresh())

    def refresh(self) -> None:
        rows = self.state.atc_rows(self.filter.currentText())
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            name = r.name + ("  [SUP]" if r.sup and r.callsign != "SUP" else "")
            for j, text in enumerate((r.callsign, r.frequency, name)):
                item = QTableWidgetItem(text)
                if r.sup:
                    item.setForeground(QColor(255, 200, 80))
                if r.mine:
                    item.setBackground(QColor(61, 90, 128))
                    f = QFont()
                    f.setBold(True)
                    item.setFont(f)
                self.table.setItem(i, j, item)


class WallopWindow(QWidget):
    """Supervisor wallop list with Acknowledge / Resolve (spec 10)."""
    ack = pyqtSignal(str)
    resolve = pyqtSignal(str)

    def __init__(self, state: ClientState, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.Tool)
        self.state = state
        self.setWindowTitle("Wallops")
        self.setStyleSheet(STYLE)
        self.resize(720, 260)
        col = QVBoxLayout(self)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Time", "Callsign", "Station", "Sector", "Reason", "Reported by",
                                              "Pilot (Discord / Roblox)", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        buttons = QHBoxLayout()
        ack_btn, resolve_btn = QPushButton("Acknowledge"), QPushButton("Resolve")
        buttons.addStretch(1)
        buttons.addWidget(ack_btn)
        buttons.addWidget(resolve_btn)
        col.addWidget(self.table)
        col.addLayout(buttons)
        ack_btn.clicked.connect(lambda: self._emit(self.ack))
        resolve_btn.clicked.connect(lambda: self._emit(self.resolve))
        self._ids: list[str] = []

    def _emit(self, signal) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._ids):
            signal.emit(self._ids[row])

    def refresh(self) -> None:
        wallops = sorted(self.state.wallops.values(), key=lambda w: w.get("created_at", 0), reverse=True)
        self._ids = [w["id"] for w in wallops]
        self.table.setRowCount(len(wallops))
        for i, w in enumerate(wallops):
            pilot = " / ".join(filter(None, [w.get("pilot_name") or w.get("pilot_username"),
                                             w.get("pilot_roblox")])) or "—"
            reporter = f"{w.get('reporter_name', '')} (@{w.get('reporter_username', '')})"
            values = [time.strftime("%H:%M", time.localtime(w.get("created_at", 0))), w["callsign"],
                      w.get("station", ""), w.get("fir") or "—", w.get("reason", ""), reporter, pilot,
                      w["status"] + (f" by {w['handled_by']}" if w.get("handled_by") else "")]
            for j, text in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(text)))
        self.table.resizeColumnsToContents()


PLAN_FIELDS = [("callsign", "Callsign"), ("aircraft_type", "Aircraft"), ("departing", "Departing"),
               ("arriving", "Arriving"), ("flight_level", "FL"), ("flight_rules", "Rules"), ("stand", "Stand"),
               ("route", "Route"), ("pilot_name", "Pilot (Discord)"), ("pilot_username", "Discord user"),
               ("roblox", "Roblox")]


def plan_text(plan: dict | None, callsign: str) -> list[tuple[str, str]]:
    if not plan:
        return [("", f"No flight plan filed for {callsign}.")]
    return [(label, str(plan[key])) for key, label in PLAN_FIELDS if plan.get(key)]


class FlightPlanDialog(QDialog):
    def __init__(self, plan: dict | None, callsign: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Flight plan — {callsign}")
        self.setStyleSheet(STYLE)
        form = QFormLayout(self)
        for label, value in plan_text(plan, callsign):
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, v)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        form.addRow(close)


def to_qmenu(items: list[MenuItem], on_action, parent=None) -> QMenu:
    """MenuItem tree -> QMenu. on_action(action, arg) is called when one is chosen."""
    menu = QMenu(parent)
    menu.setStyleSheet(STYLE)
    _fill(menu, items, on_action)
    return menu


def _fill(menu: QMenu, items: list[MenuItem], on_action) -> None:
    for item in items:
        if item.children:
            sub = menu.addMenu(item.label)
            _fill(sub, item.children, on_action)
            if any(c.default for c in item.children):
                menu.setActiveAction(sub.menuAction())
            continue
        act = QAction(item.label, menu)
        act.triggered.connect(lambda _=False, a=item.action, g=item.arg: on_action(a, g))
        if item.default:
            f = act.font()
            f.setBold(True)
            act.setFont(f)
        menu.addAction(act)
        if item.default:
            menu.setActiveAction(act)
