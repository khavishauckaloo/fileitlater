"""Theme from khavishauckaloo.github.io, shared by the window and the tray."""
import os
from pathlib import Path

from PySide6.QtCore import QLoggingCategory, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap

HERE = Path(__file__).parent
GREEN = "#3ecf6e"
YELLOW = "#f2c94c"

STYLE = """
* { font-family: "Liberation Mono", "Cousine", monospace; font-size: 13px; color: #eeeeee; }
QMainWindow, QDialog, QMessageBox, QScrollArea, QWidget#page { background: #131313; }
QLabel#title { font-size: 22px; font-weight: bold; color: #ffffff; }
QLabel#heading { font-size: 15px; font-weight: bold; color: #ffffff; }
QLabel#muted { color: #a0a0a0; }
QPushButton { background: #181818; border: 1px solid #3a3a3a; border-radius: 16px; padding: 0 16px;
  min-height: 32px; }
QPushButton:hover { background: #2f2f2f; border-color: #e5e7eb; }
QPushButton:focus { border-color: #e5e7eb; }
QPushButton:pressed { background: #444444; }
QPushButton#primary, QPushButton:checked { background: #e5e7eb; border-color: #e5e7eb; color: #111111;
  font-weight: bold; }
QPushButton#primary:hover { background: #ffffff; }
QPushButton:disabled, QPushButton#primary:disabled { background: #161616; border-color: #262626; color: #5f5f5f; }
QPushButton#on { border: 2px solid #3ecf6e; }
QPushButton#off { border: 2px solid #ef5b5b; }
QPushButton#busy { border: 2px solid #e5b45b; color: #a0a0a0; }
QFrame#card { background: #181818; border: 1px solid #2c2c2c; border-radius: 8px; }
QTreeWidget, QTableWidget { background: #181818; border: 1px solid #2c2c2c; border-radius: 6px; }
QTreeWidget::item { padding: 5px 2px; }
QTreeWidget::item:hover, QTableWidget::item:hover { background: #2f2f2f; }
QTreeWidget::item:selected, QTableWidget::item:selected { background: #3b3b3b; color: #ffffff; }
QHeaderView::section { background: #242424; border: none; padding: 7px; color: #a0a0a0; }
QLineEdit, QComboBox, QSpinBox, QTimeEdit { background: #101010; border: 1px solid #5a5a5a;
  border-radius: 6px; padding: 0 8px; min-height: 32px; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QTimeEdit:hover { border-color: #9a9a9a; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus { border-color: #e5e7eb; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("@ARROW@"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: #202020; border: 1px solid #8a8a8a; outline: 0; }
QComboBox QAbstractItemView::item { min-height: 28px; padding: 0 8px; }
QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {
  background: #e5e7eb; color: #111111; }
QMenu { background: #202020; border: 1px solid #5a5a5a; }
QMenu::item { padding: 6px 20px; }
QMenu::item:selected { background: #e5e7eb; color: #111111; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #a0a0a0; border-radius: 3px; }
QCheckBox::indicator:hover { border-color: #ffffff; }
QCheckBox::indicator:checked { background: #3ecf6e; border-color: #3ecf6e; }
QPlainTextEdit { background: #101010; border: 1px solid #2c2c2c; border-radius: 6px; font-size: 12px; }
QProgressBar { background: #101010; border: 1px solid #5a5a5a; border-radius: 6px; min-height: 22px;
  text-align: center; }
QProgressBar::chunk { background: #2e9e56; border-radius: 5px; }
QScrollBar:vertical { background: #101010; width: 12px; margin: 0; }
QScrollBar:horizontal { background: #101010; height: 12px; margin: 0; }
QScrollBar::handle { background: #4a4a4a; border-radius: 5px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: #8a8a8a; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QToolTip { background: #202020; border: 1px solid #5a5a5a; padding: 4px; }
""".replace("@ARROW@", (HERE / "arrow.svg").as_posix())


def native_window_buttons() -> None:
    """On GNOME Wayland, Qt draws its own faint title bar. Through X11 the desktop draws the normal one."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if (os.environ.get("XDG_SESSION_TYPE") == "wayland" and "GNOME" in desktop and os.environ.get("DISPLAY")):
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")  # wayland again if xcb cannot load


def prepare_app() -> None:
    """Call before creating the QApplication."""
    native_window_buttons()
    QGuiApplication.setApplicationName("FileItLater")
    QGuiApplication.setDesktopFileName("fileitlater")  # ties windows to the launcher and its icon
    # Some Qt versions warn that the desktop portal already knows this app. It changes nothing.
    QLoggingCategory.setFilterRules("qt.qpa.services.warning=false")


def app_icon() -> QIcon:
    return QIcon(str(HERE / "icon.svg"))


def dot(color: str | None) -> QIcon:
    """A small round marker. None gives an empty space of the same size, so names line up."""
    pix = QPixmap(12, 12)
    pix.fill(Qt.transparent)
    if color:
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(2, 2, 8, 8)
        p.end()
    icon = QIcon(pix)
    icon.addPixmap(pix, QIcon.Selected)  # keep the dot green on the selected row
    return icon
