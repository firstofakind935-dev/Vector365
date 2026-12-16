"""The overlay's look: a radar-console palette and Bahnschrift (Windows' DIN face, the
lettering of airport signage). One stylesheet for every window, and the text helper the
canvas uses so tags stay readable over the busy in-game map.

Bahnschrift for the bar, dialogs and readout numbers; Segoe UI for map data (see DATA).

Palette
  SCOPE  #1f2a31  panel background (blue-grey slate of a radar console)
  BEZEL  #162026  inputs, readouts: one step deeper than the panel
  RULE   #34444f  borders and group dividers
  INK    #e3ebee  main text
  DIM    #8ea2ac  secondary text, idle buttons
  STRIP  #e4d4a2  flight-strip buff: your station, the default action
  LIVE   #6fd3a0  online, update ready
  ALERT  #d9574b  unseen wallops
  LIT    #7fc6dc  a switched-on layer (same blue as the sector lines)
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

SCOPE = "#1f2a31"
BEZEL = "#162026"
RULE = "#34444f"
INK = "#e3ebee"
DIM = "#8ea2ac"
STRIP = "#e4d4a2"
STRIP_INK = "#1d2327"
LIVE = "#6fd3a0"
ALERT = "#d9574b"
LIT = "#7fc6dc"

FAMILY = "Bahnschrift"
NARROW = "Bahnschrift SemiCondensed"
FALLBACK = "Segoe UI"

STYLE = f"""
QWidget {{ background: {SCOPE}; color: {INK}; font-family: '{FAMILY}', '{FALLBACK}'; font-size: 10pt; }}
QToolTip {{ background: {BEZEL}; color: {INK}; border: 1px solid {RULE}; padding: 4px 6px; }}

QPushButton {{ background: transparent; color: {INK}; border: 1px solid {RULE}; border-radius: 2px;
              padding: 4px 10px; }}
QPushButton:hover {{ background: {BEZEL}; border-color: {DIM}; }}
QPushButton:pressed {{ background: {RULE}; }}
QPushButton:focus {{ border-color: {LIT}; }}
QPushButton:disabled {{ color: {DIM}; border-color: {RULE}; }}
QPushButton:default {{ background: {STRIP}; color: {STRIP_INK}; border-color: {STRIP}; font-weight: 600; }}
QPushButton:default:hover {{ background: #efe2b8; }}

QLineEdit, QComboBox {{ background: {BEZEL}; border: 1px solid {RULE}; border-radius: 2px; padding: 4px 6px;
                       selection-background-color: {LIT}; selection-color: {STRIP_INK}; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {LIT}; }}
QComboBox QAbstractItemView {{ background: {BEZEL}; border: 1px solid {RULE};
                               selection-background-color: {RULE}; }}
QCheckBox {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator {{ width: 13px; height: 13px; border: 1px solid {DIM}; border-radius: 2px;
                       background: {BEZEL}; }}
QCheckBox::indicator:checked {{ background: {LIT}; border-color: {LIT}; }}
QCheckBox:focus {{ color: {LIT}; }}

QTableWidget {{ background: {BEZEL}; alternate-background-color: #1a252b; border: 1px solid {RULE};
               gridline-color: transparent; selection-background-color: {RULE}; selection-color: {INK}; }}
QHeaderView::section {{ background: {SCOPE}; color: {DIM}; border: none; border-bottom: 1px solid {RULE};
                       padding: 5px 6px; }}
QLabel {{ background: transparent; }}

QMenu {{ background: {BEZEL}; border: 1px solid {RULE}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 22px 5px 14px; }}
QMenu::item:selected {{ background: {RULE}; }}
QMenu::separator {{ height: 1px; background: {RULE}; margin: 4px 8px; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}

/* top bar */
#topbar {{ border: 1px solid {RULE}; }}
#brand {{ color: {DIM}; font-weight: 600; padding-right: 2px; }}
#status {{ color: {DIM}; }}
#status[state="online"] {{ color: {LIVE}; }}
#status[state="warn"] {{ color: {STRIP}; }}
#strip {{ background: {STRIP}; color: {STRIP_INK}; font-family: '{NARROW}', '{FALLBACK}'; font-weight: 600;
         font-size: 11pt; padding: 2px 10px 2px 8px; border-left: 4px solid {LIVE}; }}
#notice {{ color: {STRIP}; }}
#fieldname {{ color: {DIM}; }}
#planstrip {{ background: {STRIP}; color: {STRIP_INK}; font-family: 'Segoe UI'; font-weight: 600;
             font-size: 11pt; padding: 3px 10px 3px 8px; border-left: 4px solid {LIT}; }}
#divider {{ background: {RULE}; }}
#topbar QPushButton {{ border-color: transparent; color: {DIM}; padding: 4px 8px; }}
#topbar QPushButton:hover {{ color: {INK}; background: {BEZEL}; }}
#topbar QPushButton:focus {{ border-color: {LIT}; }}
#topbar QPushButton:checked {{ color: {INK}; border-bottom: 2px solid {LIT}; }}
#topbar QPushButton[role="go"] {{ background: {LIVE}; color: {STRIP_INK}; font-weight: 600; }}
#topbar QPushButton[role="go"]:disabled {{ background: {RULE}; color: {INK}; }}
#topbar QPushButton[role="alert"] {{ background: {ALERT}; color: white; font-weight: 600; }}
#topbar QPushButton[role="quiet"] {{ color: #5f727c; }}
#topbar QPushButton#quit:hover {{ background: {ALERT}; color: white; }}
"""


def repolish(widget) -> None:
    """Re-apply the stylesheet after a dynamic property (state/role) changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


# --- canvas -------------------------------------------------------------------

HALO = QColor(8, 14, 18, 200)
PANEL = QColor(22, 32, 38, 228)
PANEL_EDGE = QColor(STRIP)
MUTED = QColor(DIM)


# Callsigns, levels and headings on the map use Segoe UI: Bahnschrift draws 0 and O alike,
# and 1 close to I, which is no good for "TEST1" or "FL100".
DATA = "Segoe UI"


def font(size: float, weight: QFont.Weight = QFont.Weight.Normal, family: str = DATA) -> QFont:
    f = QFont(family)
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


TAG_FONT = font(9, QFont.Weight.DemiBold)
TAG_SMALL = font(8)
LABEL_FONT = font(8.5, QFont.Weight.DemiBold, NARROW)
NAVAID_FONT = font(7)
PANEL_FONT = font(9.5, QFont.Weight.Normal, FAMILY)
PANEL_BIG = font(15, QFont.Weight.DemiBold, FAMILY)


def halo_text(p: QPainter, at: QPointF, text: str, colour: QColor, width: float = 3.0) -> None:
    """Text with a dark outline, readable on grass, sea and runways alike."""
    path = QPainterPath()
    path.addText(at, p.font(), text)
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(HALO, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawPath(path)
    p.restore()


def halo_pen(colour: QColor, width: float, style: Qt.PenStyle = Qt.PenStyle.SolidLine) -> tuple[QPen, QPen]:
    """(under, over) pens for a line with a dark edge."""
    return QPen(HALO, width + 2, style, Qt.PenCapStyle.RoundCap), QPen(colour, width, style, Qt.PenCapStyle.RoundCap)
